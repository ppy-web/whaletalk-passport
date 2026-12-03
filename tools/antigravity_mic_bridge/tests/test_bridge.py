"""WhaleTalk Passport 虚拟麦克风桥接服务测试套件（行为、协议边界、取消与清理）。"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import math
import struct
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.antigravity_mic_bridge.audio_pipeline import AudioRingPipeline
from tools.antigravity_mic_bridge.auth import (
    authorize_request,
    generate_pairing_code,
    is_private_or_loopback,
    redact,
    validate_pairing_code,
)
from tools.antigravity_mic_bridge.protocol import PassportSession
from tools.antigravity_mic_bridge.window_router import (
    load_multi_targets_config,
    parse_hotkey,
    select_best_window,
)

HAS_WEBSOCKETS = importlib.util.find_spec("websockets") is not None


def _pcm16_sine(sample_rate: int, duration_ms: int, freq_hz: float = 440.0, amp: float = 0.4) -> bytes:
    count = int(sample_rate * duration_ms / 1000)
    samples = [
        int(max(-32767, min(32767, round(amp * 32767.0 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)))))
        for i in range(count)
    ]
    return struct.pack(f"<{count}h", *samples)


def _pcm16_silence(sample_rate: int, duration_ms: int) -> bytes:
    count = int(sample_rate * duration_ms / 1000)
    return b"\x00\x00" * count


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _hello_msg(instance_id: str = "bean_aabbccddeeff", input_enabled: bool = False) -> dict:
    return {
        "type": "session.hello",
        "protocol": {"min": "7.0.0", "max": "7.0.0"},
        "client": {"type": "dsh-passport", "version": "0.1.0", "instance_id": instance_id},
        "capabilities": ["input.audio", "playback.receipts", "voice.feedback", "input.push_to_talk"],
        "connection": {"voice_enabled": True, "input_enabled": input_enabled, "output_enabled": True},
    }


class AuthTests(unittest.TestCase):
    def test_private_and_public_ips(self) -> None:
        self.assertTrue(is_private_or_loopback("127.0.0.1"))
        self.assertTrue(is_private_or_loopback("192.168.137.1"))
        self.assertTrue(is_private_or_loopback("10.0.0.5"))
        self.assertTrue(is_private_or_loopback("172.16.4.2"))
        self.assertTrue(is_private_or_loopback("::1"))
        self.assertTrue(is_private_or_loopback("::ffff:192.168.1.22"))
        self.assertTrue(is_private_or_loopback("fe80::1%12"))
        self.assertFalse(is_private_or_loopback("8.8.8.8"))
        self.assertFalse(is_private_or_loopback("172.32.0.1"))
        self.assertFalse(is_private_or_loopback("not-an-ip"))

    def test_pairing_code_validation_and_generation(self) -> None:
        code = generate_pairing_code()
        self.assertEqual(len(code), 4)
        self.assertTrue(code.isdigit())
        self.assertTrue(validate_pairing_code(code))
        self.assertTrue(validate_pairing_code("0007"))
        self.assertFalse(validate_pairing_code("123"))
        self.assertFalse(validate_pairing_code("abcd"))
        self.assertTrue(validate_pairing_code("a" * 24))
        self.assertFalse(validate_pairing_code("a" * 24 + " bad"))

    def test_authorize_boundaries(self) -> None:
        self.assertEqual(
            authorize_request("192.168.1.50", "Bearer 1234", None, "1234"),
            (200, "ok"),
        )
        self.assertEqual(
            authorize_request("192.168.1.50", "Bearer 9999", None, "1234"),
            (401, "unauthorized"),
        )
        self.assertEqual(
            authorize_request("192.168.1.50", None, None, "1234"),
            (401, "unauthorized"),
        )
        self.assertEqual(
            authorize_request("192.168.1.50", "Bearer 1234", "https://evil.example", "1234"),
            (403, "origin-not-allowed"),
        )
        self.assertEqual(
            authorize_request("192.168.1.50", "Bearer 1234", "http://localhost", "1234", allow_origin=True),
            (200, "ok"),
        )
        self.assertEqual(
            authorize_request("8.8.8.8", "Bearer 1234", None, "1234"),
            (403, "private-lan-required"),
        )

    def test_redact(self) -> None:
        raw = "Authorization: Bearer 1234 pairingCode=5678 token='abcdef'"
        masked = redact(raw)
        self.assertNotIn("1234", masked)
        self.assertNotIn("5678", masked)
        self.assertNotIn("abcdef", masked)


class AudioPipelineTests(unittest.TestCase):
    def test_resampling_continuity_48k_and_44k(self) -> None:
        for out_rate in (48000, 44100):
            pipe = AudioRingPipeline(
                input_rate=16000,
                output_rate=out_rate,
                output_channels=1,
                prefill_ms=20,
                max_buffer_ms=300,
                trim_target_ms=120,
                fade_ms=2,
            )
            full_sine = _pcm16_sine(16000, 120, freq_hz=440.0, amp=0.5)
            for off in range(0, len(full_sine), 640):
                pipe.push_pcm16(full_sine[off : off + 640])

            out = pipe.read_float32_frames(int(out_rate * 0.08))
            fade_skip = int(out_rate * 0.005)
            body = out[fade_skip:]
            self.assertGreater(max(abs(x) for x in body), 0.2)
            # 相邻样本跳变应受限于 440 Hz 正弦斜率，不存在分片边界硬跳变。
            max_step = max(abs(body[i] - body[i - 1]) for i in range(1, len(body)))
            self.assertLess(max_step, 0.08, f"out_rate={out_rate} 存在异常波形跳变 {max_step}")

    def test_prefill_underrun_and_drift_trimming(self) -> None:
        pipe = AudioRingPipeline(
            input_rate=16000,
            output_rate=48000,
            output_channels=2,
            prefill_ms=60,
            max_buffer_ms=160,
            trim_target_ms=80,
            fade_ms=3,
        )
        # 仅推入 20ms，未达到 60ms 预缓冲前应输出静音。
        pipe.push_pcm16(_pcm16_sine(16000, 20))
        pre = pipe.read_float32_frames(480)
        self.assertTrue(all(x == 0.0 for x in pre))

        # 推入过多帧触发漂移裁切。
        for _ in range(10):
            pipe.push_pcm16(_pcm16_sine(16000, 20))
        st = pipe.stats()
        self.assertGreaterEqual(int(st["trims"]), 1)
        self.assertLessEqual(float(st["buffered_ms"]), 160.0)

        # 连续读取直到耗尽，触发 underrun 并平滑归零。
        tail = []
        for _ in range(20):
            tail = pipe.read_float32_frames(480)
        self.assertGreaterEqual(int(pipe.stats()["underruns"]), 1)
        self.assertEqual(tail[-1], 0.0)

    def test_flush_to_silence_and_end_of_utterance_drain(self) -> None:
        pipe = AudioRingPipeline(
            input_rate=16000,
            output_rate=48000,
            output_channels=1,
            prefill_ms=60,
            max_buffer_ms=200,
            trim_target_ms=100,
            fade_ms=3,
            gain=3.0,
        )
        for _ in range(4):
            pipe.push_pcm16(_pcm16_sine(16000, 20, amp=0.8))
        active = pipe.read_float32_frames(480)
        self.assertLessEqual(max(abs(x) for x in active), 1.0)
        self.assertGreater(max(abs(x) for x in active), 0.5)

        # 立即静音：清掉余下缓冲，只允许极短淡出且末尾为 0。
        pipe.flush_to_silence()
        self.assertEqual(pipe.stats()["buffered_ms"], 0.0)
        silenced = pipe.read_float32_frames(960)
        self.assertEqual(silenced[-1], 0.0)
        after = pipe.read_float32_frames(480)
        self.assertTrue(all(x == 0.0 for x in after))

        # 短按 PTT（40ms < 60ms prefill）：调用 mark_end_of_utterance 后仍应播完再归零，不计为 underrun。
        underruns_before = int(pipe.stats()["underruns"])
        pipe.push_pcm16(_pcm16_sine(16000, 20, amp=0.5))
        pipe.push_pcm16(_pcm16_sine(16000, 20, amp=0.5))
        pipe.mark_end_of_utterance()
        ptt_out = pipe.read_float32_frames(4800)  # 100ms
        self.assertGreater(max(abs(x) for x in ptt_out), 0.1)
        self.assertEqual(ptt_out[-1], 0.0)
        self.assertEqual(int(pipe.stats()["underruns"]), underruns_before)


class ProtocolSessionTests(unittest.TestCase):
    def _new_session(self, **kwargs) -> tuple[AudioRingPipeline, PassportSession]:
        pipe = AudioRingPipeline(prefill_ms=40, max_buffer_ms=160, trim_target_ms=80)
        session = PassportSession(pipe, **kwargs)
        return pipe, session

    def test_handshake_and_incompatible_version(self) -> None:
        _, bad = self._new_session()
        out = bad.handle_message(
            {
                "type": "session.hello",
                "protocol": {"min": "6.0.0", "max": "6.5.0"},
                "capabilities": ["input.audio", "playback.receipts"],
            },
            0.0,
        )
        self.assertEqual(out, [{"type": "error", "code": "protocol-incompatible"}])
        self.assertTrue(bad.should_close)
        self.assertFalse(bad.negotiated)

        _, ok = self._new_session()
        out = ok.handle_message(_hello_msg("bean_001122334455"), 0.0)
        self.assertEqual([m["type"] for m in out], ["session.ready", "voice.ready", "voice.state"])
        self.assertIn("input.push_to_talk", out[0]["capabilities"])
        self.assertIn("voice.feedback", out[0]["capabilities"])
        self.assertEqual(out[1]["inputSampleRate"], 16000)
        self.assertEqual(out[2]["state"], "listening")

    def test_mute_gates_audio_and_never_emits_processing(self) -> None:
        pipe, s = self._new_session(vad_threshold=0.01, vad_hangover_ms=1000)
        s.handle_message(_hello_msg(input_enabled=False), 0.0)
        # 闭麦时丢弃音频。
        s.handle_message({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}, 20.0)
        self.assertEqual(pipe.stats()["buffered_ms"], 0.0)

        # wake + unmute 后允许音频进入并触发 capturing 保活，绝不发送 processing。
        s.handle_message({"type": "wake"}, 30.0)
        s.handle_message({"type": "input.unmute"}, 35.0)
        ev1 = s.handle_message(
            {"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}, 50.0
        )
        self.assertEqual(len(ev1), 1)
        self.assertEqual(ev1[0]["type"], "voice.progress")
        self.assertEqual(ev1[0]["phase"], "capturing")
        self.assertGreater(float(pipe.stats()["buffered_ms"]), 0.0)

        # 持续安静超过 hangover 后，自动结算 turn 并保持 listening。
        for t in range(100, 1200, 20):
            ev = s.handle_message(
                {"type": "input_audio_buffer.append", "audio": _b64(_pcm16_silence(16000, 20))}, float(t)
            )
            if ev:
                self.assertEqual(ev[0]["type"], "voice.result")
                self.assertEqual(ev[0]["status"], "completed")
                break
        else:
            self.fail("安静超时后未自动结束 capturing 反馈")

        # 再次说话后直接闭麦，立即静音并结算。
        s.handle_message({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}, 1300.0)
        mute_ev = s.handle_message({"type": "input.mute"}, 1320.0)
        self.assertEqual(pipe.stats()["buffered_ms"], 0.0)
        self.assertEqual(mute_ev[0]["type"], "voice.result")
        self.assertEqual(mute_ev[0]["status"], "completed")

    def test_ptt_lifecycle_empty_stale_and_cancel(self) -> None:
        pipe, s = self._new_session()
        s.handle_message(_hello_msg(input_enabled=False), 0.0)

        # 正常 PTT：start -> append -> commit。
        ev = s.handle_message({"type": "input_audio_buffer.start", "captureId": "1"}, 100.0)
        self.assertEqual(ev, [{"type": "voice.ptt.started", "captureId": "1"}])
        s.handle_message({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}, 120.0)
        self.assertGreater(float(pipe.stats()["buffered_ms"]), 0.0)

        # 过期 commit 必须被忽略。
        self.assertEqual(s.handle_message({"type": "input_audio_buffer.commit", "captureId": "999"}, 130.0), [])
        self.assertTrue(s.ptt_active)

        done = s.handle_message({"type": "input_audio_buffer.commit", "captureId": "1"}, 140.0)
        self.assertEqual(
            done,
            [
                {"type": "voice.result", "turnId": "ptt-1", "status": "completed"},
                {"type": "voice.state", "state": "listening"},
            ],
        )
        self.assertFalse(s.ptt_active)

        # 空录音 PTT 返回 voice.ptt.empty。
        s.handle_message({"type": "input_audio_buffer.start", "captureId": "2"}, 200.0)
        empty = s.handle_message({"type": "input_audio_buffer.commit", "captureId": "2"}, 210.0)
        self.assertEqual(empty, [{"type": "voice.ptt.empty", "captureId": "2"}])

        # response.cancel 立即清场。
        s.handle_message({"type": "input_audio_buffer.start", "captureId": "3"}, 300.0)
        s.handle_message({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}, 320.0)
        cancelled = s.handle_message({"type": "response.cancel"}, 330.0)
        self.assertFalse(s.ptt_active)
        self.assertEqual(pipe.stats()["buffered_ms"], 0.0)
        self.assertEqual(cancelled, [{"type": "voice.state", "state": "listening"}])


@unittest.skipUnless(HAS_WEBSOCKETS, "需要安装 websockets 才运行回环集成测试")
class LoopbackServerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from tools.antigravity_mic_bridge.server import PassportMicBridgeServer

        self.pipe = AudioRingPipeline(prefill_ms=40, max_buffer_ms=160, trim_target_ms=80)
        self.server = PassportMicBridgeServer(
            host="127.0.0.1",
            port=0,
            pairing_code="2468",
            pipeline=self.pipe,
            output_device_name="test-loopback",
        )
        await self.server.start()
        self.port = self.server.actual_port

    async def asyncTearDown(self) -> None:
        await self.server.stop()

    def _http_get(self, path: str, token: str | None) -> tuple[int, dict]:
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token is not None:
            req.add_header("Authorization", f"Bearer {token}")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=3) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    async def test_health_and_ws_auth(self) -> None:
        import websockets
        from websockets.exceptions import InvalidStatus

        status, body = await asyncio.to_thread(self._http_get, "/api/health", "0000")
        self.assertEqual(status, 401)
        self.assertFalse(body["ok"])

        status, body = await asyncio.to_thread(self._http_get, "/api/health", "2468")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["adapter"], "antigravity-virtual-mic")
        self.assertEqual(body["protocol_version"], "7.0.0")
        self.assertFalse(body["connected"])

        # 携带 Origin 必须被拒绝 (403)。
        with self.assertRaises(InvalidStatus) as ctx:
            async with websockets.connect(
                f"ws://127.0.0.1:{self.port}/api/realtime",
                additional_headers={"Authorization": "Bearer 2468", "Origin": "https://browser.example"},
            ):
                pass
        self.assertEqual(ctx.exception.response.status_code, 403)

    async def test_streaming_ownership_and_reconnect_cleanup(self) -> None:
        import websockets

        url = f"ws://127.0.0.1:{self.port}/api/realtime"
        hdrs = {"Authorization": "Bearer 2468"}

        async with websockets.connect(url, additional_headers=hdrs) as ws1:
            await ws1.send(json.dumps(_hello_msg("bean_111111111111")))
            msgs = [json.loads(await ws1.recv()) for _ in range(3)]
            self.assertEqual([m["type"] for m in msgs], ["session.ready", "voice.ready", "voice.state"])

            # 其他设备连接应收到 busy 并断开。
            async with websockets.connect(url, additional_headers=hdrs) as ws_other:
                await ws_other.send(json.dumps(_hello_msg("bean_222222222222")))
                busy = json.loads(await ws_other.recv())
                self.assertEqual(busy, {"type": "voice.ownership", "state": "busy"})

            # 开麦并推送一帧语音。
            await ws1.send(json.dumps({"type": "wake"}))
            await ws1.send(json.dumps({"type": "input.unmute"}))
            await ws1.send(json.dumps({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))}))
            progress = json.loads(await asyncio.wait_for(ws1.recv(), timeout=2.0))
            self.assertEqual(progress["type"], "voice.progress")
            self.assertGreater(float(self.pipe.stats()["buffered_ms"]), 0.0)

            # 同设备重连应平滑接管。
            async with websockets.connect(url, additional_headers=hdrs) as ws1_reconn:
                await ws1_reconn.send(json.dumps(_hello_msg("bean_111111111111", input_enabled=True)))
                re_msgs = [json.loads(await ws1_reconn.recv()) for _ in range(3)]
                self.assertEqual(re_msgs[0]["type"], "session.ready")
                await ws1_reconn.send(
                    json.dumps({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))})
                )
                await asyncio.sleep(0.05)
                self.assertTrue(self.server.connected)

        # 全部断开后应自动静音。
        await asyncio.sleep(0.05)
        self.assertFalse(self.server.connected)
        self.assertEqual(self.pipe.stats()["buffered_ms"], 0.0)


class WindowRouterTests(unittest.TestCase):
    def test_select_best_window_and_hotkey_parsing(self) -> None:
        windows = [
            {"hwnd": 1, "pid": 100, "process_name": "powershell.exe", "title": "antigravity_mic_bridge"},
            {"hwnd": 2, "pid": 200, "process_name": "Claude.exe", "title": "Claude"},
            {"hwnd": 3, "pid": 300, "process_name": "ChatGPT.exe", "title": "Codex Task"},
            {"hwnd": 4, "pid": 400, "process_name": "Antigravity.exe", "title": "whaletalk-passport"},
        ]
        # 跳过自身/父终端 PID，精准命中进程。
        self.assertEqual(
            select_best_window(windows, ["antigravity"], ignore_pids={100})["hwnd"],
            4,
        )
        self.assertEqual(select_best_window(windows, ["claude"])["hwnd"], 2)
        self.assertEqual(select_best_window(windows, ["codex", "chatgpt"])["hwnd"], 3)
        self.assertIsNone(select_best_window(windows, ["nonexistent-app"]))

        self.assertEqual(parse_hotkey("Win+H"), [0x5B, ord("H")])
        self.assertEqual(parse_hotkey("ctrl+shift+m"), [0x11, 0x10, ord("M")])
        with self.assertRaises(ValueError):
            parse_hotkey("ctrl+unknown_key")

    def test_load_multi_targets_config_overrides(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(
                {
                    "claude": {"port": 3203, "window_keywords": ["claude", "anthropic"], "hotkey": "ctrl+m"},
                    "codex": {"port": 3204},
                },
                tmp,
            )
            tmp_path = Path(tmp.name)
        try:
            targets = load_multi_targets_config(tmp_path)
            by_name = {t["name"]: t for t in targets}
            self.assertEqual(by_name["antigravity"]["port"], 3102)
            self.assertEqual(by_name["claude"]["port"], 3203)
            self.assertEqual(by_name["claude"]["window_keywords"], ["claude", "anthropic"])
            self.assertEqual(by_name["claude"]["hotkey"], "ctrl+m")
            self.assertEqual(by_name["codex"]["port"], 3204)
        finally:
            tmp_path.unlink(missing_ok=True)


@unittest.skipUnless(HAS_WEBSOCKETS, "需要安装 websockets 才运行回环集成测试")
class MultiPortRoutingIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_multi_target_hot_switch_sharing_one_pipeline(self) -> None:
        import websockets
        from tools.antigravity_mic_bridge.server import PassportMicBridgeServer

        pipe = AudioRingPipeline(prefill_ms=40, max_buffer_ms=160, trim_target_ms=80)
        shared_owner = [None]
        events: list[tuple[str, str]] = []
        servers = [
            PassportMicBridgeServer(
                host="127.0.0.1",
                port=0,
                pairing_code="1357",
                pipeline=pipe,
                target_name=name,
                shared_owner_ref=shared_owner,
                on_connected=lambda t: events.append(("connect", t)),
                on_speech_start=lambda t: events.append(("start", t)),
                on_speech_end=lambda t: events.append(("end", t)),
            )
            for name in ("antigravity", "claude", "codex")
        ]
        for s in servers:
            await s.start()
        try:
            hdrs = {"Authorization": "Bearer 1357"}
            for s in servers:
                url = f"ws://127.0.0.1:{s.actual_port}/api/realtime"
                async with websockets.connect(url, additional_headers=hdrs) as ws:
                    await ws.send(json.dumps(_hello_msg("bean_abcdef123456")))
                    for _ in range(3):
                        await ws.recv()
                    await ws.send(json.dumps({"type": "input_audio_buffer.start", "captureId": "1"}))
                    await ws.recv()
                    await ws.send(
                        json.dumps({"type": "input_audio_buffer.append", "audio": _b64(_pcm16_sine(16000, 20))})
                    )
                    await asyncio.sleep(0.03)
                    self.assertGreater(float(pipe.stats()["buffered_ms"]), 0.0)
                    await ws.send(json.dumps({"type": "input_audio_buffer.commit", "captureId": "1"}))
                    await ws.recv()
                    await ws.recv()
            self.assertEqual(
                events,
                [
                    ("connect", "antigravity"),
                    ("start", "antigravity"),
                    ("end", "antigravity"),
                    ("connect", "claude"),
                    ("start", "claude"),
                    ("end", "claude"),
                    ("connect", "codex"),
                    ("start", "codex"),
                    ("end", "codex"),
                ],
            )
        finally:
            for s in servers:
                await s.stop()


if __name__ == "__main__":
    unittest.main()
