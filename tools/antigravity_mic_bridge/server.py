"""WhaleTalk Passport HTTP/WebSocket 服务端（兼容 /api/health 与 /api/realtime）。"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
import json
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .audio_pipeline import AudioRingPipeline
from .auth import authorize_request, list_lan_ipv4_addresses, redact
from .protocol import PROTOCOL_VERSION, PassportSession


class PassportMicBridgeServer:
    """监听局域网设备连接、仲裁单设备占用并驱动会话状态机的异步服务端。"""

    def __init__(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 3101,
        pairing_code: str,
        pipeline: AudioRingPipeline,
        output_device_name: str = "disabled",
        vad_keepalive: bool = True,
        vad_threshold: float = 0.015,
        vad_hangover_ms: int = 2500,
        target_name: str = "antigravity",
        shared_owner_ref: list[Any] | None = None,
        on_connected: Callable[[str], None] | None = None,
        on_disconnected: Callable[[str], None] | None = None,
        on_speech_start: Callable[[str], None] | None = None,
        on_speech_end: Callable[[str], None] | None = None,
        on_speech_cancel: Callable[[str], None] | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.pairing_code = pairing_code
        self.pipeline = pipeline
        self.output_device_name = output_device_name
        self.vad_keepalive = vad_keepalive
        self.vad_threshold = vad_threshold
        self.vad_hangover_ms = vad_hangover_ms
        self.target_name = target_name
        self._shared_owner_ref = shared_owner_ref
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected
        self._on_speech_start = on_speech_start
        self._on_speech_end = on_speech_end
        self._on_speech_cancel = on_speech_cancel
        self._log_fn = log_fn or (lambda msg: None)

        self._server: Server | None = None
        self._owner_ws: ServerConnection | None = None
        self._owner_session: PassportSession | None = None
        self._owner_peer: str | None = None
        self._owner_lock = asyncio.Lock()

    @property
    def actual_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.port
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def connected(self) -> bool:
        return self._owner_session is not None and self._owner_session.negotiated

    @property
    def mic_active(self) -> bool:
        s = self._owner_session
        return bool(s and (s.mic_enabled or s.ptt_active))

    @property
    def ptt_active(self) -> bool:
        s = self._owner_session
        return bool(s and s.ptt_active)

    @property
    def instance_id(self) -> str | None:
        s = self._owner_session
        return s.instance_id if s else None

    @property
    def peer_address(self) -> str | None:
        return self._owner_peer

    def set_vad_keepalive(self, enabled: bool) -> None:
        """热更新息屏保活开关，立即作用于当前在线会话。"""
        val = bool(enabled)
        self.vad_keepalive = val
        if self._owner_session is not None:
            self._owner_session.vad_keepalive = val

    async def disconnect_owner(self, reason: str = "console-disconnect") -> bool:
        """从服务端主动断开当前已连接的小鲸鱼设备。"""
        async with self._owner_lock:
            ws = self._owner_ws
        if ws is None:
            return False
        try:
            await ws.close(code=1000, reason=reason)
        except Exception:
            pass
        return True

    def _log(self, text: str) -> None:
        self._log_fn(redact(text))

    def _invoke_hook(self, hook: Callable[[str], None] | None, label: str) -> None:
        if hook is None:
            return
        try:
            hook(self.target_name)
        except Exception as exc:
            self._log(f"[{self.target_name}] {label}回调异常（已忽略，不影响会话）: {exc}")

    @staticmethod
    def _json_response(status_code: int, payload: dict[str, Any]) -> Response:
        status = HTTPStatus(status_code)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = Headers(
            [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Cache-Control", "no-store"),
                ("Content-Length", str(len(body))),
            ]
        )
        return Response(status.value, status.phrase, headers, body)

    @staticmethod
    def _peer_host(connection: ServerConnection) -> str | None:
        addr = connection.remote_address
        if isinstance(addr, tuple) and addr:
            return str(addr[0])
        return None

    async def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path).path
        peer = self._peer_host(connection)
        auth_hdr = request.headers.get("Authorization")
        origin_hdr = request.headers.get("Origin")

        if path == "/api/health":
            code, reason = authorize_request(
                peer, auth_hdr, None, self.pairing_code, allow_origin=True
            )
            if code != 200:
                self._log(f"/api/health 拒绝来自 {peer or 'unknown'} 的请求: {reason}")
                return self._json_response(code, {"ok": False, "error": reason})
            return self._json_response(
                200,
                {
                    "ok": True,
                    "adapter": "antigravity-virtual-mic",
                    "target": self.target_name,
                    "protocol_version": PROTOCOL_VERSION,
                    "listening": True,
                    "connected": self.connected,
                    "host": self.host,
                    "port": self.actual_port,
                    "addresses": list_lan_ipv4_addresses(),
                    "micActive": self.mic_active,
                    "outputDevice": self.output_device_name,
                },
            )

        if path == "/api/realtime":
            code, reason = authorize_request(
                peer, auth_hdr, origin_hdr, self.pairing_code, allow_origin=False
            )
            if code != 200:
                self._log(f"/api/realtime 拒绝来自 {peer or 'unknown'} 的连接: {reason}")
                return self._json_response(code, {"ok": False, "error": reason})
            return None

        return self._json_response(404, {"ok": False, "error": "not-found"})

    @staticmethod
    async def _send_events(ws: ServerConnection, events: list[dict[str, Any]]) -> None:
        for ev in events:
            await ws.send(json.dumps(ev, ensure_ascii=False))

    async def _claim_ownership(
        self, ws: ServerConnection, session: PassportSession
    ) -> tuple[bool, ServerConnection | None]:
        """在握手成功后仲裁单设备占用。返回 (是否获得所有权, 需关闭的旧连接)。"""
        async with self._owner_lock:
            current_ws = self._owner_ws
            current_session = self._owner_session
            if current_ws is None or current_ws is ws:
                self._owner_ws = ws
                self._owner_session = session
                self._owner_peer = self._peer_host(ws)
                if self._shared_owner_ref is not None:
                    self._shared_owner_ref[0] = ws
                return True, None

            cur_id = current_session.instance_id if current_session else None
            new_id = session.instance_id
            if cur_id and new_id and cur_id == new_id:
                # 同一台设备重连：立即移交所有权，再异步关闭旧连接。
                self._owner_ws = ws
                self._owner_session = session
                self._owner_peer = self._peer_host(ws)
                if self._shared_owner_ref is not None:
                    self._shared_owner_ref[0] = ws
                return True, current_ws

            return False, None

    async def _release_ownership(self, ws: ServerConnection, session: PassportSession) -> bool:
        async with self._owner_lock:
            is_owner = self._owner_ws is ws
            if is_owner:
                can_flush = self._shared_owner_ref is None or self._shared_owner_ref[0] is ws
                if can_flush:
                    session.on_disconnect()
                    if self._shared_owner_ref is not None:
                        self._shared_owner_ref[0] = None
                self._owner_ws = None
                self._owner_session = None
                self._owner_peer = None
            return is_owner

    async def _handle_ws(self, ws: ServerConnection) -> None:
        peer = self._peer_host(ws) or "unknown"
        session = PassportSession(
            self.pipeline,
            vad_keepalive=self.vad_keepalive,
            vad_threshold=self.vad_threshold,
            vad_hangover_ms=self.vad_hangover_ms,
        )
        send_lock = asyncio.Lock()
        stop_ticker = asyncio.Event()

        async def send_safe(events: list[dict[str, Any]]) -> None:
            if not events:
                return
            async with send_lock:
                await self._send_events(ws, events)

        async def ticker() -> None:
            while not stop_ticker.is_set():
                try:
                    await asyncio.wait_for(stop_ticker.wait(), timeout=0.25)
                    break
                except TimeoutError:
                    pass
                if session.negotiated:
                    events = session.tick(time.monotonic() * 1000.0)
                    if events:
                        try:
                            await send_safe(events)
                        except ConnectionClosed:
                            break

        ticker_task = asyncio.create_task(ticker())
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    await send_safe([{"type": "error", "code": "invalid-json"}])
                    continue

                was_negotiated = session.negotiated
                was_active = session.mic_enabled or session.ptt_active
                events = session.handle_message(payload, time.monotonic() * 1000.0)
                now_active = session.mic_enabled or session.ptt_active

                if not was_negotiated and session.negotiated:
                    granted, replaced_ws = await self._claim_ownership(ws, session)
                    if not granted:
                        self._log(f"[{self.target_name}] 拒绝并发设备 {session.instance_id or peer}：当前已有设备在线")
                        await send_safe([{"type": "voice.ownership", "state": "busy"}])
                        await ws.close(code=1008, reason="busy")
                        return
                    if replaced_ws is not None:
                        self._log(f"[{self.target_name}] 同设备重连，接管会话: {session.instance_id}")
                        try:
                            await replaced_ws.close(code=1000, reason="replaced")
                        except Exception:
                            pass
                    else:
                        self._log(f"[{self.target_name}] 设备已连接: {session.instance_id or peer} ({peer})")
                    self._invoke_hook(self._on_connected, "connected")

                await send_safe(events)
                if not was_active and now_active:
                    self._invoke_hook(self._on_speech_start, "speech_start")
                elif was_active and not now_active:
                    is_cancel_or_empty = (
                        isinstance(payload, dict) and payload.get("type") == "response.cancel"
                    ) or any(ev.get("type") == "voice.ptt.empty" for ev in events)
                    if is_cancel_or_empty and self._on_speech_cancel is not None:
                        self._invoke_hook(self._on_speech_cancel, "speech_cancel")
                    else:
                        self._invoke_hook(self._on_speech_end, "speech_end")

                if session.should_close:
                    await ws.close(code=1008, reason="incompatible")
                    return
        except ConnectionClosed:
            pass
        finally:
            stop_ticker.set()
            ticker_task.cancel()
            try:
                await ticker_task
            except asyncio.CancelledError:
                pass
            was_owner = await self._release_ownership(ws, session)
            if was_owner:
                self._log(f"[{self.target_name}] 设备已断开: {session.instance_id or peer}")
                self._invoke_hook(self._on_disconnected, "disconnected")

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await serve(
            self._handle_ws,
            self.host,
            self.port,
            process_request=self._process_request,
            ping_interval=20.0,
            ping_timeout=20.0,
            max_size=65536,
        )

    async def stop(self) -> None:
        if self._server is None:
            return
        async with self._owner_lock:
            ws = self._owner_ws
        if ws is not None:
            try:
                await ws.close(code=1001, reason="server-shutdown")
            except Exception:
                pass
        self._server.close()
        await self._server.wait_closed()
        self._server = None
        self.pipeline.flush_to_silence()
