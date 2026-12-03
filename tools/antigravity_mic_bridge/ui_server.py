"""本地网页控制台服务端（仅监听 127.0.0.1，通过 WebSocket 双向实时推拉状态与操作）。"""

from __future__ import annotations

import asyncio
import errno
import hmac
from http import HTTPStatus
import ipaddress
import json
from pathlib import Path
import secrets
from typing import Any
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .controller import BridgeController

_CONSOLE_HTML_PATH = Path(__file__).with_name("console.html")


def _is_loopback_peer(host: str | None) -> bool:
    if not host:
        return False
    cleaned = host.strip()
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


class BridgeConsoleServer:
    """只对本机开放的安全网页控制台服务。"""

    def __init__(self, controller: BridgeController, *, port: int = 3100) -> None:
        self.controller = controller
        self.requested_port = int(port)
        self.host = "127.0.0.1"
        self.session_token = secrets.token_urlsafe(24)

        self._server: Server | None = None
        self._ws_clients: set[ServerConnection] = set()

    @property
    def actual_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.requested_port
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.actual_port}/"

    @staticmethod
    def _peer_host(connection: ServerConnection) -> str | None:
        addr = connection.remote_address
        if isinstance(addr, tuple) and addr:
            return str(addr[0])
        return None

    @staticmethod
    def _response(status_code: int, content_type: str, body: bytes) -> Response:
        status = HTTPStatus(status_code)
        headers = Headers(
            [
                ("Content-Type", content_type),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("Content-Length", str(len(body))),
            ]
        )
        return Response(status.value, status.phrase, headers, body)

    @classmethod
    def _json_response(cls, status_code: int, payload: dict[str, Any]) -> Response:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return cls._response(status_code, "application/json; charset=utf-8", body)

    def _validate_local_request(
        self,
        connection: ServerConnection,
        request: Request,
        *,
        require_token: bool,
        token_from_query: bool = False,
    ) -> tuple[int, str]:
        peer = self._peer_host(connection)
        if not _is_loopback_peer(peer):
            return 403, "loopback-required"

        port = self.actual_port
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host_hdr = (request.headers.get("Host") or "").strip().lower()
        if host_hdr not in allowed_hosts:
            return 403, "invalid-host"

        origin_hdr = request.headers.get("Origin")
        if origin_hdr is not None and origin_hdr.strip() != "":
            allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin_hdr.strip().lower() not in allowed_origins:
                return 403, "origin-not-allowed"

        if require_token:
            if token_from_query:
                query = parse_qs(urlsplit(request.path).query)
                provided = (query.get("token") or [""])[0].strip()
            else:
                provided = (request.headers.get("X-Console-Token") or "").strip()
            if not provided or not hmac.compare_digest(provided, self.session_token):
                return 401, "unauthorized"

        return 200, "ok"

    async def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path).path

        if path == "/" or path == "/index.html":
            code, reason = self._validate_local_request(connection, request, require_token=False)
            if code != 200:
                return self._json_response(code, {"ok": False, "error": reason})
            if not _CONSOLE_HTML_PATH.exists():
                return self._json_response(500, {"ok": False, "error": "console-html-missing"})
            html = _CONSOLE_HTML_PATH.read_text(encoding="utf-8")
            rendered = html.replace("__CONSOLE_TOKEN__", self.session_token)
            return self._response(200, "text/html; charset=utf-8", rendered.encode("utf-8"))

        if path == "/api/ui/state":
            code, reason = self._validate_local_request(
                connection, request, require_token=True, token_from_query=False
            )
            if code != 200:
                return self._json_response(code, {"ok": False, "error": reason})
            return self._json_response(200, self.controller.snapshot())

        if path == "/api/ui/ws":
            code, reason = self._validate_local_request(
                connection, request, require_token=True, token_from_query=True
            )
            if code != 200:
                return self._json_response(code, {"ok": False, "error": reason})
            return None

        return self._json_response(404, {"ok": False, "error": "not-found"})

    async def _dispatch_action(self, action: str, payload: Any) -> dict[str, Any]:
        c = self.controller
        if action == "get_snapshot":
            return {"ok": True}
        if action == "start":
            return await c.start_bridge()
        if action == "stop":
            return await c.stop_bridge()
        if action == "restart":
            return await c.restart_bridge()
        if action == "update_config":
            return await c.update_config(payload if isinstance(payload, dict) else {})
        if action == "regenerate_code":
            return await c.regenerate_code()
        if action == "flush":
            return await c.flush_audio()
        if action == "disconnect":
            return await c.disconnect_device()
        if action == "test_tone":
            dev_query = payload.get("device_query") if isinstance(payload, dict) else None
            return await c.play_test_tone(device_query=dev_query)
        if action == "focus_target":
            name = str(payload.get("name") or "") if isinstance(payload, dict) else ""
            return await c.focus_target(name)
        if action == "scan_devices":
            return await c.scan_devices()
        if action == "scan_windows":
            return await c.scan_windows()
        if action == "check_dsh":
            status = await c.check_dsh_port()
            return {"ok": True, "dsh_status": status}
        if action == "clear_logs":
            c.clear_logs()
            return {"ok": True}
        raise ValueError(f"不支持的操作: {action}")

    async def _handle_ws(self, ws: ServerConnection) -> None:
        self._ws_clients.add(ws)
        notify_q = self.controller.subscribe()
        send_lock = asyncio.Lock()
        stop_event = asyncio.Event()

        async def send_json(data: dict[str, Any]) -> None:
            async with send_lock:
                await ws.send(json.dumps(data, ensure_ascii=False))

        async def push_loop() -> None:
            while not stop_event.is_set():
                tel = self.controller.telemetry()
                interval = 0.12 if (tel["running"] and (tel["connected_device"] or tel["test_tone_active"])) else 0.8
                try:
                    await asyncio.wait_for(notify_q.get(), timeout=interval)
                    while not notify_q.empty():
                        notify_q.get_nowait()
                    await send_json({"type": "snapshot", "data": self.controller.snapshot()})
                except TimeoutError:
                    await send_json({"type": "telemetry", "data": self.controller.telemetry()})
                except ConnectionClosed:
                    break

        await send_json({"type": "snapshot", "data": self.controller.snapshot()})
        push_task = asyncio.create_task(push_loop())
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await send_json({"type": "reply", "id": None, "ok": False, "error": "JSON 格式错误"})
                    continue

                req_id = msg.get("id")
                action = str(msg.get("action") or "")
                payload = msg.get("payload")
                try:
                    result = await self._dispatch_action(action, payload)
                    ok = bool(result.get("ok", True))
                    await send_json(
                        {
                            "type": "reply",
                            "id": req_id,
                            "ok": ok,
                            "result": result,
                            "error": result.get("error"),
                            "error_code": result.get("error_code"),
                            "snapshot": self.controller.snapshot(),
                        }
                    )
                except (ValueError, RuntimeError, OSError) as exc:
                    await send_json(
                        {
                            "type": "reply",
                            "id": req_id,
                            "ok": False,
                            "error": str(exc),
                            "snapshot": self.controller.snapshot(),
                        }
                    )
        except ConnectionClosed:
            pass
        finally:
            stop_event.set()
            push_task.cancel()
            try:
                await push_task
            except asyncio.CancelledError:
                pass
            self.controller.unsubscribe(notify_q)
            self._ws_clients.discard(ws)

    async def start(self) -> None:
        if self._server is not None:
            return
        candidates = [0] if self.requested_port == 0 else list(range(self.requested_port, self.requested_port + 20))
        last_exc: OSError | None = None
        for candidate in candidates:
            try:
                self._server = await serve(
                    self._handle_ws,
                    self.host,
                    candidate,
                    process_request=self._process_request,
                    ping_interval=20.0,
                    ping_timeout=20.0,
                    max_size=65536,
                )
                return
            except OSError as exc:
                last_exc = exc
                if exc.errno != errno.EADDRINUSE and "10048" not in str(exc):
                    raise
        raise last_exc or OSError("无法绑定控制台端口")

    async def stop(self) -> None:
        for ws in list(self._ws_clients):
            try:
                await ws.close(code=1001, reason="console-shutdown")
            except Exception:
                pass
        self._ws_clients.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        await self.controller.stop_bridge()
