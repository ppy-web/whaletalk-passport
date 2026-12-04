# 小鲸鱼无线麦中文控制台（独立解压包）

本压缩包把 **WhaleTalk Passport（小鲸鱼）** 的**电脑端无线虚拟麦克风桥接服务**与**中文网页控制台**打包成解压即用版本，无需克隆源码仓库。

---

## 环境要求

1. **Windows 10 / Windows 11**。
2. **Python 3.10 及以上版本**：从 [Python 官网](https://www.python.org/downloads/) 下载安装时，请在安装界面底部勾选 **`Add python.exe to PATH`**。
3. **VB-Audio Virtual Cable（免费虚拟声卡）**：用于把小鲸鱼的声音送进系统麦克风列表。

---

## 3 步快速上手

### 第 1 步：安装虚拟声卡（仅需一次）

1. 下载并解压免费虚拟声卡 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)。
2. 右键 **以管理员身份运行** `VBCABLE_Setup_x64.exe`，点击 **Install Driver**，安装后按提示重启电脑。
3. 打开 Windows **「设置 → 系统 → 声音」**：
   - **输出设备**：确认仍为你平时用的 **耳机或音箱**（不要留成 `CABLE Input`，否则电脑会没声）。
   - **输入设备**：选择 **`CABLE Output (VB-Audio Virtual Cable)`**。

### 第 2 步：启动中文网页控制台

1. 将本压缩包完整解压到一个固定文件夹（例如桌面或 `D:\WhaleTalkMic\`）。
2. 双击运行根目录的 **`start-console.bat`**。
   - 首次运行会自动在本目录创建 `.venv` 虚拟环境，并安装 `websockets`、`sounddevice`、`numpy`（不会污染系统全局 Python）。
   - 如果网络下载依赖较慢，可先在 PowerShell 中设置镜像后再运行：
     ```powershell
     $env:PIP_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
     .\start.ps1 --ui
     ```
3. 启动后会自动在浏览器打开 **`http://127.0.0.1:3100/`**（仅本机可访问）。在网页中可直观查看：
   - 本机局域网 / 热点 IP 与 4 位配对码（支持一键复制）；
   - 小鲸鱼实时连接状态、当前所选软件（DSH / Antigravity / Claude / Codex）及实时音量跳动条；
   - 一键测试播放 440Hz 测试音、测试切换桌面窗口、切换无声卡联调模式、调节麦克风增益（不断连）。
4. 控制台配置文件默认保存在解压目录下的 `config\mic-bridge-ui-config.json`，下次启动会自动沿用。

### 第 3 步：连接小鲸鱼并开始说话

1. 小鲸鱼长按 **OK** 进入「连接设置 → 重新配置」，手机连接设备热点 `DSH-Voice-*`，访问 `http://192.168.4.1`：
   - 在 **「连接鲸语」** 页签填好 Wi-Fi（或勾选沿用当前 Wi-Fi）、电脑 IP 与 4 位配对码；
   - 切到顶部 **「多软件无线麦」** 页签，勾选需要启用的软件（Antigravity `3102` / Claude 桌面端 `3103` / Codex / ChatGPT `3104`），保存并连接。
2. 回到桌面后：
   - **首页双击 OK**：在小鲸鱼上免重启秒切目标软件（开启「形象联动」时，角色形象会同步切换）；
   - **长按 DOWN（推荐对讲）**：按住开始收音，松手结束；
   - **短按 OK（连续开麦）**：适合配合实时语音连续对话，再按一次闭麦；
   - **短按 DOWN**：中途取消收音，不触发自动发送。

---

## 内置自动听写与松手自动回车

中文网页控制台已内置常用软件听写联动（可在网页对应软件卡片随时修改或关闭）：

- **Antigravity (`3102`)**：开麦/按住对讲时自动聚焦窗口并触发 `Ctrl+M` 开始听写；
- **Codex / ChatGPT (`3104`)**：开麦/按住对讲时自动聚焦窗口并触发 `Ctrl+Shift+D` 开始听写；
- **说完松手自动按回车发送**：控制台右侧默认开启，松手后等待出字（可在「等出字再回车」调节 `0.3s ~ 2.5s`）再自动按 `Enter` 发送；若按 DOWN 取消或未说话则自动放弃按回车，不会误发。

---

## 全部命令行能力

除了双击 `start-console.bat` 启动网页控制台外，你也可以在解压目录打开 PowerShell 直接使用全部命令行工具：

```powershell
# 启动中文网页控制台（默认行为）
.\start.ps1 --ui

# 列出电脑可用音频输出设备（检查是否识别到 CABLE Input）
.\start.ps1 --list-devices

# 向虚拟声卡发送 1 秒 440Hz 测试音
.\start.ps1 --self-test-tone

# 列出当前可见桌面窗口及进程名（用于自定义匹配关键词）
.\start.ps1 --list-windows

# 不开网页控制台，仅在命令行启动多软件桥接并手动输入 4 位配对码
.\start.ps1 --multi --prompt-code

# 查看全部参数说明
.\start.ps1 --help
```

---

## 常见问题排查

- **Windows 弹出「Windows 已保护你的电脑」**：点击弹窗中的 **「更多信息 → 仍要运行」** 即可（也可先右键压缩包「属性 → 解除锁定」后再解压）。
- **PowerShell 提示脚本无法运行或找不到路径**：请确认你是**先完整解压压缩包**后再双击 `start-console.bat`，不要直接在压缩包预览窗口里运行。
- **小鲸鱼提示「连接电脑超时」**：以管理员身份运行 PowerShell，仅在**专用网络**放行端口 `3101-3104`（不要关闭整机防火墙）：
  ```powershell
  New-NetFirewallRule -DisplayName "WhaleTalk Multi-Software Bridge" -Direction Inbound -Protocol TCP -LocalPort 3101-3104 -Profile Private -Action Allow
  ```
- **已连接但目标软件听不到声音**：检查 Windows「声音设置 → 输入」是否已选为 `CABLE Output (VB-Audio Virtual Cable)`。

更多完整固件说明与源码仓库请见：<https://github.com/ppy-web/whaletalk-passport>
