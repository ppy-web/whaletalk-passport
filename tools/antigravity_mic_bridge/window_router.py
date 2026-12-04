"""Windows 桌面窗口聚焦与可选听写快捷键触发工具。"""

from __future__ import annotations

import copy
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

DEFAULT_MULTI_TARGETS: list[dict[str, Any]] = [
    {
        "name": "antigravity",
        "label": "Antigravity",
        "port": 3102,
        "window_keywords": ["antigravity"],
        "hotkey": "ctrl+m",
    },
    {
        "name": "claude",
        "label": "Claude",
        "port": 3103,
        "window_keywords": ["claude"],
        "hotkey": None,
    },
    {
        "name": "codex",
        "label": "Codex",
        "port": 3104,
        "window_keywords": ["codex", "chatgpt"],
        "hotkey": "ctrl+shift+d",
    },
]

_VK_MAP: dict[str, int] = {
    "win": 0x5B,
    "lwin": 0x5B,
    "super": 0x5B,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
}
for _c in range(ord("a"), ord("z") + 1):
    _VK_MAP[chr(_c)] = ord(chr(_c).upper())
for _d in range(ord("0"), ord("9") + 1):
    _VK_MAP[chr(_d)] = _d
for _fn in range(1, 13):
    _VK_MAP[f"f{_fn}"] = 0x6F + _fn


def default_multi_targets() -> list[dict[str, Any]]:
    """返回默认多软件目标配置的深拷贝。"""
    return copy.deepcopy(DEFAULT_MULTI_TARGETS)


def load_multi_targets_config(config_path: str | Path | None) -> list[dict[str, Any]]:
    """从可选 JSON 文件合并多目标端口、窗口关键词和快捷键配置。"""
    targets = default_multi_targets()
    if not config_path:
        return targets

    raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("多软件配置文件根节点必须是 JSON 对象")

    by_name = {item["name"]: item for item in targets}
    for name, override in raw.items():
        key = str(name).strip().lower()
        if key not in by_name or not isinstance(override, dict):
            continue
        item = by_name[key]
        if "port" in override:
            port = int(override["port"])
            if not (1 <= port <= 65535):
                raise ValueError(f"{key} 端口超出范围: {port}")
            item["port"] = port
        if "window_keywords" in override:
            kws = override["window_keywords"]
            if not isinstance(kws, list) or not all(isinstance(k, str) and k.strip() for k in kws):
                raise ValueError(f"{key} 的 window_keywords 必须是非空字符串数组")
            item["window_keywords"] = [k.strip() for k in kws]
        if "hotkey" in override:
            hk = override["hotkey"]
            if hk is not None and (not isinstance(hk, str) or not hk.strip()):
                raise ValueError(f"{key} 的 hotkey 必须是非空字符串或 null")
            if hk:
                parse_hotkey(hk)
            item["hotkey"] = hk.strip() if hk else None
    return targets


def parse_hotkey(spec: str) -> list[int]:
    """将类似 'win+h' 或 'ctrl+shift+m' 的快捷键字符串解析为 Win32 VK 码列表。"""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("快捷键不能为空")
    parts = [part.strip().lower() for part in spec.split("+") if part.strip()]
    if not parts:
        raise ValueError("快捷键不能为空")
    codes: list[int] = []
    for part in parts:
        if part not in _VK_MAP:
            raise ValueError(f"不支持的按键名: {part}")
        codes.append(_VK_MAP[part])
    return codes


def select_best_window(
    windows: list[dict[str, Any]],
    keywords: list[str],
    *,
    ignore_pids: set[int] | None = None,
) -> dict[str, Any] | None:
    """根据进程名与标题关键词挑选最匹配的可见桌面窗口。"""
    norm_kws = [kw.strip().lower() for kw in keywords if kw and kw.strip()]
    if not norm_kws:
        return None
    ignored = ignore_pids or set()

    best_score = 0
    best_win: dict[str, Any] | None = None
    for win in windows:
        pid = int(win.get("pid") or 0)
        if pid in ignored:
            continue
        title = str(win.get("title") or "").strip()
        proc = str(win.get("process_name") or "").strip()
        if not title:
            continue
        proc_stem = proc.lower()
        if proc_stem.endswith(".exe"):
            proc_stem = proc_stem[:-4]
        title_lower = title.lower()

        score = 0
        for idx, kw in enumerate(norm_kws):
            weight_bonus = max(0, len(norm_kws) - idx)
            if proc_stem == kw:
                score = max(score, 200 + weight_bonus)
            elif kw in proc_stem:
                score = max(score, 120 + weight_bonus)
            elif kw in title_lower:
                score = max(score, 40 + weight_bonus)
        if score > best_score:
            best_score = score
            best_win = win
    return best_win


def list_visible_windows() -> list[dict[str, Any]]:
    """枚举 Windows 桌面上可见且带标题的窗口列表（非 Windows 返回空列表）。"""
    if sys.platform != "win32":
        return []

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    results: list[dict[str, Any]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, lparam: int) -> bool:
        del lparam
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if handle:
            try:
                exe_buf = ctypes.create_unicode_buffer(512)
                exe_len = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, exe_buf, ctypes.byref(exe_len)):
                    proc_name = Path(exe_buf.value).name
            finally:
                kernel32.CloseHandle(handle)

        results.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "process_name": proc_name,
                "title": title,
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return results


def default_ignored_pids() -> set[int]:
    """返回需要跳过窗口匹配的进程 PID 集合（自身及父进程终端）。"""
    ignored = {os.getpid()}
    try:
        ignored.add(os.getppid())
    except OSError:
        pass
    return ignored


def focus_window_by_keywords(keywords: list[str]) -> str | None:
    """尝试把匹配关键词的桌面应用切到前台，返回命中的窗口标题；失败或未找到返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        windows = list_visible_windows()
        target = select_best_window(windows, keywords, ignore_pids=default_ignored_pids())
        if not target:
            return None

        hwnd = int(target["hwnd"])
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SW_RESTORE = 9
        SW_SHOW = 5
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)

        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return str(target["title"])
    except Exception:
        return None


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_ubyte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def send_hotkey(spec: str) -> bool:
    """在 Windows 下模拟发送一次组合按键（如 'win+h'）。"""
    if sys.platform != "win32":
        return False
    codes = parse_hotkey(spec)
    try:
        INPUT_KEYBOARD = 1
        KEYEVENTF_KEYUP = 0x0002
        events: list[_INPUT] = []
        for vk in codes:
            events.append(_INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk))))
        for vk in reversed(codes):
            events.append(
                _INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP)))
            )
        arr = (_INPUT * len(events))(*events)
        sent = ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))
        time.sleep(0.03)
        return sent == len(events)
    except Exception:
        return False
