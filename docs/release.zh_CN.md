# WhaleTalk Passport 发版规则（Release Checklist & Packaging Rules）

本文档定义 **WhaleTalk Passport（鲸语通行证）** 发布 GitHub Release（含配套 PC 端工具包）的强制标准与验证流程。每次发布新版本都必须完整遵守以下步骤，确保普通用户无需配置开发环境、克隆仓库或手动拼装脚本，即可直接下载并解压使用。

---

## 1. 版本号同步规则

发版前，必须同步以下位置的版本号（语义化版本 `X.Y.Z`，Git Tag 与 Release 名统一带 `v` 前缀，如 `v0.3.0`）：

1. [`CMakeLists.txt`](../CMakeLists.txt)：`project(WhaleTalk-Passport VERSION X.Y.Z)`
2. [`tools/antigravity_mic_bridge/__init__.py`](../tools/antigravity_mic_bridge/__init__.py)：`__version__ = "X.Y.Z"`
3. Git Tag 与 GitHub Release 名称：`vX.Y.Z`

---

## 2. 强制 Release 附件规则：无线麦中文网页控制台独立压缩包

**规则：每次发布 GitHub Release，必须同时构建、校验并上传可独立下载解压即用的无线麦中文网页控制台压缩包及校验文件：**

- 压缩包文件名：`whaletalk-mic-console-vX.Y.Z.zip`
- SHA-256 校验文件名：`whaletalk-mic-console-vX.Y.Z.zip.sha256`
- 构建与校验脚本：[`tools/package_mic_console.py`](../tools/package_mic_console.py)

```powershell
python tools/package_mic_console.py --version vX.Y.Z --output-dir build/release
```

### 打包内容与质量红线

1. **单一 ASCII 顶层目录**：解压后统一为 `whaletalk-mic-console-vX.Y.Z/`，禁止散落文件到当前目录，禁止中文路径（避免不同解压工具乱码）。
2. **开箱即用入口**：根目录必须包含：
   - `start-console.bat`（Windows 双击一键打开网页控制台）
   - `start.ps1`（必须保留 **UTF-8 BOM** `\xef\xbb\xbf`，确保 Windows PowerShell 5.1 正常解析中文提示，并自动兼容 `--ui` / `--list-devices` / `--self-test-tone` / `--list-windows` / `--multi` / `--help` 等全部命令行能力）
   - `README.zh_CN.md`（由 [`tools/antigravity_mic_bridge/RELEASE_README.zh_CN.md`](../tools/antigravity_mic_bridge/RELEASE_README.zh_CN.md) 复制，所有说明自包含，不出现相对仓库的断链）
   - `VERSION.txt`、`LICENSE`、`NOTICE`
   - `antigravity_mic_bridge/`（白名单内全部运行时 Python 模块、`console.html` 与 `requirements.txt`）
3. **严格白名单与防漏包**：
   - 新增任何运行时 `.py` 或 `.html` 文件时，必须同步登记到 `tools/package_mic_console.py` 的 `RUNTIME_PACKAGE_FILES`；脚本会自动拦截未登记文件。
   - 严禁打入 `__pycache__/`、`*.pyc`、`tests/`、`.tools/`、`.venv/`、`config/`、个人日志、配对码配置、凭据或本机绝对路径。
4. **独立配置与虚拟环境**：
   - 解压包首次运行应在包根目录创建局部 `.venv/` 与 `config/mic-bridge-ui-config.json`，不得写入全局 Python 或依赖上游仓库目录；同时支持 `WHALETALK_MIC_BRIDGE_CONFIG` 与 `WHALETALK_MIC_BRIDGE_VENV` 环境变量覆盖。
5. **自动自检通过**：
   - `package_mic_console.py` 必须完成 `.sha256` 核验、ASCII/路径安全扫描，并在隔离临时目录执行真实解压导入测试（`python -m antigravity_mic_bridge --help` 与独立包默认配置路径断言）。
   - 发版前必须在真实解压目录执行一次 `start.ps1 --help` 冒烟验证。

---

## 3. 发版前门禁检查（全部通过后才可打 Tag）

1. **文档同步检查**：
   - [`README.md`](../README.md) 中包含清晰的 Release 压缩包下载入口、解压启动步骤（`start-console.bat` / `start.ps1`）及环境要求（Windows 10/11、Python 3.10+、VB-Audio Virtual Cable）。
   - [`docs/antigravity-voice.zh_CN.md`](antigravity-voice.zh_CN.md) 与 [`tools/antigravity_mic_bridge/RELEASE_README.zh_CN.md`](../tools/antigravity_mic_bridge/RELEASE_README.zh_CN.md) 与当前默认快捷键、端口和界面功能一致。
2. **无线麦桥接、控制台与打包单元测试**：
   ```powershell
   .\.tools\mic-bridge-venv\Scripts\python.exe -m unittest discover -s tools/antigravity_mic_bridge/tests -p 'test_*.py' -v
   ```
3. **诊断助手单元测试**：
   ```powershell
   python -m unittest discover -s .agents/skills/whaletalk-connect-debug/scripts -p 'test_*.py'
   ```
4. **固件静态与完整构建门禁**（在 ESP-IDF 5.5.3 环境执行）：
   ```powershell
   python tools/validate.py --static
   python tools/validate.py
   ```
5. **生成并验证无线麦控制台发布包**：
   ```powershell
   python tools/package_mic_console.py --version vX.Y.Z --output-dir build/release
   ```
6. **禁止提交检查**：
   - 核对 `git status` 与 `git diff --cached`，严禁提交日志、凭据、NVS、`build/` 产物、`*.bin`/`*.elf`/`*.map` 或本机工具链绝对路径（例如本地 `AGENTS.md` 中的本机路径）。

---

## 4. 提交、打 Tag 与发布 GitHub Release

```powershell
# 1. 提交干净的发版改动并推送主分支
git push origin main

# 2. 创建并推送带注释版本标签
git tag -a vX.Y.Z -m "WhaleTalk Passport vX.Y.Z"
git push origin vX.Y.Z

# 3. 创建 GitHub Release 并上传独立控制台压缩包及 SHA-256 校验文件
gh release create vX.Y.Z `
  build/release/whaletalk-mic-console-vX.Y.Z.zip `
  build/release/whaletalk-mic-console-vX.Y.Z.zip.sha256 `
  --title "WhaleTalk Passport vX.Y.Z" `
  --notes-file <release-notes.md>

# 4. 校验线上 Release 附件完整可见
gh release view vX.Y.Z --json tagName,url,assets
```
