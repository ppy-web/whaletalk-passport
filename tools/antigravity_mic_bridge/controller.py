"""本地网页控制台与桥接服务的核心控制器：配置校验、热更新、状态聚合与设备动作。"""

from __future__ import annotations

import asyncio
from collections import deque
import copy
import errno
import json
import math
import os
from pathlib import Path
import struct
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .server import PassportMicBridgeServer

from .audio_pipeline import AudioRingPipeline
from .audio_sink import SoundDeviceAudioSink, list_output_devices, play_self_test_tone, resolve_output_device
from .auth import generate_pairing_code, list_lan_ipv4_addresses, redact, validate_pairing_code
from .window_router import (
    default_ignored_pids,
    default_multi_targets,
    focus_window_by_keywords,
    list_visible_windows,
    parse_hotkey,
    select_best_window,
    send_hotkey,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def default_ui_config_path() -> Path:
    """返回网页控制台默认配置文件路径（支持环境变量、仓库源码和独立解压包）。"""
    env_path = os.environ.get("WHALETALK_MIC_BRIDGE_CONFIG", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    pkg_dir = Path(__file__).resolve().parent
    if pkg_dir.parent.name == "tools" and (pkg_dir.parent.parent / "CMakeLists.txt").exists():
        return pkg_dir.parent.parent / ".tools" / "mic-bridge-ui-config.json"
    return pkg_dir.parent / "config" / "mic-bridge-ui-config.json"


DEFAULT_UI_CONFIG_PATH = default_ui_config_path()


def _default_config() -> dict[str, Any]:
    targets = []
    for item in default_multi_targets():
        item["enabled"] = True
        targets.append(item)
    return {
        "mode": "multi",
        "host": "0.0.0.0",
        "single_port": 3101,
        "pairing_code": generate_pairing_code(),
        "device_query": "",
        "no_audio": False,
        "gain": 1.0,
        "prefill_ms": 60,
        "max_buffer_ms": 160,
        "auto_focus": True,
        "trigger_win_h": False,
        "vad_keepalive": True,
        "auto_enter": True,
        "auto_enter_delay_ms": 1200,
        "targets": targets,
    }


def _build_test_tone_chunks(
    sample_rate: int = 16000,
    duration_s: float = 1.0,
    freq_hz: float = 440.0,
    chunk_ms: int = 20,
) -> list[bytes]:
    """生成 16kHz PCM16 测试音分片，用于运行中无缝写入活跃音频管道。"""
    total_samples = max(1, int(round(sample_rate * duration_s)))
    fade_samples = max(1, int(round(sample_rate * 0.02)))
    pcm_values: list[int] = []
    for i in range(total_samples):
        env = 1.0
        if i < fade_samples:
            env = (i + 1) / float(fade_samples)
        elif i >= total_samples - fade_samples:
            env = max(0.0, (total_samples - i) / float(fade_samples))
        val = 0.25 * env * math.sin(2.0 * math.pi * freq_hz * i / float(sample_rate))
        pcm_values.append(int(max(-32767, min(32767, round(val * 32767.0)))))

    chunk_samples = max(1, int(round(sample_rate * chunk_ms / 1000.0)))
    chunks: list[bytes] = []
    for off in range(0, len(pcm_values), chunk_samples):
        part = pcm_values[off : off + chunk_samples]
        chunks.append(struct.pack(f"<{len(part)}h", *part))
    return chunks


class BridgeController:
    """统一管理桥接服务启停、配置校验持久化、实时统计与事件订阅。"""

    HOTKEY_FOCUS_DELAY_S: float = 0.08
    HOTKEY_END_DRAIN_DELAY_S: float = 0.25

    def __init__(self, config_path: Path | str | None = None) -> None:
        self.config_path = Path(config_path) if config_path is not None else default_ui_config_path()
        self._lifecycle_lock = asyncio.Lock()
        self._test_tone_lock = asyncio.Lock()
        self._speech_seq: int = 0
        self._active_hotkey_open: bool = False

        self._logs: deque[dict[str, str]] = deque(maxlen=150)
        self._subscribers: set[asyncio.Queue[str]] = set()

        self._config = self._load_config()
        self._pipeline: AudioRingPipeline | None = None
        self._sink: SoundDeviceAudioSink | None = None
        self._servers: list[PassportMicBridgeServer] = []
        self._shared_owner_ref: list[Any] = [None]
        self._running = False
        self._output_device_name = "未启动"
        self._test_tone_active = False
        self._last_error: str | None = None
        self._last_error_code: str | None = None

        self._devices: list[dict[str, Any]] = []
        self._has_virtual_cable = False
        self._windows: list[dict[str, Any]] = []
        self._dsh_status: str = "unknown"

    def _load_config(self) -> dict[str, Any]:
        cfg = _default_config()
        if not self.config_path.exists():
            return cfg
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return self._validate_and_merge(cfg, raw)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            self._append_log("warn", f"本地配置读取异常，已使用默认配置: {exc}")
        return cfg

    def _save_config(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(self._config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            self._append_log("warn", f"保存本地配置文件失败: {exc}")

    @staticmethod
    def _validate_port(value: Any, label: str) -> int:
        if isinstance(value, bool):
            raise ValueError(f"{label} 端口必须是整数")
        port = int(value)
        if not (1 <= port <= 65535):
            raise ValueError(f"{label} 端口必须在 1 到 65535 之间")
        return port

    @classmethod
    def _validate_target_patch(cls, current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
        updated = copy.deepcopy(current)
        if "enabled" in patch:
            updated["enabled"] = bool(patch["enabled"])
        if "port" in patch:
            updated["port"] = cls._validate_port(patch["port"], updated["label"])
        if "window_keywords" in patch:
            raw_kws = patch["window_keywords"]
            if isinstance(raw_kws, str):
                kws = [k.strip() for k in raw_kws.split(",") if k.strip()]
            elif isinstance(raw_kws, list):
                if not all(isinstance(k, str) for k in raw_kws):
                    raise ValueError(f"{updated['label']} 窗口关键词格式错误")
                kws = [k.strip() for k in raw_kws if k.strip()]
            else:
                raise ValueError(f"{updated['label']} 窗口关键词格式错误")
            if not kws:
                raise ValueError(f"{updated['label']} 窗口关键词不能为空")
            updated["window_keywords"] = kws
        if "hotkey" in patch:
            hk = patch["hotkey"]
            if hk is None or (isinstance(hk, str) and not hk.strip()):
                updated["hotkey"] = None
            elif isinstance(hk, str):
                parse_hotkey(hk)
                updated["hotkey"] = hk.strip().lower()
            else:
                raise ValueError(f"{updated['label']} 快捷键格式错误")
        return updated

    @classmethod
    def _validate_and_merge(cls, base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
        merged = copy.deepcopy(base)

        if "mode" in patch:
            mode = str(patch["mode"]).strip().lower()
            if mode not in ("multi", "single"):
                raise ValueError("运行模式只能是 multi 或 single")
            merged["mode"] = mode

        if "host" in patch:
            host = str(patch["host"]).strip()
            if not host:
                raise ValueError("监听地址不能为空")
            merged["host"] = host

        if "single_port" in patch:
            merged["single_port"] = cls._validate_port(patch["single_port"], "单软件模式")

        if "pairing_code" in patch:
            code = str(patch["pairing_code"]).strip()
            if not validate_pairing_code(code):
                raise ValueError("配对码必须为 4 位纯数字（如 1234），或至少 24 位无空白令牌")
            merged["pairing_code"] = code

        if "device_query" in patch:
            merged["device_query"] = str(patch["device_query"] or "").strip()

        if "no_audio" in patch:
            merged["no_audio"] = bool(patch["no_audio"])

        if "gain" in patch:
            gain = round(float(patch["gain"]), 2)
            if not (0.1 <= gain <= 5.0):
                raise ValueError("麦克风音量增益需在 0.1 到 5.0 倍之间")
            merged["gain"] = gain

        if "prefill_ms" in patch:
            prefill = int(patch["prefill_ms"])
            if not (0 <= prefill <= 200):
                raise ValueError("预缓冲 prefill_ms 需在 0 到 200 ms 之间")
            merged["prefill_ms"] = prefill

        if "max_buffer_ms" in patch:
            max_buf = int(patch["max_buffer_ms"])
            if not (40 <= max_buf <= 400):
                raise ValueError("最大缓冲上限需在 40 到 400 ms 之间")
            merged["max_buffer_ms"] = max_buf

        if merged["max_buffer_ms"] < merged["prefill_ms"] + 20:
            raise ValueError("最大缓冲上限必须至少比预缓冲大 20 ms")

        for flag in ("auto_focus", "trigger_win_h", "vad_keepalive", "auto_enter"):
            if flag in patch:
                merged[flag] = bool(patch[flag])

        if "auto_enter_delay_ms" in patch:
            if isinstance(patch["auto_enter_delay_ms"], bool):
                raise ValueError("自动回车等待时间必须是整数毫秒")
            delay_ms = int(patch["auto_enter_delay_ms"])
            if not (100 <= delay_ms <= 5000):
                raise ValueError("自动回车等待时间需在 100 到 5000 ms 之间")
            merged["auto_enter_delay_ms"] = delay_ms

        if "targets" in patch:
            raw_targets = patch["targets"]
            by_name = {t["name"]: t for t in merged["targets"]}
            if isinstance(raw_targets, list):
                for item in raw_targets:
                    if isinstance(item, dict) and item.get("name") in by_name:
                        name = str(item["name"])
                        by_name[name] = cls._validate_target_patch(by_name[name], item)
            elif isinstance(raw_targets, dict):
                for name, item in raw_targets.items():
                    if name in by_name and isinstance(item, dict):
                        by_name[name] = cls._validate_target_patch(by_name[name], item)
            else:
                raise ValueError("targets 配置格式错误")
            merged["targets"] = [by_name[t["name"]] for t in merged["targets"]]

        enabled_targets = [t for t in merged["targets"] if t.get("enabled")]
        if merged["mode"] == "multi":
            if not enabled_targets:
                raise ValueError("多软件模式下至少要启用一个软件通道")
            ports = [int(t["port"]) for t in enabled_targets]
            if len(ports) != len(set(ports)):
                raise ValueError("已启用软件的监听端口不能重复")

        return merged

    def subscribe(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[str]) -> None:
        self._subscribers.discard(queue)

    def _emit_event(self, kind: str = "state") -> None:
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(kind)
            except asyncio.QueueFull:
                pass

    def _append_log(self, level: str, message: str) -> None:
        self._logs.append(
            {
                "time": time.strftime("%H:%M:%S"),
                "level": level,
                "message": redact(message),
            }
        )
        self._emit_event("state")

    def clear_logs(self) -> None:
        self._logs.clear()
        self._emit_event("state")

    def _active_specs(self) -> list[dict[str, Any]]:
        if self._config["mode"] == "multi":
            return [copy.deepcopy(t) for t in self._config["targets"] if t.get("enabled")]
        return [
            {
                "name": "antigravity",
                "label": "Antigravity",
                "enabled": True,
                "port": int(self._config["single_port"]),
                "window_keywords": ["antigravity"],
                "hotkey": None,
            }
        ]

    def _target_spec_by_name(self, name: str) -> dict[str, Any] | None:
        for item in self._config["targets"]:
            if item["name"] == name:
                return item
        if name == "antigravity":
            return {"name": "antigravity", "label": "Antigravity", "window_keywords": ["antigravity"], "hotkey": None}
        return None

    def _safe_focus(self, label: str, keywords: list[str], *, log_miss: bool = False) -> bool:
        try:
            matched = focus_window_by_keywords(keywords)
            if matched:
                self._append_log("info", f"[{label}] 已切到桌面窗口：{matched}")
                return True
            if log_miss:
                self._append_log("warn", f"[{label}] 没找到匹配的桌面窗口，保持当前窗口")
        except Exception as exc:
            self._append_log("warn", f"[{label}] 切换桌面窗口异常: {exc}")
        return False

    def _safe_hotkey(
        self,
        label: str,
        hotkey: str,
        *,
        log_trigger: bool = False,
        log_msg: str | None = None,
    ) -> None:
        try:
            ok = send_hotkey(hotkey)
            if ok:
                if log_msg:
                    self._append_log("info", log_msg)
                elif log_trigger:
                    self._append_log("info", f"[{label}] 开始收音，已触发快捷键 {hotkey.upper()}")
            else:
                self._append_log("warn", f"[{label}] 触发快捷键 {hotkey.upper()} 未生效")
        except Exception as exc:
            self._append_log("warn", f"[{label}] 发送快捷键异常: {exc}")

    def _schedule_hotkey(
        self,
        label: str,
        hotkey: str,
        delay_s: float,
        expected_seq: int,
        *,
        log_trigger: bool,
        log_msg: str | None = None,
        on_fired: Callable[[], None] | None = None,
    ) -> None:
        def _fire() -> None:
            if self._speech_seq != expected_seq:
                return
            self._safe_hotkey(label, hotkey, log_trigger=log_trigger, log_msg=log_msg)
            if on_fired is not None:
                on_fired()

        if delay_s > 0:
            try:
                loop = asyncio.get_running_loop()
                loop.call_later(delay_s, _fire)
                return
            except RuntimeError:
                pass
        _fire()

    def _handle_connected(self, target_name: str) -> None:
        spec = self._target_spec_by_name(target_name)
        label = spec["label"] if spec else target_name
        if self._config["mode"] == "multi" and self._config["auto_focus"] and spec:
            self._safe_focus(label, spec["window_keywords"], log_miss=True)
        self._emit_event("state")

    def _handle_disconnected(self, target_name: str) -> None:
        del target_name
        self._speech_seq += 1
        self._active_hotkey_open = False
        self._emit_event("state")

    def _handle_speech_start(self, target_name: str) -> None:
        self._speech_seq += 1
        self._active_hotkey_open = False
        seq = self._speech_seq
        spec = self._target_spec_by_name(target_name)
        label = spec["label"] if spec else target_name
        did_focus = False
        if self._config["mode"] == "multi" and self._config["auto_focus"] and spec:
            did_focus = self._safe_focus(label, spec["window_keywords"], log_miss=False)
        hotkey = (spec.get("hotkey") if spec else None) or (
            "win+h" if self._config["trigger_win_h"] else None
        )
        if hotkey:
            delay = self.HOTKEY_FOCUS_DELAY_S if did_focus else 0.0
            self._schedule_hotkey(
                label,
                hotkey,
                delay,
                seq,
                log_trigger=True,
                on_fired=lambda: setattr(self, "_active_hotkey_open", True),
            )
        self._emit_event("state")

    def _handle_speech_end(self, target_name: str) -> None:
        seq = self._speech_seq
        spec = self._target_spec_by_name(target_name)
        label = spec["label"] if spec else target_name
        hotkey = (spec.get("hotkey") if spec else None) or (
            "win+h" if self._config["trigger_win_h"] else None
        )
        drain_delay = self.HOTKEY_END_DRAIN_DELAY_S if hotkey else 0.0
        if hotkey:
            self._schedule_hotkey(
                label,
                hotkey,
                drain_delay,
                seq,
                log_trigger=False,
                on_fired=lambda: setattr(self, "_active_hotkey_open", False),
            )
        if self._config["auto_enter"]:
            enter_delay = drain_delay + (int(self._config["auto_enter_delay_ms"]) / 1000.0)
            self._schedule_hotkey(
                label,
                "enter",
                enter_delay,
                seq,
                log_trigger=False,
                log_msg=f"[{label}] 已自动按回车发送",
            )
        self._emit_event("state")

    def _handle_speech_cancel(self, target_name: str) -> None:
        was_open = self._active_hotkey_open
        self._speech_seq += 1
        self._active_hotkey_open = False
        seq = self._speech_seq
        spec = self._target_spec_by_name(target_name)
        label = spec["label"] if spec else target_name
        hotkey = (spec.get("hotkey") if spec else None) or (
            "win+h" if self._config["trigger_win_h"] else None
        )
        if hotkey and was_open:
            self._schedule_hotkey(label, hotkey, 0.0, seq, log_trigger=False)
        self._emit_event("state")

    async def _stop_unlocked(self) -> None:
        self._speech_seq += 1
        self._active_hotkey_open = False
        servers = list(self._servers)
        sink = self._sink
        self._servers = []
        self._sink = None
        self._pipeline = None
        self._shared_owner_ref = [None]
        self._running = False
        self._output_device_name = "未启动"

        for srv in servers:
            try:
                await srv.stop()
            except Exception:
                pass
        if sink is not None:
            try:
                sink.stop()
            except Exception:
                pass

    async def _start_unlocked(self) -> dict[str, Any]:
        if self._running:
            return {"ok": True}

        self._last_error = None
        self._last_error_code = None

        device_info = None
        output_rate = 48000
        output_channels = 2
        output_name = "无声卡联调模式"

        if not self._config["no_audio"]:
            try:
                device_info = await asyncio.to_thread(
                    resolve_output_device,
                    self._config["device_query"] or None,
                )
            except RuntimeError as exc:
                msg = str(exc)
                code = "vb_cable_missing" if ("CABLE Input" in msg or "VB-Cable" in msg) else "audio_error"
                self._last_error = msg
                self._last_error_code = code
                self._append_log("error", "未检测到虚拟声卡 CABLE Input，服务暂未启动，请按引导安装 VB-Cable 或切到无声卡联调。")
                return {"ok": False, "error": msg, "error_code": code}
            output_rate = int(device_info["default_samplerate"])
            output_channels = min(2, int(device_info["max_output_channels"]))
            output_name = f"{device_info['name']} ({device_info['hostapi']})"

        prefill_ms = int(self._config["prefill_ms"])
        max_buffer_ms = int(self._config["max_buffer_ms"])
        trim_target = max(prefill_ms, min(max_buffer_ms, max(80, prefill_ms + 20)))

        pipeline = AudioRingPipeline(
            input_rate=16000,
            output_rate=output_rate,
            output_channels=output_channels,
            prefill_ms=prefill_ms,
            max_buffer_ms=max_buffer_ms,
            trim_target_ms=trim_target,
            gain=float(self._config["gain"]),
        )
        sink = SoundDeviceAudioSink(pipeline, device_info) if device_info is not None else None
        specs = self._active_specs()
        shared_owner: list[Any] = [None]
        from .server import PassportMicBridgeServer

        servers = [
            PassportMicBridgeServer(
                host=self._config["host"],
                port=int(spec["port"]),
                pairing_code=self._config["pairing_code"],
                pipeline=pipeline,
                output_device_name=output_name,
                vad_keepalive=bool(self._config["vad_keepalive"]),
                target_name=spec["name"],
                shared_owner_ref=shared_owner if len(specs) > 1 else None,
                on_connected=self._handle_connected,
                on_disconnected=self._handle_disconnected,
                on_speech_start=self._handle_speech_start,
                on_speech_end=self._handle_speech_end,
                on_speech_cancel=self._handle_speech_cancel,
                log_fn=lambda m: self._append_log("info", m),
            )
            for spec in specs
        ]

        started_servers: list[PassportMicBridgeServer] = []
        try:
            if sink is not None:
                sink.start()
            for srv in servers:
                await srv.start()
                started_servers.append(srv)
        except OSError as exc:
            for srv in started_servers:
                await srv.stop()
            if sink is not None:
                sink.stop()
            if exc.errno == errno.EADDRINUSE or "10048" in str(exc):
                friendly = f"端口被占用（{exc}）：请检查是否同时开了命令行桥接或别的程序占用了同端口。"
            else:
                friendly = f"启动监听失败：{exc}"
            self._last_error = friendly
            self._last_error_code = "port_in_use"
            self._append_log("error", friendly)
            return {"ok": False, "error": friendly, "error_code": "port_in_use"}
        except Exception as exc:
            for srv in started_servers:
                await srv.stop()
            if sink is not None:
                sink.stop()
            friendly = f"打开音频设备失败：{exc}"
            self._last_error = friendly
            self._last_error_code = "audio_error"
            self._append_log("error", friendly)
            return {"ok": False, "error": friendly, "error_code": "audio_error"}

        self._pipeline = pipeline
        self._sink = sink
        self._servers = servers
        self._shared_owner_ref = shared_owner
        self._running = True
        self._output_device_name = output_name

        ports_text = " / ".join(f"{s.target_name}:{s.actual_port}" for s in servers)
        self._append_log("info", f"语音桥接已启动（{ports_text}），输出：{output_name}")
        return {"ok": True}

    async def start_bridge(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            res = await self._start_unlocked()
        await self.check_dsh_port()
        self._emit_event("state")
        return res

    async def stop_bridge(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            was_running = self._running
            await self._stop_unlocked()
            self._last_error = None
            self._last_error_code = None
        if was_running:
            self._append_log("info", "语音桥接服务已停止")
        await self.check_dsh_port()
        self._emit_event("state")
        return {"ok": True}

    async def restart_bridge(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            await self._stop_unlocked()
            res = await self._start_unlocked()
        await self.check_dsh_port()
        self._emit_event("state")
        return res

    async def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("配置更新必须是 JSON 对象")

        async with self._lifecycle_lock:
            old_cfg = self._config
            new_cfg = self._validate_and_merge(old_cfg, patch)

            restart_keys = ("mode", "host", "single_port", "pairing_code", "device_query", "no_audio", "prefill_ms", "max_buffer_ms")
            needs_restart = any(new_cfg[k] != old_cfg[k] for k in restart_keys)
            if not needs_restart and new_cfg["mode"] == "multi":
                old_ports = [(t["name"], bool(t["enabled"]), int(t["port"])) for t in old_cfg["targets"]]
                new_ports = [(t["name"], bool(t["enabled"]), int(t["port"])) for t in new_cfg["targets"]]
                if old_ports != new_ports:
                    needs_restart = True

            self._config = new_cfg
            self._save_config()

            if self._running and not needs_restart:
                if self._pipeline is not None and new_cfg["gain"] != old_cfg["gain"]:
                    self._pipeline.set_gain(float(new_cfg["gain"]))
                if new_cfg["vad_keepalive"] != old_cfg["vad_keepalive"]:
                    for srv in self._servers:
                        srv.set_vad_keepalive(bool(new_cfg["vad_keepalive"]))
                self._append_log("info", "已实时应用新设置（未断开当前小鲸鱼）")
                self._emit_event("state")
                return {"ok": True, "restarted": False}

            if self._running and needs_restart:
                await self._stop_unlocked()
                res = await self._start_unlocked()
                res["restarted"] = True
                self._emit_event("state")
                return res

        self._emit_event("state")
        return {"ok": True, "restarted": False}

    async def regenerate_code(self) -> dict[str, Any]:
        code = generate_pairing_code()
        res = await self.update_config({"pairing_code": code})
        self._append_log("info", "已生成新的 4 位配对码，请同步到小鲸鱼")
        return res

    async def flush_audio(self) -> dict[str, Any]:
        if self._pipeline is None:
            return {"ok": True}
        self._pipeline.flush_to_silence()
        self._append_log("info", "已立即静音并清空音频缓冲")
        return {"ok": True}

    async def disconnect_device(self) -> dict[str, Any]:
        closed_any = False
        for srv in list(self._servers):
            if await srv.disconnect_owner("console-disconnect"):
                closed_any = True
        if closed_any:
            self._append_log("info", "已从电脑端主动断开当前小鲸鱼")
        return {"ok": True, "disconnected": closed_any}

    async def play_test_tone(self, device_query: str | None = None) -> dict[str, Any]:
        if self._test_tone_lock.locked():
            return {"ok": False, "error": "测试音正在播放中，请稍候"}

        async with self._test_tone_lock:
            if self._running and self._sink is not None and self._pipeline is not None and device_query is None:
                if any(srv.mic_active for srv in self._servers):
                    return {"ok": False, "error": "小鲸鱼正在收音中，请说完再播测试音"}
                self._test_tone_active = True
                self._append_log("info", "正在向虚拟麦克风发送 1 秒 440Hz 测试音…")
                try:
                    for chunk in _build_test_tone_chunks():
                        self._pipeline.push_pcm16(chunk)
                        await asyncio.sleep(0.018)
                    self._pipeline.mark_end_of_utterance()
                    await asyncio.sleep(0.15)
                finally:
                    self._test_tone_active = False
                    self._emit_event("state")
                self._append_log("info", "测试音发送完成，请查看 Windows 声音输入条是否跳动")
                return {"ok": True}

            query = self._config["device_query"] if device_query is None else device_query
            try:
                dev = await asyncio.to_thread(resolve_output_device, query or None)
                self._test_tone_active = True
                self._append_log("info", f"正在向 {dev['name']} 发送 1 秒 440Hz 测试音…")
                await asyncio.to_thread(play_self_test_tone, dev)
            except RuntimeError as exc:
                return {"ok": False, "error": str(exc)}
            finally:
                self._test_tone_active = False
                self._emit_event("state")
            self._append_log("info", "测试音发送完成，请查看 Windows 声音输入条是否跳动")
            return {"ok": True}

    async def scan_devices(self) -> dict[str, Any]:
        try:
            devices = await asyncio.to_thread(list_output_devices)
        except RuntimeError as exc:
            self._devices = []
            self._has_virtual_cable = False
            self._emit_event("state")
            return {"ok": False, "error": str(exc), "devices": []}
        self._devices = devices
        self._has_virtual_cable = any(bool(d.get("is_virtual_cable")) for d in devices)
        self._emit_event("state")
        return {"ok": True, "devices": devices, "has_virtual_cable": self._has_virtual_cable}

    async def scan_windows(self) -> dict[str, Any]:
        ignored = default_ignored_pids()
        raw = await asyncio.to_thread(list_visible_windows)
        self._windows = [w for w in raw if int(w.get("pid") or 0) not in ignored]
        self._emit_event("state")
        return {"ok": True, "windows": self._windows}

    async def focus_target(self, target_name: str) -> dict[str, Any]:
        spec = self._target_spec_by_name(target_name)
        if not spec:
            raise ValueError(f"未知的软件通道: {target_name}")
        matched = await asyncio.to_thread(focus_window_by_keywords, spec["window_keywords"])
        await self.scan_windows()
        if matched:
            self._append_log("info", f"[{spec['label']}] 测试切窗成功：{matched}")
            return {"ok": True, "matched": matched}
        self._append_log("warn", f"[{spec['label']}] 没找到匹配窗口，请先打开对应软件或调整关键词")
        return {"ok": False, "error": f"没找到 {spec['label']} 窗口，请确认它已经打开且未关闭窗口关键词"}

    async def check_dsh_port(self, port: int = 3101) -> str:
        if any(srv.actual_port == port for srv in self._servers):
            self._dsh_status = "occupied_by_self"
            return self._dsh_status
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=0.25)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            self._dsh_status = "running"
        except OSError:
            self._dsh_status = "stopped"
        return self._dsh_status

    def _compute_live_status(self) -> tuple[str, str, dict[str, Any] | None]:
        active_srv = next((s for s in self._servers if s.connected), None)
        if not self._running:
            if self._last_error_code == "vb_cable_missing":
                return "error", "未检测到 VB-Cable 虚拟声卡", None
            if self._last_error:
                return "error", "启动遇到问题，请看上方提示", None
            return "stopped", "服务未启动", None

        if active_srv is None:
            return "waiting", "等待小鲸鱼连上来…", None

        spec = self._target_spec_by_name(active_srv.target_name)
        label = spec["label"] if spec else active_srv.target_name
        device = {
            "instance_id": active_srv.instance_id or "未知设备",
            "peer": active_srv.peer_address or "局域网",
            "target": active_srv.target_name,
            "label": label,
            "mic_active": active_srv.mic_active,
            "ptt_active": active_srv.ptt_active,
        }
        if active_srv.ptt_active:
            return "ptt", f"正在给 {label} 按键对讲收音", device
        if active_srv.mic_active:
            return "speaking", f"正在给 {label} 持续开麦收音", device
        return "standby", f"已连上 {label}（待机中，等小鲸鱼开麦）", device

    def _targets_view(self) -> list[dict[str, Any]]:
        srv_by_name = {srv.target_name: srv for srv in self._servers}
        if self._config["mode"] == "multi":
            specs = self._config["targets"]
        else:
            specs = [
                {
                    "name": "antigravity",
                    "label": "Antigravity（单软件模式）",
                    "enabled": True,
                    "port": int(self._config["single_port"]),
                    "window_keywords": ["antigravity"],
                    "hotkey": None,
                }
            ]

        rows: list[dict[str, Any]] = []
        for spec in specs:
            srv = srv_by_name.get(spec["name"])
            matched = select_best_window(self._windows, spec["window_keywords"])
            rows.append(
                {
                    "name": spec["name"],
                    "label": spec["label"],
                    "enabled": bool(spec.get("enabled", True)),
                    "port": int(spec["port"]),
                    "actual_port": srv.actual_port if srv else int(spec["port"]),
                    "listening": srv is not None,
                    "connected": bool(srv and srv.connected),
                    "mic_active": bool(srv and srv.mic_active),
                    "ptt_active": bool(srv and srv.ptt_active),
                    "window_keywords": list(spec["window_keywords"]),
                    "hotkey": spec.get("hotkey"),
                    "matched_window": matched["title"] if matched else None,
                    "matched_process": matched["process_name"] if matched else None,
                }
            )
        return rows

    def telemetry(self) -> dict[str, Any]:
        """返回轻量高频遥测数据（音量条、当前通道和设备收音状态）。"""
        status, status_text, connected_device = self._compute_live_status()
        audio_stats = (
            self._pipeline.stats()
            if self._pipeline is not None
            else {"buffered_ms": 0.0, "underruns": 0, "trims": 0, "playing": False, "last_rms": 0.0}
        )
        return {
            "running": self._running,
            "test_tone_active": self._test_tone_active,
            "status": status,
            "status_text": status_text,
            "active_target": connected_device["target"] if connected_device else None,
            "connected_device": connected_device,
            "audio_stats": audio_stats,
            "targets_live": [
                {
                    "name": srv.target_name,
                    "connected": srv.connected,
                    "mic_active": srv.mic_active,
                    "ptt_active": srv.ptt_active,
                    "actual_port": srv.actual_port,
                }
                for srv in self._servers
            ],
        }

    def snapshot(self) -> dict[str, Any]:
        """返回给本地网页控制台渲染的完整实时快照。"""
        base = self.telemetry()
        base.update(
            {
                "error": self._last_error,
                "error_code": self._last_error_code,
                "mode": self._config["mode"],
                "output_device": self._output_device_name,
                "lan_ips": list_lan_ipv4_addresses() or ["127.0.0.1"],
                "dsh_status": self._dsh_status,
                "config": copy.deepcopy(self._config),
                "devices": copy.deepcopy(self._devices),
                "has_virtual_cable": self._has_virtual_cable,
                "windows": copy.deepcopy(self._windows),
                "targets": self._targets_view(),
                "logs": list(self._logs),
            }
        )
        return base
