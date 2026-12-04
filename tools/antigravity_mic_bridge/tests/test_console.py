"""本地网页控制台与控制器行为、安全边界及实时推送集成测试。"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import math
import socket
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.antigravity_mic_bridge.audio_pipeline import AudioRingPipeline
from tools.antigravity_mic_bridge.auth import validate_pairing_code
from tools.antigravity_mic_bridge.controller import BridgeController

HAS_WEBSOCKETS = importlib.util.find_spec("websockets") is not None
if HAS_WEBSOCKETS:
    from tools.antigravity_mic_bridge.ui_server import BridgeConsoleServer


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pcm16_sine(sample_rate: int, duration_ms: int, amp: float = 0.4) -> bytes:
    count = int(sample_rate * duration_ms / 1000)
    samples = [
        int(max(-32767, min(32767, round(amp * 32767.0 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)))))
        for i in range(count)
    ]
    return struct.pack(f"<{count}h", *samples)


def _hello_msg(instance_id: str = "bean_ui_test") -> dict:
    return {
        "type": "session.hello",
        "protocol": {"min": "7.0.0", "max": "7.0.0"},
        "client": {"type": "dsh-passport", "version": "0.1.0", "instance_id": instance_id},
        "capabilities": ["input.audio", "playback.receipts", "voice.feedback", "input.push_to_talk"],
        "connection": {"voice_enabled": True, "input_enabled": False, "output_enabled": True},
    }


async def _raw_http_get(
    port: int, path: str, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        hdrs = {"Host": f"127.0.0.1:{port}", "Connection": "close"}
        if headers:
            hdrs.update(headers)
        req_lines = [f"GET {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in hdrs.items()] + ["", ""]
        writer.write("\r\n".join(req_lines).encode("ascii"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), timeout=3.0)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin1").split("\r\n")
    status_code = int(lines[0].split(" ", 2)[1])
    resp_headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    return status_code, resp_headers, body


@unittest.skipUnless(HAS_WEBSOCKETS, "需要安装 websockets 才运行控制台测试")
class BridgeControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / "ui-config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_config_persistence_and_validation(self) -> None:
        c = BridgeController(config_path=self.cfg_path)
        await c.update_config(
            {
                "pairing_code": "2468",
                "gain": 1.6,
                "targets": [
                    {
                        "name": "claude",
                        "port": 3203,
                        "window_keywords": "claude, anthropic",
                        "hotkey": "Ctrl+M",
                    }
                ],
            }
        )
        self.assertTrue(self.cfg_path.exists())

        c2 = BridgeController(config_path=self.cfg_path)
        snap = c2.snapshot()
        self.assertEqual(snap["config"]["pairing_code"], "2468")
        self.assertEqual(snap["config"]["gain"], 1.6)
        claude = next(t for t in snap["config"]["targets"] if t["name"] == "claude")
        self.assertEqual(claude["port"], 3203)
        self.assertEqual(claude["window_keywords"], ["claude", "anthropic"])
        self.assertEqual(claude["hotkey"], "ctrl+m")

        for bad_patch in (
            {"pairing_code": "12"},
            {"single_port": 70000},
            {"gain": 9.0},
            {"targets": [{"name": "claude", "port": 3102}]},  # 与 antigravity 冲突
            {"targets": [{"name": "claude", "window_keywords": " , "}]},
            {"targets": [{"name": "claude", "hotkey": "ctrl+not_a_key"}]},
        ):
            with self.assertRaises(ValueError):
                await c2.update_config(bad_patch)

    async def test_missing_vb_cable_graceful_error_without_crash(self) -> None:
        c = BridgeController(config_path=self.cfg_path)
        await c.update_config({"no_audio": False})
        with mock.patch(
            "tools.antigravity_mic_bridge.controller.resolve_output_device",
            side_effect=RuntimeError("未检测到 VB-Cable 虚拟声卡（CABLE Input）"),
        ):
            res = await c.start_bridge()
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "vb_cable_missing")
        snap = c.snapshot()
        self.assertFalse(snap["running"])
        self.assertEqual(snap["status"], "error")
        self.assertEqual(snap["error_code"], "vb_cable_missing")

    async def test_start_rollback_on_port_conflict(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            busy_port = int(blocker.getsockname()[1])

            c = BridgeController(config_path=self.cfg_path)
            await c.update_config(
                {
                    "host": "127.0.0.1",
                    "no_audio": True,
                    "targets": [
                        {"name": "antigravity", "enabled": True, "port": _free_tcp_port()},
                        {"name": "claude", "enabled": True, "port": busy_port},
                        {"name": "codex", "enabled": False, "port": _free_tcp_port()},
                    ],
                }
            )
            res = await c.start_bridge()
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "port_in_use")
            self.assertFalse(c._running)
            self.assertEqual(len(c._servers), 0)

    async def test_live_passport_hot_config_flush_and_disconnect(self) -> None:
        import websockets

        ports = [_free_tcp_port(), _free_tcp_port(), _free_tcp_port()]
        c = BridgeController(config_path=self.cfg_path)
        await c.update_config(
            {
                "mode": "multi",
                "host": "127.0.0.1",
                "no_audio": True,
                "auto_focus": False,
                "pairing_code": "1357",
                "targets": [
                    {"name": "antigravity", "enabled": True, "port": ports[0]},
                    {"name": "claude", "enabled": True, "port": ports[1]},
                    {"name": "codex", "enabled": True, "port": ports[2]},
                ],
            }
        )
        start_res = await c.start_bridge()
        self.assertTrue(start_res["ok"])
        try:
            url = f"ws://127.0.0.1:{ports[1]}/api/realtime"
            async with websockets.connect(url, additional_headers={"Authorization": "Bearer 1357"}) as ws:
                await ws.send(json.dumps(_hello_msg("bean_hot_test")))
                for _ in range(3):
                    await ws.recv()
                await ws.send(json.dumps({"type": "wake"}))
                await ws.send(json.dumps({"type": "input.unmute"}))
                audio_b64 = base64.b64encode(_pcm16_sine(16000, 40)).decode("ascii")
                await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": audio_b64}))
                await asyncio.sleep(0.05)

                snap = c.snapshot()
                self.assertEqual(snap["status"], "speaking")
                self.assertEqual(snap["active_target"], "claude")
                self.assertEqual(snap["connected_device"]["instance_id"], "bean_hot_test")
                self.assertGreater(float(snap["audio_stats"]["last_rms"]), 0.0)
                self.assertGreater(float(snap["audio_stats"]["buffered_ms"]), 0.0)

                # 热更新音量与防息屏设置：绝不断开现有连接
                upd = await c.update_config({"gain": 2.2, "vad_keepalive": False})
                self.assertFalse(upd["restarted"])
                self.assertAlmostEqual(c._pipeline.gain, 2.2, places=2)
                self.assertTrue(all(not srv.vad_keepalive for srv in c._servers))
                self.assertEqual(c.snapshot()["active_target"], "claude")

                # 立即静音并清空缓冲
                await c.flush_audio()
                stats_after_flush = c.snapshot()["audio_stats"]
                self.assertEqual(stats_after_flush["buffered_ms"], 0.0)
                self.assertEqual(stats_after_flush["last_rms"], 0.0)

                # 主动断开设备
                disc = await c.disconnect_device()
                self.assertTrue(disc["disconnected"])
                await asyncio.sleep(0.05)
                self.assertEqual(c.snapshot()["status"], "waiting")
        finally:
            await c.stop_bridge()

    async def test_tone_while_running_and_busy_guard(self) -> None:
        c = BridgeController(config_path=self.cfg_path)
        c._running = True
        c._sink = object()  # type: ignore[assignment]
        c._pipeline = AudioRingPipeline(prefill_ms=40, max_buffer_ms=160, trim_target_ms=80)

        res = await c.play_test_tone()
        self.assertTrue(res["ok"])
        self.assertGreater(len(c._pipeline._buffer), 0)

        busy_srv = mock.Mock(mic_active=True)
        c._servers = [busy_srv]
        busy_res = await c.play_test_tone()
        self.assertFalse(busy_res["ok"])

    async def test_ptt_hotkey_auto_enter_cancel_and_hook_isolation(self) -> None:
        import websockets

        ag_port = _free_tcp_port()
        c = BridgeController(config_path=self.cfg_path)
        c.HOTKEY_FOCUS_DELAY_S = 0.01
        c.HOTKEY_END_DRAIN_DELAY_S = 0.02
        ag_default = next(t for t in c.snapshot()["config"]["targets"] if t["name"] == "antigravity")
        self.assertEqual(ag_default["hotkey"], "ctrl+m")
        codex_default = next(t for t in c.snapshot()["config"]["targets"] if t["name"] == "codex")
        self.assertEqual(codex_default["hotkey"], "ctrl+shift+d")

        await c.update_config(
            {
                "mode": "multi",
                "host": "127.0.0.1",
                "no_audio": True,
                "auto_focus": True,
                "auto_enter": True,
                "auto_enter_delay_ms": 100,
                "pairing_code": "1357",
                "targets": [
                    {"name": "antigravity", "enabled": True, "port": ag_port},
                    {"name": "claude", "enabled": False, "port": _free_tcp_port()},
                    {"name": "codex", "enabled": False, "port": _free_tcp_port()},
                ],
            }
        )
        start_res = await c.start_bridge()
        self.assertTrue(start_res["ok"])
        try:
            url = f"ws://127.0.0.1:{ag_port}/api/realtime"
            with (
                mock.patch("tools.antigravity_mic_bridge.controller.focus_window_by_keywords", return_value="Antigravity") as m_focus,
                mock.patch("tools.antigravity_mic_bridge.controller.send_hotkey", return_value=True) as m_hotkey,
            ):
                async with websockets.connect(url, additional_headers={"Authorization": "Bearer 1357"}) as ws:
                    await ws.send(json.dumps(_hello_msg("bean_ptt_ctrl_m")))
                    for _ in range(3):
                        await ws.recv()

                    # 1）正常按住对讲：开始触发 Ctrl+M -> 松手闭音再按 Ctrl+M -> 等出字后自动按 Enter。
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "1"}))
                    ack = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
                    self.assertEqual(ack, {"type": "voice.ptt.started", "captureId": "1"})

                    audio_b64 = base64.b64encode(_pcm16_sine(16000, 40)).decode("ascii")
                    await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": audio_b64}))
                    await asyncio.sleep(0.03)

                    await ws.send(json.dumps({"type": "input_audio_buffer.commit", "captureId": "1"}))
                    res_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
                    state_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
                    self.assertEqual(res_msg["type"], "voice.result")
                    self.assertEqual(state_msg["type"], "voice.state")

                    await asyncio.sleep(0.18)
                    self.assertGreaterEqual(m_focus.call_count, 2)
                    self.assertEqual([call.args[0] for call in m_hotkey.call_args_list], ["ctrl+m", "ctrl+m", "enter"])

                    # 2）取消和空录音：已开启听写后取消，只关闭 Ctrl+M，绝不误发 Enter。
                    m_hotkey.reset_mock()
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "2"}))
                    await ws.recv()
                    await asyncio.sleep(0.03)
                    await ws.send(json.dumps({"type": "response.cancel"}))
                    await ws.recv()
                    await asyncio.sleep(0.16)
                    self.assertEqual([call.args[0] for call in m_hotkey.call_args_list], ["ctrl+m", "ctrl+m"])

                    # 极短取消（开启快捷键尚未触发前取消）：应直接作废，既不误开也不误关。
                    m_hotkey.reset_mock()
                    c.HOTKEY_FOCUS_DELAY_S = 0.08
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "2b"}))
                    await ws.recv()
                    await ws.send(json.dumps({"type": "response.cancel"}))
                    await ws.recv()
                    await asyncio.sleep(0.11)
                    c.HOTKEY_FOCUS_DELAY_S = 0.01
                    self.assertEqual([call.args[0] for call in m_hotkey.call_args_list], [])

                    m_hotkey.reset_mock()
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "3"}))
                    await ws.recv()
                    await asyncio.sleep(0.03)
                    await ws.send(json.dumps({"type": "input_audio_buffer.commit", "captureId": "3"}))
                    await ws.recv()
                    await asyncio.sleep(0.16)
                    self.assertEqual([call.args[0] for call in m_hotkey.call_args_list], ["ctrl+m", "ctrl+m"])

                    # 3）刚松手立刻又开启下一段：上一段待发的 Enter 应被新序号作废。
                    m_hotkey.reset_mock()
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "4"}))
                    await ws.recv()
                    await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": audio_b64}))
                    await asyncio.sleep(0.02)
                    await ws.send(json.dumps({"type": "input_audio_buffer.commit", "captureId": "4"}))
                    await ws.recv()
                    await ws.recv()
                    await asyncio.sleep(0.04)  # 第二次 Ctrl+M 关闭后、Enter 尚未触发前重开新录音
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "5"}))
                    await ws.recv()
                    await asyncio.sleep(0.12)
                    self.assertNotIn("enter", [call.args[0] for call in m_hotkey.call_args_list])
                    await ws.send(json.dumps({"type": "response.cancel"}))
                    await ws.recv()

            # 4）即便 Win32 回调抛异常，服务端也必须保持会话不断开且继续正常发回 PTT ACK。
            with mock.patch("tools.antigravity_mic_bridge.controller.send_hotkey", side_effect=RuntimeError("win32 failed")):
                async with websockets.connect(url, additional_headers={"Authorization": "Bearer 1357"}) as ws2:
                    await ws2.send(json.dumps(_hello_msg("bean_ptt_exc")))
                    for _ in range(3):
                        await ws2.recv()
                    await ws2.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "6"}))
                    ack2 = json.loads(await asyncio.wait_for(ws2.recv(), timeout=2.0))
                    self.assertEqual(ack2, {"type": "voice.ptt.started", "captureId": "6"})
                    await ws2.send(json.dumps({"type": "response.cancel"}))
                    cancel_state = json.loads(await asyncio.wait_for(ws2.recv(), timeout=2.0))
                    self.assertEqual(cancel_state, {"type": "voice.state", "state": "listening"})
        finally:
            await c.stop_bridge()


@unittest.skipUnless(HAS_WEBSOCKETS, "需要安装 websockets 才运行控制台集成测试")
class BridgeConsoleServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self._tmp.name) / "ui-config.json"
        self.controller = BridgeController(config_path=self.cfg_path)
        await self.controller.update_config(
            {
                "mode": "multi",
                "host": "127.0.0.1",
                "no_audio": True,
                "auto_focus": False,
                "pairing_code": "2468",
                "targets": [
                    {"name": "antigravity", "enabled": True, "port": _free_tcp_port()},
                    {"name": "claude", "enabled": True, "port": _free_tcp_port()},
                    {"name": "codex", "enabled": True, "port": _free_tcp_port()},
                ],
            }
        )
        self.console = BridgeConsoleServer(self.controller, port=0)
        await self.console.start()
        self.port = self.console.actual_port

    async def asyncTearDown(self) -> None:
        await self.console.stop()
        self._tmp.cleanup()

    async def test_http_routes_and_security_boundaries(self) -> None:
        import websockets
        from websockets.exceptions import InvalidStatus

        code, hdrs, body = await _raw_http_get(self.port, "/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", hdrs.get("content-type", ""))
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        html = body.decode("utf-8")
        self.assertIn(self.console.session_token, html)
        self.assertNotIn("__CONSOLE_TOKEN__", html)

        # 拒绝伪造 Host
        bad_host_code, _, _ = await _raw_http_get(self.port, "/", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(bad_host_code, 403)

        # /api/ui/state 需要 X-Console-Token
        no_tok, _, _ = await _raw_http_get(self.port, "/api/ui/state")
        self.assertEqual(no_tok, 401)
        with_tok, _, state_body = await _raw_http_get(
            self.port,
            "/api/ui/state",
            headers={"X-Console-Token": self.console.session_token},
        )
        self.assertEqual(with_tok, 200)
        self.assertEqual(json.loads(state_body.decode("utf-8"))["config"]["pairing_code"], "2468")

        # WebSocket 拒绝错误令牌和跨站 Origin
        with self.assertRaises(InvalidStatus) as bad_ws:
            async with websockets.connect(f"ws://127.0.0.1:{self.port}/api/ui/ws?token=wrong"):
                pass
        self.assertEqual(bad_ws.exception.response.status_code, 401)

        with self.assertRaises(InvalidStatus) as bad_origin:
            async with websockets.connect(
                f"ws://127.0.0.1:{self.port}/api/ui/ws?token={self.console.session_token}",
                additional_headers={"Origin": "https://evil.example"},
            ):
                pass
        self.assertEqual(bad_origin.exception.response.status_code, 403)

    async def test_ws_commands_and_realtime_passport_push(self) -> None:
        import websockets

        ws_url = f"ws://127.0.0.1:{self.port}/api/ui/ws?token={self.console.session_token}"
        async with websockets.connect(
            ws_url,
            additional_headers={"Origin": f"http://127.0.0.1:{self.port}"},
        ) as ui_ws:
            first = json.loads(await asyncio.wait_for(ui_ws.recv(), timeout=2.0))
            self.assertEqual(first["type"], "snapshot")

            async def call(req_id: str, action: str, payload: dict | None = None) -> dict:
                await ui_ws.send(json.dumps({"id": req_id, "action": action, "payload": payload or {}}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ui_ws.recv(), timeout=3.0))
                    if msg.get("type") == "reply" and msg.get("id") == req_id:
                        return msg

            r1 = await call("1", "update_config", {"gain": 1.5})
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["snapshot"]["config"]["gain"], 1.5)

            r2 = await call("2", "regenerate_code")
            self.assertTrue(r2["ok"])
            new_code = r2["snapshot"]["config"]["pairing_code"]
            self.assertTrue(validate_pairing_code(new_code))

            r3 = await call("3", "start")
            self.assertTrue(r3["ok"])
            self.assertTrue(r3["snapshot"]["running"])

            ag_port = next(t["actual_port"] for t in r3["snapshot"]["targets"] if t["name"] == "antigravity")
            async with websockets.connect(
                f"ws://127.0.0.1:{ag_port}/api/realtime",
                additional_headers={"Authorization": f"Bearer {new_code}"},
            ) as passport_ws:
                await passport_ws.send(json.dumps(_hello_msg("bean_console_push")))
                for _ in range(3):
                    await passport_ws.recv()

                # UI 应无需轮询命令就实时收到带 connected_device 的推送
                connected_seen = False
                for _ in range(10):
                    pushed = json.loads(await asyncio.wait_for(ui_ws.recv(), timeout=2.0))
                    dev = pushed.get("data", {}).get("connected_device")
                    if dev and dev.get("instance_id") == "bean_console_push":
                        connected_seen = True
                        break
                self.assertTrue(connected_seen)

            r4 = await call("4", "stop")
            self.assertTrue(r4["ok"])
            self.assertFalse(r4["snapshot"]["running"])


if __name__ == "__main__":
    unittest.main()
