"""WhaleTalk Passport GCP 7.0.0 音频子集会话状态机（仅标准库）。"""

from __future__ import annotations

import base64
import binascii

from .audio_pipeline import AudioRingPipeline

PROTOCOL_VERSION = "7.0.0"
INPUT_SAMPLE_RATE = 16000
OUTPUT_SAMPLE_RATE = 24000


def _parse_semver(version: str) -> tuple[int, int, int] | None:
    if not isinstance(version, str):
        return None
    parts = version.strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return (int(parts[0]), int(parts[1]), int(parts[2]))


class PassportSession:
    """处理单个 WhaleTalk Passport WebSocket 连接的协议与语音状态。"""

    def __init__(
        self,
        pipeline: AudioRingPipeline,
        *,
        vad_keepalive: bool = True,
        vad_threshold: float = 0.015,
        vad_hangover_ms: int = 2500,
    ) -> None:
        self.pipeline = pipeline
        self.vad_keepalive = vad_keepalive
        self.vad_threshold = vad_threshold
        self.vad_hangover_ms = vad_hangover_ms

        self.negotiated = False
        self.should_close = False
        self.instance_id: str | None = None
        self.mic_enabled = False

        self.ptt_active = False
        self.ptt_capture_id: str | None = None
        self.ptt_received_bytes = 0

        self.active_turn_id: str | None = None
        self.last_speech_ms: float | None = None
        self._turn_seq = 0

    def _settle_vad_turn(self, status: str) -> list[dict]:
        if not self.active_turn_id:
            return []
        turn_id = self.active_turn_id
        self.active_turn_id = None
        self.last_speech_ms = None
        return [{"type": "voice.result", "turnId": turn_id, "status": status}]

    def handle_message(self, msg: dict, now_ms: float) -> list[dict]:
        """消费设备端发来的单条 JSON 事件，返回待发送给设备的事件列表。"""
        if not isinstance(msg, dict):
            return []
        msg_type = msg.get("type")
        if not isinstance(msg_type, str) or not msg_type:
            return []

        if msg_type == "session.hello":
            return self._handle_hello(msg)

        if not self.negotiated:
            return []

        if msg_type == "wake":
            return []

        if msg_type == "input.unmute":
            self.mic_enabled = True
            return []

        if msg_type == "input.mute":
            self.mic_enabled = False
            self.pipeline.flush_to_silence()
            return self._settle_vad_turn("completed")

        if msg_type == "input_audio_buffer.start":
            capture_id = msg.get("captureId")
            if not isinstance(capture_id, str) or not capture_id:
                return []
            events = self._settle_vad_turn("cancelled")
            self.pipeline.flush_to_silence()
            self.ptt_active = True
            self.ptt_capture_id = capture_id
            self.ptt_received_bytes = 0
            events.append({"type": "voice.ptt.started", "captureId": capture_id})
            return events

        if msg_type == "input_audio_buffer.append":
            return self._handle_append(msg, now_ms)

        if msg_type == "input_audio_buffer.commit":
            capture_id = msg.get("captureId")
            if not isinstance(capture_id, str) or not self.ptt_active or capture_id != self.ptt_capture_id:
                return []
            received = self.ptt_received_bytes
            self.ptt_active = False
            self.ptt_capture_id = None
            self.ptt_received_bytes = 0
            if received == 0:
                self.pipeline.flush_to_silence()
                return [{"type": "voice.ptt.empty", "captureId": capture_id}]
            self.pipeline.mark_end_of_utterance()
            return [
                {"type": "voice.result", "turnId": f"ptt-{capture_id}", "status": "completed"},
                {"type": "voice.state", "state": "listening"},
            ]

        if msg_type == "response.cancel":
            events: list[dict] = []
            if self.ptt_active:
                self.ptt_active = False
                self.ptt_capture_id = None
                self.ptt_received_bytes = 0
            self.pipeline.flush_to_silence()
            events.extend(self._settle_vad_turn("cancelled"))
            events.append({"type": "voice.state", "state": "listening"})
            return events

        if msg_type in ("playback.started", "playback.ended", "playback.cancelled"):
            return []

        return []

    def _handle_hello(self, msg: dict) -> list[dict]:
        protocol = msg.get("protocol") if isinstance(msg.get("protocol"), dict) else {}
        p_min = _parse_semver(protocol.get("min", ""))
        p_max = _parse_semver(protocol.get("max", ""))
        target = (7, 0, 0)
        caps = msg.get("capabilities") if isinstance(msg.get("capabilities"), list) else []
        version_ok = p_min is not None and p_max is not None and p_min <= target <= p_max
        caps_ok = "input.audio" in caps and "playback.receipts" in caps

        if not (version_ok and caps_ok):
            self.negotiated = False
            self.should_close = True
            return [{"type": "error", "code": "protocol-incompatible"}]

        client = msg.get("client") if isinstance(msg.get("client"), dict) else {}
        inst = client.get("instance_id")
        self.instance_id = inst.strip() if isinstance(inst, str) and inst.strip() else None

        connection = msg.get("connection") if isinstance(msg.get("connection"), dict) else {}
        self.mic_enabled = bool(connection.get("input_enabled", False))
        self.negotiated = True
        self.should_close = False

        return [
            {
                "type": "session.ready",
                "protocol_version": PROTOCOL_VERSION,
                "capabilities": [
                    "input.audio",
                    "playback.receipts",
                    "voice.feedback",
                    "input.push_to_talk",
                ],
            },
            {
                "type": "voice.ready",
                "inputSampleRate": INPUT_SAMPLE_RATE,
                "outputSampleRate": OUTPUT_SAMPLE_RATE,
            },
            {
                "type": "voice.state",
                "state": "listening",
            },
        ]

    def _handle_append(self, msg: dict, now_ms: float) -> list[dict]:
        if not self.mic_enabled and not self.ptt_active:
            return []
        audio_b64 = msg.get("audio")
        if not isinstance(audio_b64, str) or not audio_b64:
            return []
        try:
            pcm_bytes = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            return []
        if not pcm_bytes or len(pcm_bytes) % 2 != 0:
            return []

        rms = self.pipeline.push_pcm16(pcm_bytes)
        if self.ptt_active:
            self.ptt_received_bytes += len(pcm_bytes)
            return []

        if not self.vad_keepalive:
            return []

        if rms >= self.vad_threshold:
            self.last_speech_ms = now_ms
            if self.active_turn_id is None:
                self._turn_seq += 1
                self.active_turn_id = f"mic-{self._turn_seq}"
                return [{"type": "voice.progress", "turnId": self.active_turn_id, "phase": "capturing"}]
            return []

        return self.tick(now_ms)

    def tick(self, now_ms: float) -> list[dict]:
        """周期检查静音超时，按需结束持续开麦的收音反馈周期。"""
        if (
            self.vad_keepalive
            and self.active_turn_id is not None
            and not self.ptt_active
            and self.last_speech_ms is not None
            and (now_ms - self.last_speech_ms) >= self.vad_hangover_ms
        ):
            return self._settle_vad_turn("completed")
        return []

    def on_disconnect(self) -> None:
        """连接断开时复位状态并立刻静音，避免虚拟麦残留卡音。"""
        self.mic_enabled = False
        self.ptt_active = False
        self.ptt_capture_id = None
        self.ptt_received_bytes = 0
        self.active_turn_id = None
        self.last_speech_ms = None
        self.pipeline.flush_to_silence()
