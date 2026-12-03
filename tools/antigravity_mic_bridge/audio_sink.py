"""基于 sounddevice / PortAudio 的虚拟音频设备解析与实时输出。"""

from __future__ import annotations

import math
import time
from typing import Any

from .audio_pipeline import AudioRingPipeline

_HOST_API_PRIORITY = {
    "windows wasapi": 0,
    "windows directsound": 1,
    "mme": 2,
    "windows wdm-ks": 3,
}


def _import_audio_deps() -> tuple[Any, Any]:
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "缺少音频输出依赖（sounddevice / numpy）。请先通过 start.ps1 启动，"
            "或在 .tools/mic-bridge-venv 中安装 tools/antigravity_mic_bridge/requirements.txt。"
        ) from exc
    return sd, np


def _host_api_rank(hostapi_name: str) -> int:
    return _HOST_API_PRIORITY.get(hostapi_name.strip().lower(), 10)


def _is_virtual_cable_name(name: str) -> bool:
    lower = name.lower()
    return "cable input" in lower or "vb-audio virtual cable" in lower


def list_output_devices() -> list[dict[str, Any]]:
    """枚举本机所有可用音频输出设备（按推荐驱动优先级排序）。"""
    sd, _ = _import_audio_deps()
    hostapis = sd.query_hostapis()
    devices = sd.query_devices()
    results: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        max_out = int(dev.get("max_output_channels", 0) or 0)
        if max_out <= 0:
            continue
        api_idx = int(dev.get("hostapi", 0) or 0)
        api_name = str(hostapis[api_idx].get("name", "")) if 0 <= api_idx < len(hostapis) else ""
        name = str(dev.get("name", f"Device {idx}"))
        default_rate = int(round(float(dev.get("default_samplerate", 48000) or 48000)))
        results.append(
            {
                "index": idx,
                "name": name,
                "hostapi": api_name,
                "default_samplerate": default_rate,
                "max_output_channels": max_out,
                "is_virtual_cable": _is_virtual_cable_name(name),
            }
        )
    return results


def resolve_output_device(device_query: str | None = None) -> dict[str, Any]:
    """解析目标输出设备；未指定时自动选择 VB-Cable 的 CABLE Input。"""
    devices = list_output_devices()
    if not devices:
        raise RuntimeError("系统未检测到任何音频输出设备。")

    if device_query is None or not device_query.strip():
        virtual = [d for d in devices if d["is_virtual_cable"]]
        if not virtual:
            raise RuntimeError(
                "未检测到 VB-Cable 虚拟声卡（CABLE Input）。\n"
                "请先安装免费的 VB-Audio Virtual Cable（https://vb-audio.com/Cable/）：\n"
                "1. 下载并解压，以管理员身份运行 VBCABLE_Setup_x64.exe 安装后重启电脑；\n"
                "2. 到 Windows「声音设置 → 输出」确认默认播放设备仍为你的耳机或音箱；\n"
                "3. 运行 --list-devices 检查是否出现 CABLE Input。\n"
                "（默认不会自动输出到实体音箱，以免产生回声啸叫；如确需指定其他设备，请传 --device）"
            )
        virtual.sort(key=lambda d: (_host_api_rank(d["hostapi"]), d["index"]))
        return virtual[0]

    query = device_query.strip()
    if query.isdigit():
        target_idx = int(query)
        for dev in devices:
            if dev["index"] == target_idx:
                return dev
        raise RuntimeError(f"未找到编号为 {target_idx} 的音频输出设备，请运行 --list-devices 查看。")

    lowered = query.lower()
    matches = [d for d in devices if lowered in d["name"].lower()]
    if not matches:
        raise RuntimeError(f"未找到名称包含 '{query}' 的音频输出设备，请运行 --list-devices 查看。")
    matches.sort(key=lambda d: (_host_api_rank(d["hostapi"]), d["index"]))
    return matches[0]


class SoundDeviceAudioSink:
    """将 AudioRingPipeline 中的浮点音频连续写入指定输出设备。"""

    def __init__(
        self,
        pipeline: AudioRingPipeline,
        device_info: dict[str, Any],
        *,
        blocksize: int = 480,
    ) -> None:
        self.sd, self.np = _import_audio_deps()
        self.pipeline = pipeline
        self.device_info = device_info
        self.blocksize = blocksize
        self._stream: Any = None
        self.callback_errors = 0

    def _callback(self, outdata: Any, frames: int, time_info: Any, status: Any) -> None:
        del time_info
        if status:
            self.callback_errors += 1
        samples = self.pipeline.read_float32_frames(frames)
        arr = self.np.asarray(samples, dtype=self.np.float32).reshape(
            (frames, self.pipeline.output_channels)
        )
        outdata[:] = arr

    def start(self) -> None:
        if self._stream is not None:
            return
        self._stream = self.sd.OutputStream(
            device=self.device_info["index"],
            samplerate=self.pipeline.output_rate,
            channels=self.pipeline.output_channels,
            dtype="float32",
            blocksize=self.blocksize,
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> None:
        if self._stream is None:
            return
        try:
            self._stream.stop()
        finally:
            self._stream.close()
            self._stream = None

    def __enter__(self) -> "SoundDeviceAudioSink":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def play_self_test_tone(
    device_info: dict[str, Any],
    *,
    duration_s: float = 1.0,
    freq_hz: float = 440.0,
) -> None:
    """向指定虚拟声卡发送一段平滑 440 Hz 测试音，用于无硬件连通性自检。"""
    sd, np = _import_audio_deps()
    sample_rate = int(device_info["default_samplerate"])
    channels = min(2, int(device_info["max_output_channels"]))
    total_frames = max(1, int(round(sample_rate * duration_s)))
    fade_frames = max(1, int(round(sample_rate * 0.02)))

    t = np.arange(total_frames, dtype=np.float32) / float(sample_rate)
    wave = 0.25 * np.sin(2.0 * math.pi * freq_hz * t)
    if total_frames > fade_frames * 2:
        ramp = np.linspace(0.0, 1.0, fade_frames, dtype=np.float32)
        wave[:fade_frames] *= ramp
        wave[-fade_frames:] *= ramp[::-1]

    audio = np.repeat(wave[:, None], channels, axis=1).astype(np.float32)
    sd.play(audio, samplerate=sample_rate, device=device_info["index"], blocking=True)
    time.sleep(0.05)
