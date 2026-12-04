"""无线麦中文网页控制台独立发布包构建与解压行为测试。"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.antigravity_mic_bridge import controller
from tools.package_mic_console import (
    BUNDLE_PREFIX,
    build_package,
    check_unlisted_runtime_files,
    verify_package,
)


class MicConsolePackageTests(unittest.TestCase):
    def test_build_and_verify_release_bundle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wt-pkg-out-") as out_tmp:
            out_dir = Path(out_tmp)
            zip_path, sha_path = build_package(version="0.3.0-test", output_dir=out_dir)
            self.assertEqual(zip_path.name, f"{BUNDLE_PREFIX}-v0.3.0-test.zip")
            self.assertEqual(sha_path.name, f"{BUNDLE_PREFIX}-v0.3.0-test.zip.sha256")

            info = verify_package(zip_path, sha_path)
            self.assertEqual(info["bundle"], f"{BUNDLE_PREFIX}-v0.3.0-test")
            self.assertEqual(len(info["sha256"]), 64)

            with tempfile.TemporaryDirectory(prefix="wt-pkg-extract-") as extract_tmp:
                with zipfile.ZipFile(zip_path, "r") as zf:
                    zf.extractall(extract_tmp)
                extracted_root = Path(extract_tmp) / f"{BUNDLE_PREFIX}-v0.3.0-test"

                custom_cfg = Path(extract_tmp) / "custom-ui.json"
                env = dict(os.environ)
                env["PYTHONPATH"] = str(extracted_root)
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                env["WHALETALK_MIC_BRIDGE_CONFIG"] = str(custom_cfg)
                probe = (
                    "from antigravity_mic_bridge.controller import default_ui_config_path; "
                    "print(default_ui_config_path())"
                )
                res = subprocess.run(
                    [sys.executable, "-c", probe],
                    cwd=extracted_root,
                    env=env,
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                self.assertEqual(Path(res.stdout.strip()).resolve(), custom_cfg.resolve())

    def test_repo_default_config_path_and_env_override(self) -> None:
        prev = os.environ.pop("WHALETALK_MIC_BRIDGE_CONFIG", None)
        try:
            self.assertEqual(
                controller.default_ui_config_path().resolve(),
                (ROOT / ".tools" / "mic-bridge-ui-config.json").resolve(),
            )
            os.environ["WHALETALK_MIC_BRIDGE_CONFIG"] = str(ROOT / "build" / "override.json")
            self.assertEqual(
                controller.default_ui_config_path().resolve(),
                (ROOT / "build" / "override.json").resolve(),
            )
        finally:
            os.environ.pop("WHALETALK_MIC_BRIDGE_CONFIG", None)
            if prev is not None:
                os.environ["WHALETALK_MIC_BRIDGE_CONFIG"] = prev

    def test_unlisted_runtime_file_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wt-pkg-leak-") as tmp:
            bridge_copy = Path(tmp) / "antigravity_mic_bridge"
            shutil.copytree(
                ROOT / "tools" / "antigravity_mic_bridge",
                bridge_copy,
                ignore=shutil.ignore_patterns("__pycache__", "tests"),
            )
            (bridge_copy / "extra_unlisted_module.py").write_text("# unlisted\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "extra_unlisted_module.py"):
                check_unlisted_runtime_files(bridge_copy)
