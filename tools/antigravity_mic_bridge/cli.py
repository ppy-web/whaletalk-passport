"""命令行入口：设备枚举、测试音自检、窗口枚举、单/多软件虚拟麦桥接与状态面板。"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import signal
import sys
import time
from typing import Any, Sequence
import webbrowser

from .audio_pipeline import AudioRingPipeline
from .audio_sink import SoundDeviceAudioSink, list_output_devices, play_self_test_tone, resolve_output_device
from .auth import generate_pairing_code, list_lan_ipv4_addresses, validate_pairing_code
from .window_router import (
    focus_window_by_keywords,
    list_visible_windows,
    load_multi_targets_config,
    send_hotkey,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="antigravity_mic_bridge",
        description="把 WhaleTalk Passport（小鲸鱼）变成 Antigravity / Claude / Codex 通用的无线虚拟麦克风。",
    )
    parser.add_argument("--ui", action="store_true", help="启动本机浏览器操作界面（推荐小白使用，实时查看状态并一键设置）")
    parser.add_argument("--ui-port", type=int, default=3100, help="网页控制台本机端口（默认 3100，仅监听 127.0.0.1）")
    parser.add_argument("--no-browser", action="store_true", help="启动 --ui 时不自动弹出浏览器")
    parser.add_argument("--list-devices", action="store_true", help="列出本机可用音频输出设备并退出")
    parser.add_argument("--list-windows", action="store_true", help="列出当前可见桌面窗口及进程名并退出")
    parser.add_argument("--self-test-tone", action="store_true", help="向目标虚拟声卡发送 1 秒 440Hz 测试音后退出")
    parser.add_argument("--multi", action="store_true", help="同时监听 Antigravity(3102)、Claude(3103)、Codex(3104) 并自动切换桌面窗口")
    parser.add_argument("--config", default=None, help="可选多软件 JSON 配置文件（覆盖端口、窗口关键词、快捷键）")
    parser.add_argument("--no-focus-window", action="store_true", help="--multi 模式下不自动切到对应软件窗口")
    parser.add_argument("--trigger-win-h", action="store_true", help="开麦/闭麦时自动模拟 Win+H 唤醒/停止 Windows 语音输入")
    parser.add_argument("--host", default="0.0.0.0", help="监听网卡地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="单软件模式监听端口（默认 3101）")
    parser.add_argument("--code", default=None, help="指定 4 位数字配对码（或 >=24 位令牌）")
    parser.add_argument("--prompt-code", action="store_true", help="以隐藏输入方式手动输入 4 位配对码")
    parser.add_argument("--device", default=None, help="指定输出设备编号或名称关键词（默认自动匹配 CABLE Input）")
    parser.add_argument("--gain", type=float, default=None, help="麦克风增益倍数（默认 1.0）")
    parser.add_argument("--prefill-ms", type=int, default=60, help="开麦首帧预缓冲毫秒数（默认 60）")
    parser.add_argument("--max-buffer-ms", type=int, default=160, help="最大抖动缓冲上限毫秒数（默认 160）")
    parser.add_argument("--no-vad-keepalive", action="store_true", help="关闭息屏保活反馈（默认开启）")
    parser.add_argument("--no-audio", action="store_true", help="仅启动信令与诊断接口，不打开声卡（用于无虚拟声卡时的联调）")
    return parser


def _resolve_pairing_code(args: argparse.Namespace) -> tuple[str, str]:
    """按参数 > 交互输入 > 环境变量 > 自动生成 的顺序获取配对码，返回 (code, source)。"""
    if args.code is not None:
        code = args.code.strip()
        source = "cli"
    elif args.prompt_code:
        code = getpass.getpass("请输入 4 位配对码（输入时隐藏）: ").strip()
        source = "prompt"
    elif os.environ.get("PASSPORT_PAIRING_CODE"):
        code = os.environ["PASSPORT_PAIRING_CODE"].strip()
        source = "env"
    else:
        code = generate_pairing_code()
        source = "generated"

    if not validate_pairing_code(code):
        raise ValueError("配对码必须为 4 位纯数字（如 1234），或长度至少 24 位的非空白令牌。")
    return code, source


def _print_devices() -> int:
    try:
        devices = list_output_devices()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not devices:
        print("未发现可用的音频输出设备。")
        return 1

    print("可用音频输出设备（带 [虚拟麦推荐] 的设备会优先自动选中）：")
    for dev in devices:
        tag = " [虚拟麦推荐]" if dev["is_virtual_cable"] else ""
        print(
            f"  [{dev['index']:>2}] {dev['name']} "
            f"({dev['hostapi']}, {dev['default_samplerate']} Hz, {dev['max_output_channels']} ch){tag}"
        )
    if not any(d["is_virtual_cable"] for d in devices):
        print("\n提示：尚未检测到 VB-Cable（CABLE Input）。安装完成后再运行此命令确认。")
    return 0


def _print_windows() -> int:
    windows = list_visible_windows()
    if not windows:
        print("未检测到可见的桌面窗口（或当前不是 Windows 桌面环境）。")
        return 0
    print("当前可见桌面窗口（可用于核对 window_keywords）：")
    for w in windows:
        proc = w.get("process_name") or "unknown"
        print(f"  [{proc:<22}] {w['title']}")
    return 0


def _level_bar(rms: float) -> str:
    filled = min(10, int(round(rms * 25.0)))
    return "#" * filled + "-" * (10 - filled)


async def _serve_forever(args: argparse.Namespace, pairing_code: str, code_source: str) -> int:
    try:
        from .server import PassportMicBridgeServer
    except ImportError as exc:
        raise RuntimeError(
            "缺少依赖（websockets）。请先通过 start-console.bat 或 start.ps1 启动，或安装 requirements.txt。"
        ) from exc

    device_info = None
    output_rate = 48000
    output_channels = 2
    output_name = "disabled (--no-audio)"

    if not args.no_audio:
        device_info = resolve_output_device(args.device)
        output_rate = int(device_info["default_samplerate"])
        output_channels = min(2, int(device_info["max_output_channels"]))
        output_name = f"{device_info['name']} ({device_info['hostapi']})"

    gain = 1.0 if args.gain is None else float(args.gain)
    single_port = 3101 if args.port is None else int(args.port)

    trim_target = max(args.prefill_ms, min(args.max_buffer_ms, max(80, args.prefill_ms + 20)))
    pipeline = AudioRingPipeline(
        input_rate=16000,
        output_rate=output_rate,
        output_channels=output_channels,
        prefill_ms=args.prefill_ms,
        max_buffer_ms=args.max_buffer_ms,
        trim_target_ms=trim_target,
        gain=gain,
    )

    def on_log(msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        print(f"\r{' ' * 96}\r[{stamp}] {msg}")

    if args.multi:
        target_specs = load_multi_targets_config(args.config)
    else:
        target_specs = [
            {
                "name": "antigravity",
                "label": "Antigravity",
                "port": single_port,
                "window_keywords": ["antigravity"],
                "hotkey": None,
            }
        ]

    specs_by_name = {spec["name"]: spec for spec in target_specs}
    shared_owner_ref: list[Any] = [None]

    def handle_connected(name: str) -> None:
        if not args.multi or args.no_focus_window:
            return
        spec = specs_by_name.get(name)
        if not spec:
            return
        matched = focus_window_by_keywords(spec["window_keywords"])
        if matched:
            on_log(f"[{name}] 已切至桌面窗口: {matched}")
        else:
            on_log(f"[{name}] 未找到匹配桌面窗口（保持当前窗口）")

    def handle_speech_start(name: str) -> None:
        spec = specs_by_name.get(name)
        if not spec:
            return
        if args.multi and not args.no_focus_window:
            focus_window_by_keywords(spec["window_keywords"])
        hotkey = spec.get("hotkey") or ("win+h" if args.trigger_win_h else None)
        if hotkey:
            send_hotkey(hotkey)

    def handle_speech_end(name: str) -> None:
        spec = specs_by_name.get(name)
        if not spec:
            return
        hotkey = spec.get("hotkey") or ("win+h" if args.trigger_win_h else None)
        if hotkey:
            send_hotkey(hotkey)

    servers = [
        PassportMicBridgeServer(
            host=args.host,
            port=int(spec["port"]),
            pairing_code=pairing_code,
            pipeline=pipeline,
            output_device_name=output_name,
            vad_keepalive=not args.no_vad_keepalive,
            target_name=spec["name"],
            shared_owner_ref=shared_owner_ref if len(target_specs) > 1 else None,
            on_connected=handle_connected,
            on_speech_start=handle_speech_start,
            on_speech_end=handle_speech_end,
            log_fn=on_log,
        )
        for spec in target_specs
    ]

    sink = SoundDeviceAudioSink(pipeline, device_info) if device_info is not None else None
    if sink is not None:
        sink.start()

    try:
        for srv in servers:
            await srv.start()
        ips = list_lan_ipv4_addresses() or ["127.0.0.1"]
        print("=" * 72)
        if args.multi:
            ports_summary = " | ".join(
                f"{specs_by_name[s.target_name]['label']}:{s.actual_port}" for s in servers
            )
            print("WhaleTalk Passport 多软件无线虚拟麦克风桥接已就绪（与 DSH:3101 并存）")
            print(f"  监听通道  : {ports_summary}")
            print(f"  窗口自动切: {'关闭' if args.no_focus_window else '开启（连上或说话时自动切到对应桌面端）'}")
        else:
            print("WhaleTalk Passport → Antigravity 无线虚拟麦克风桥接已就绪")
            print(f"  监听地址  : {args.host}:{servers[0].actual_port}")
        print(f"  本机 IP   : {', '.join(ips)}")
        if code_source == "generated":
            print(f"  配对码    : {pairing_code}  （本次随机生成，请填入小鲸鱼）")
        else:
            print("  配对码    : ****  （已按传入凭据加载）")
        print(f"  虚拟输出  : {output_name} ({output_rate} Hz, {output_channels} ch)")
        print("  输入麦提示：请在电脑/各桌面软件中选择 CABLE Output 作为麦克风")
        print("  按 Ctrl+C 停止服务")
        print("=" * 72)

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, ValueError):
                pass

        interactive_tty = sys.stdout.isatty()
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=0.5)
                break
            except TimeoutError:
                pass
            if interactive_tty:
                st = pipeline.stats()
                active_srv = next((s for s in servers if s.connected), None)
                if active_srv is None:
                    state_label = "等待小鲸鱼连接"
                else:
                    label = specs_by_name[active_srv.target_name]["label"]
                    if active_srv.ptt_active:
                        state_label = f"[{label}] 对讲收音中"
                    elif active_srv.mic_active:
                        state_label = f"[{label}] 开麦收音中"
                    else:
                        state_label = f"[{label}] 已连待机"
                bar = _level_bar(float(st["last_rms"]))
                sys.stdout.write(
                    f"\r状态: {state_label:<22} | 音量 [{bar}] | 缓冲 {st['buffered_ms']:>5.1f}ms | 丢包/裁切 {st['underruns']}/{st['trims']}   "
                )
                sys.stdout.flush()
    except asyncio.CancelledError:
        pass
    finally:
        if sys.stdout.isatty():
            print()
        for srv in servers:
            await srv.stop()
        if sink is not None:
            sink.stop()
    return 0


async def _serve_ui(args: argparse.Namespace) -> int:
    try:
        from .controller import BridgeController
        from .ui_server import BridgeConsoleServer
    except ImportError as exc:
        raise RuntimeError(
            "缺少依赖（websockets）。请先通过 start-console.bat 或 start.ps1 启动，或安装 requirements.txt。"
        ) from exc

    controller = BridgeController()

    patch: dict[str, Any] = {}
    if args.prompt_code or args.code is not None:
        code, _ = _resolve_pairing_code(args)
        patch["pairing_code"] = code
    if args.multi:
        patch["mode"] = "multi"
    elif args.port is not None:
        patch["mode"] = "single"
        patch["single_port"] = args.port
    if args.device is not None:
        patch["device_query"] = args.device
        patch["no_audio"] = False
    if args.no_audio:
        patch["no_audio"] = True
    if args.gain is not None:
        patch["gain"] = args.gain
    if args.no_focus_window:
        patch["auto_focus"] = False
    if args.trigger_win_h:
        patch["trigger_win_h"] = True
    if args.no_vad_keepalive:
        patch["vad_keepalive"] = False

    if patch:
        await controller.update_config(patch)

    await controller.scan_devices()
    await controller.scan_windows()
    start_res = await controller.start_bridge()

    console = BridgeConsoleServer(controller, port=args.ui_port)
    await console.start()

    print("=" * 72)
    print("WhaleTalk Passport 小鲸鱼语音控制台已打开")
    print(f"  浏览器界面: {console.url}")
    if not start_res.get("ok"):
        print("  提示      : 语音服务暂未自动启动，请在网页中查看引导一键处理")
    print("  保持此窗口运行，关闭或按 Ctrl+C 停止服务")
    print("=" * 72)

    if not args.no_browser:
        try:
            webbrowser.open(console.url)
        except Exception:
            pass

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, ValueError):
            pass

    try:
        while not stop_event.is_set():
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        pass
    finally:
        await console.stop()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_devices:
        return _print_devices()

    if args.list_windows:
        return _print_windows()

    if args.self_test_tone:
        try:
            dev = resolve_output_device(args.device)
            print(f"正在向 {dev['name']} ({dev['hostapi']}) 发送 1 秒 440Hz 测试音…")
            play_self_test_tone(dev)
            print("测试音发送完成！请确认 Windows「声音设置 → 输入 → CABLE Output」音量条有跳动。")
            return 0
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.ui:
        try:
            return asyncio.run(_serve_ui(args))
        except KeyboardInterrupt:
            return 0
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"启动控制台失败: {exc}", file=sys.stderr)
            return 1

    try:
        code, source = _resolve_pairing_code(args)
        return asyncio.run(_serve_forever(args, code, source))
    except KeyboardInterrupt:
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"启动失败: {exc}", file=sys.stderr)
        return 1
