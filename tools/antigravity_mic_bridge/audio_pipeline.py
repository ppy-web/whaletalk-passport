"""低延迟 PCM 环形缓冲、相位连续重采样、抖动吸收与能量计算（仅标准库）。"""

from __future__ import annotations

from collections import deque
import math
import struct
import threading
import time


class AudioRingPipeline:
    """线程安全的 16kHz PCM16 -> 目标采样率 float32 音频管道。"""

    def __init__(
        self,
        input_rate: int = 16000,
        output_rate: int = 48000,
        output_channels: int = 2,
        prefill_ms: int = 60,
        max_buffer_ms: int = 160,
        trim_target_ms: int = 80,
        fade_ms: int = 3,
        gain: float = 1.0,
    ) -> None:
        if input_rate <= 0 or output_rate <= 0:
            raise ValueError("采样率必须为正整数")
        if output_channels < 1:
            raise ValueError("输出声道数必须 >= 1")
        if not (0 <= prefill_ms <= trim_target_ms <= max_buffer_ms):
            raise ValueError("缓冲水位需满足 0 <= prefill_ms <= trim_target_ms <= max_buffer_ms")
        if fade_ms < 0:
            raise ValueError("fade_ms 不能为负")
        if gain < 0.0:
            raise ValueError("gain 不能为负")

        self.input_rate = input_rate
        self.output_rate = output_rate
        self.output_channels = output_channels
        self.gain = gain

        self._prefill_samples = max(0, int(round(output_rate * prefill_ms / 1000.0)))
        self._max_buffer_samples = max(1, int(round(output_rate * max_buffer_ms / 1000.0)))
        self._trim_target_samples = max(0, int(round(output_rate * trim_target_ms / 1000.0)))
        self._fade_samples = max(1, int(round(output_rate * fade_ms / 1000.0))) if fade_ms > 0 else 0

        self._ratio = input_rate / float(output_rate)
        self._lock = threading.Lock()
        self._buffer: deque[float] = deque()

        # 重采样状态（仅由写入侧在锁内更新）
        self._prev_sample: float | None = None
        self._phase: float = 0.0

        # 播放状态（由读取侧和 flush 在锁内更新）
        self._playing: bool = False
        self._drain_tail: bool = False
        self._fade_in_remaining: int = 0
        self._fade_out_remaining: int = 0
        self._fade_out_start: float = 0.0
        self._last_output_sample: float = 0.0

        # 运行统计
        self._underruns: int = 0
        self._trims: int = 0
        self._last_rms: float = 0.0
        self._last_push_mono: float = 0.0

    @staticmethod
    def _clamp(value: float) -> float:
        if value > 1.0:
            return 1.0
        if value < -1.0:
            return -1.0
        return value

    def _resample_append(self, samples: list[float]) -> None:
        """相位连续线性插值重采样，避免分包边界产生咔嗒声。"""
        if not samples:
            return
        if self.input_rate == self.output_rate:
            self._buffer.extend(samples)
            self._prev_sample = samples[-1]
            return

        prev = self._prev_sample if self._prev_sample is not None else samples[0]
        phase = self._phase
        step = self._ratio
        idx = 0
        count = len(samples)
        out: list[float] = []

        # phase 表示当前输出点在 [prev, samples[0]] 或 [samples[idx-1], samples[idx]] 间的偏移：
        # 约定 phase in [0, 1) 时对应 prev 与 samples[0] 之间；phase >= 1 时推进输入样本窗口。
        while True:
            while phase >= 1.0:
                prev = samples[idx]
                idx += 1
                phase -= 1.0
                if idx >= count:
                    break
            if idx >= count:
                break
            curr = samples[idx]
            out.append(prev + (curr - prev) * phase)
            phase += step

        self._buffer.extend(out)
        self._prev_sample = prev
        self._phase = phase

    def push_pcm16(self, pcm_bytes: bytes) -> float:
        """写入 16kHz PCM16LE 单声道数据，返回输入帧归一化 RMS 能量（0.0~1.0）。"""
        if len(pcm_bytes) % 2 != 0:
            raise ValueError("PCM16 字节长度必须为偶数")
        if not pcm_bytes:
            return 0.0

        sample_count = len(pcm_bytes) // 2
        raw_samples = struct.unpack(f"<{sample_count}h", pcm_bytes)
        gain = self.gain
        scaled: list[float] = []
        sq_sum = 0.0
        for s in raw_samples:
            norm = s / 32768.0
            sq_sum += norm * norm
            if gain != 1.0:
                norm = self._clamp(norm * gain)
            scaled.append(norm)

        rms = min(1.0, math.sqrt(sq_sum / sample_count))

        with self._lock:
            self._last_rms = rms
            self._last_push_mono = time.monotonic()
            self._drain_tail = False
            self._resample_append(scaled)
            if len(self._buffer) > self._max_buffer_samples:
                drop = len(self._buffer) - self._trim_target_samples
                for _ in range(drop):
                    self._buffer.popleft()
                self._trims += 1
                if self._playing and self._fade_samples > 0:
                    self._fade_in_remaining = max(self._fade_in_remaining, self._fade_samples)
        return rms

    def mark_end_of_utterance(self) -> None:
        """标记一段按键对讲结束：允许现有缓冲（含短句）播完并自然淡出归零。"""
        with self._lock:
            self._prev_sample = None
            self._phase = 0.0
            if self._buffer:
                self._drain_tail = True

    def flush_to_silence(self) -> None:
        """立即丢弃未播放音频并平滑淡出至静音（用于闭麦、取消或断连）。"""
        with self._lock:
            self._buffer.clear()
            self._prev_sample = None
            self._phase = 0.0
            self._drain_tail = False
            if self._playing and self._fade_samples > 0 and abs(self._last_output_sample) > 1e-6:
                self._fade_out_remaining = self._fade_samples
                self._fade_out_start = self._last_output_sample
            else:
                self._fade_out_remaining = 0
                self._fade_out_start = 0.0
                self._last_output_sample = 0.0
            self._playing = False
            self._fade_in_remaining = 0
            self._last_rms = 0.0
            self._last_push_mono = 0.0

    def set_gain(self, gain: float) -> None:
        """实时调整输入增益倍数（0.0~10.0），不中断当前音频通路。"""
        val = float(gain)
        if not (0.0 <= val <= 10.0):
            raise ValueError("gain 必须在 0.0 到 10.0 之间")
        with self._lock:
            self.gain = val

    def read_float32_frames(self, frame_count: int) -> list[float]:
        """读取 frame_count 帧交错 float32 样本供音频输出回调使用。"""
        if frame_count <= 0:
            return []

        channels = self.output_channels
        mono_out = [0.0] * frame_count

        with self._lock:
            if not self._playing:
                ready = len(self._buffer) >= self._prefill_samples or (
                    self._drain_tail and len(self._buffer) > 0
                )
                if ready and len(self._buffer) > 0:
                    self._playing = True
                    self._fade_out_remaining = 0
                    self._fade_in_remaining = self._fade_samples

            for i in range(frame_count):
                if self._playing:
                    if self._buffer:
                        sample = self._buffer.popleft()
                        if self._fade_in_remaining > 0 and self._fade_samples > 0:
                            done = self._fade_samples - self._fade_in_remaining + 1
                            sample *= done / float(self._fade_samples)
                            self._fade_in_remaining -= 1
                        self._last_output_sample = sample
                        mono_out[i] = sample
                    else:
                        if not self._drain_tail:
                            self._underruns += 1
                        self._playing = False
                        self._drain_tail = False
                        if self._fade_samples > 0 and abs(self._last_output_sample) > 1e-6:
                            self._fade_out_remaining = self._fade_samples
                            self._fade_out_start = self._last_output_sample
                        else:
                            self._last_output_sample = 0.0

                if not self._playing and self._fade_out_remaining > 0 and self._fade_samples > 0:
                    self._fade_out_remaining -= 1
                    scale = self._fade_out_remaining / float(self._fade_samples)
                    sample = self._fade_out_start * scale
                    self._last_output_sample = sample
                    mono_out[i] = sample
                    if self._fade_out_remaining == 0:
                        self._last_output_sample = 0.0

        if channels == 1:
            return mono_out

        interleaved = [0.0] * (frame_count * channels)
        for i, sample in enumerate(mono_out):
            base = i * channels
            for ch in range(channels):
                interleaved[base + ch] = sample
        return interleaved

    def stats(self) -> dict[str, float | int | bool]:
        """返回当前缓冲与运行统计快照。"""
        now = time.monotonic()
        with self._lock:
            buffered_ms = len(self._buffer) * 1000.0 / self.output_rate
            idle_expired = (
                not self._playing
                and len(self._buffer) == 0
                and (self._last_push_mono == 0.0 or (now - self._last_push_mono) > 0.35)
            )
            active_rms = 0.0 if idle_expired else self._last_rms
            return {
                "buffered_ms": round(buffered_ms, 1),
                "underruns": self._underruns,
                "trims": self._trims,
                "playing": self._playing,
                "last_rms": round(active_rms, 4),
            }
