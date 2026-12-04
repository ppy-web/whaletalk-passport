#!/usr/bin/env python3
"""将无线麦中文网页控制台及桥接服务打包为可独立下载、解压即用的 Release 压缩包并执行自检。"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_DIR = ROOT / "tools" / "antigravity_mic_bridge"
CMAKE_LISTS = ROOT / "CMakeLists.txt"

BUNDLE_PREFIX = "whaletalk-mic-console"
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

RUNTIME_PACKAGE_FILES: tuple[str, ...] = (
    "__init__.py",
    "__main__.py",
    "audio_pipeline.py",
    "audio_sink.py",
    "auth.py",
    "cli.py",
    "console.html",
    "controller.py",
    "protocol.py",
    "requirements.txt",
    "server.py",
    "ui_server.py",
    "window_router.py",
)

ROOT_ASSETS: tuple[tuple[str, str], ...] = (
    ("start-console.bat", "tools/antigravity_mic_bridge/start-console.bat"),
    ("start.ps1", "tools/antigravity_mic_bridge/start.ps1"),
    ("README.zh_CN.md", "tools/antigravity_mic_bridge/RELEASE_README.zh_CN.md"),
    ("LICENSE", "LICENSE"),
    ("NOTICE", "NOTICE"),
)

_FORBIDDEN_COMPONENTS = {"__pycache__", "tests", ".tools", ".venv", "config", "build"}
_VERSION_RE = re.compile(r"^v?[0-9]+\.[0-9]+\.[0-9]+(?:[-+.][0-9A-Za-z-]+)*$")


def normalize_version(version: str) -> str:
    """将版本号规范为 vX.Y.Z 形式，并校验其仅包含安全的 ASCII 字符。"""
    raw = version.strip()
    if not _VERSION_RE.fullmatch(raw):
        raise ValueError(f"非法版本号格式: {version!r}")
    return raw if raw.startswith("v") else f"v{raw}"


def detect_project_version(cmake_path: Path = CMAKE_LISTS) -> str:
    """从 CMakeLists.txt 解析项目版本号并规范为 vX.Y.Z。"""
    text = cmake_path.read_text(encoding="utf-8")
    match = re.search(r"project\s*\(\s*WhaleTalk-Passport\s+VERSION\s+([0-9]+\.[0-9]+\.[0-9]+)\s*\)", text)
    if not match:
        raise RuntimeError(f"无法从 {cmake_path} 解析 WhaleTalk-Passport VERSION")
    return normalize_version(match.group(1))


def detect_git_commit(repo_root: Path = ROOT) -> str:
    """获取当前 Git HEAD 提交哈希，不可用时返回 unknown。"""
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def check_unlisted_runtime_files(bridge_dir: Path = BRIDGE_DIR) -> None:
    """防漏包检查：若桥接目录新增了顶层 .py / .html 运行文件但未写入白名单，立即报错。"""
    allowed = set(RUNTIME_PACKAGE_FILES)
    unexpected = sorted(
        p.name
        for p in bridge_dir.iterdir()
        if p.is_file() and p.suffix in {".py", ".html"} and p.name not in allowed
    )
    if unexpected:
        raise RuntimeError(
            "发现未登记到打包白名单的运行时文件: "
            + ", ".join(unexpected)
            + "。请先核对并更新 tools/package_mic_console.py 中的 RUNTIME_PACKAGE_FILES。"
        )


def _add_zip_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes, *, is_executable: bool = False) -> None:
    info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    mode = 0o755 if is_executable else 0o644
    info.external_attr = (0o100000 | mode) << 16
    zf.writestr(info, data)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_package(
    *,
    version: str | None = None,
    output_dir: Path | None = None,
    repo_root: Path = ROOT,
    bridge_dir: Path = BRIDGE_DIR,
) -> tuple[Path, Path]:
    """生成可复现的 Release 压缩包及 .sha256 文件，返回 (zip_path, sha256_path)。"""
    norm_version = normalize_version(version) if version is not None else detect_project_version(repo_root / "CMakeLists.txt")
    check_unlisted_runtime_files(bridge_dir)

    out_dir = Path(output_dir) if output_dir is not None else (repo_root / "build" / "release")
    out_dir.mkdir(parents=True, exist_ok=True)

    bundle_name = f"{BUNDLE_PREFIX}-{norm_version}"
    zip_path = out_dir / f"{bundle_name}.zip"
    sha_path = out_dir / f"{bundle_name}.zip.sha256"

    entries: list[tuple[str, bytes, bool]] = []
    for dst_name, rel_src in ROOT_ASSETS:
        src = repo_root / rel_src
        if dst_name in {"start-console.bat", "start.ps1", "README.zh_CN.md"}:
            # 允许在测试中传入自定义 bridge_dir 时优先从 bridge_dir 读取核心文件
            candidate = bridge_dir / ("RELEASE_README.zh_CN.md" if dst_name == "README.zh_CN.md" else dst_name)
            if candidate.exists():
                src = candidate
        if not src.is_file():
            raise FileNotFoundError(f"缺少打包源文件: {src}")
        data = src.read_bytes()
        if dst_name == "start.ps1" and not data.startswith(b"\xef\xbb\xbf"):
            raise ValueError("tools/antigravity_mic_bridge/start.ps1 必须保留 UTF-8 BOM，以免 Windows PowerShell 5.1 中文乱码")
        entries.append((f"{bundle_name}/{dst_name}", data, dst_name.endswith((".bat", ".ps1"))))

    commit_sha = detect_git_commit(repo_root)
    version_text = (
        f"WhaleTalk Passport Mic Bridge Console\n"
        f"Version: {norm_version}\n"
        f"Commit: {commit_sha}\n"
        f"Entrypoint: start-console.bat (or ./start.ps1 --ui)\n"
    ).encode("utf-8")
    entries.append((f"{bundle_name}/VERSION.txt", version_text, False))

    for filename in RUNTIME_PACKAGE_FILES:
        src = bridge_dir / filename
        if not src.is_file():
            raise FileNotFoundError(f"缺少运行时模块文件: {src}")
        entries.append((f"{bundle_name}/antigravity_mic_bridge/{filename}", src.read_bytes(), False))

    entries.sort(key=lambda item: item[0])

    tmp_zip = out_dir / f".{bundle_name}.zip.tmp"
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for arcname, data, is_exec in entries:
            _add_zip_bytes(zf, arcname, data, is_executable=is_exec)
    tmp_zip.replace(zip_path)

    digest = sha256_file(zip_path)
    sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    return zip_path, sha_path


def verify_package(zip_path: Path, sha_path: Path, *, python_exe: str | None = None) -> dict[str, str]:
    """对打包产物执行哈希校验、结构/白名单检查，并在隔离临时目录中做真实解压导入冒烟测试。"""
    if not zip_path.is_file():
        raise FileNotFoundError(f"未找到压缩包: {zip_path}")
    if not sha_path.is_file():
        raise FileNotFoundError(f"未找到校验文件: {sha_path}")

    sha_line = sha_path.read_text(encoding="utf-8").strip()
    parts = sha_line.split()
    if len(parts) != 2 or parts[1] != zip_path.name:
        raise ValueError(f".sha256 文件格式异常: {sha_line!r}")
    actual_sha = sha256_file(zip_path)
    if parts[0].lower() != actual_sha.lower():
        raise ValueError(f"SHA-256 不匹配: 记录为 {parts[0]}，实际为 {actual_sha}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"压缩包 CRC 损坏: {bad}")

        names = zf.namelist()
        if not names:
            raise ValueError("压缩包为空")

        top_dirs: set[str] = set()
        for name in names:
            try:
                name.encode("ascii")
            except UnicodeEncodeError as exc:
                raise ValueError(f"压缩包内禁止非 ASCII 路径: {name!r}") from exc
            if "\\" in name or name.startswith("/"):
                raise ValueError(f"压缩包内存在非法路径分隔符: {name!r}")
            segments = [seg for seg in name.split("/") if seg]
            if not segments or ".." in segments or "." in segments:
                raise ValueError(f"压缩包内存在路径穿越片段: {name!r}")
            top_dirs.add(segments[0])
            if any(seg in _FORBIDDEN_COMPONENTS for seg in segments[1:]):
                raise ValueError(f"压缩包内不应包含缓存或开发目录: {name!r}")
            if name.endswith(".pyc"):
                raise ValueError(f"压缩包内不应包含 .pyc 文件: {name!r}")

        if len(top_dirs) != 1:
            raise ValueError(f"压缩包必须只有单一顶层目录，实际为: {sorted(top_dirs)}")
        bundle_name = next(iter(top_dirs))

        required = {
            f"{bundle_name}/start-console.bat",
            f"{bundle_name}/start.ps1",
            f"{bundle_name}/README.zh_CN.md",
            f"{bundle_name}/LICENSE",
            f"{bundle_name}/NOTICE",
            f"{bundle_name}/VERSION.txt",
        } | {f"{bundle_name}/antigravity_mic_bridge/{fname}" for fname in RUNTIME_PACKAGE_FILES}
        missing = sorted(required - set(names))
        if missing:
            raise ValueError("压缩包缺少必要文件: " + ", ".join(missing))

        ps1_bytes = zf.read(f"{bundle_name}/start.ps1")
        if not ps1_bytes.startswith(b"\xef\xbb\xbf"):
            raise ValueError("压缩包内的 start.ps1 缺少 UTF-8 BOM")

        with tempfile.TemporaryDirectory(prefix="wt-mic-verify-") as tmp:
            zf.extractall(tmp)
            extracted_root = Path(tmp) / bundle_name
            env = {k: v for k, v in os.environ.items() if k != "WHALETALK_MIC_BRIDGE_CONFIG"}
            env["PYTHONPATH"] = str(extracted_root)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            exe = python_exe or sys.executable

            subprocess.run(
                [exe, "-m", "antigravity_mic_bridge", "--help"],
                cwd=extracted_root,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            probe = (
                "from pathlib import Path; "
                "import antigravity_mic_bridge.controller as c; "
                "print(c.default_ui_config_path().resolve()); "
                "assert Path(c.__file__).with_name('console.html').is_file(), 'missing console.html'"
            )
            res = subprocess.run(
                [exe, "-c", probe],
                cwd=extracted_root,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            expected_cfg = (extracted_root / "config" / "mic-bridge-ui-config.json").resolve()
            actual_cfg = Path(res.stdout.strip().splitlines()[-1]).resolve()
            if actual_cfg != expected_cfg:
                raise AssertionError(f"独立包默认配置路径错误: 期望 {expected_cfg}，实际 {actual_cfg}")

    return {"bundle": bundle_name, "sha256": actual_sha, "zip": str(zip_path), "sha_file": str(sha_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建并校验无线麦中文网页控制台独立压缩包")
    parser.add_argument("--version", default=None, help="指定版本号（如 v0.3.0，默认从 CMakeLists.txt 读取）")
    parser.add_argument("--output-dir", default=None, help="输出目录（默认 build/release）")
    parser.add_argument("--verify-only", action="store_true", help="仅在临时目录生成并完成自检，不保留产物（适合 CI）")
    parser.add_argument("--no-verify", action="store_true", help="跳过打包后的解压与导入自检")
    args = parser.parse_args(argv)

    if args.verify_only:
        with tempfile.TemporaryDirectory(prefix="wt-mic-ci-") as tmp:
            zip_path, sha_path = build_package(version=args.version, output_dir=Path(tmp))
            info = verify_package(zip_path, sha_path)
            print(f"[package] verify-only PASS: {info['bundle']} ({info['sha256']})")
        return 0

    out_dir = Path(args.output_dir) if args.output_dir else None
    zip_path, sha_path = build_package(version=args.version, output_dir=out_dir)
    if args.no_verify:
        print(f"[package] built: {zip_path}")
        return 0

    info = verify_package(zip_path, sha_path)
    print(f"[package] PASS: {info['zip']}")
    print(f"[package] SHA256: {info['sha256']} -> {info['sha_file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
