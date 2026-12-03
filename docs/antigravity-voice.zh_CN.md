# 用小鲸鱼当 Antigravity 的无线麦克风

不需要改动或重刷小鲸鱼固件！只需在电脑上安装免费虚拟声卡，再跑起仓库自带的本地桥接服务，就可以把 **WhaleTalk Passport（小鲸鱼）** 变成 Windows 的一只无线话筒，直接喂给 **Antigravity** 的 **语音听写** 或 **Voice Mode（实时语音）**。

链路：
`小鲸鱼麦克风 → Wi-Fi → 电脑桥接服务 (GCP 7.0.0) → CABLE Input → CABLE Output → Antigravity`

> [!NOTE]
> 本方案为**单向无线麦克风**（小鲸鱼收音，Antigravity 回复走电脑耳机/音箱），延迟最低且不会产生回声啸叫。需要完整 DSH 对话与小鲸鱼扬声器播报时，请使用 [中文指南](guide.zh_CN.md) 中的 DSH 连接器。

---

## 推荐小白方式：打开电脑可视化控制台（免敲命令）

如果你不想记命令行参数，可以直接打开仓库自带的中文网页控制台：

- **双击打开**：[`tools/antigravity_mic_bridge/start-console.bat`](../tools/antigravity_mic_bridge/start-console.bat)
- 或者在 PowerShell 运行：
  ```powershell
  .\tools\antigravity_mic_bridge\start.ps1 --ui
  ```

会自动在浏览器打开本地控制台（仅本机 `127.0.0.1` 可访问），里面可以直接：
- 实时看到小鲸鱼有没有连上、当前切到了哪个软件（Antigravity / Claude / Codex / DSH）、麦克风实时音量跳动、以及中文动态日志；
- 缺虚拟声卡时直接显示 3 步安装引导，还支持先切到 **无声卡联调模式** 测试连接；
- 一键复制电脑 IP、配对码和防火墙放行命令，测试播放 440Hz 测试音、测试切换桌面窗口、实时调节音量放大（不断连）。

---

## 1. 安装虚拟声卡（仅需一次）

1. 下载并解压免费的 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)。
2. 右键 **以管理员身份运行** `VBCABLE_Setup_x64.exe`，点击 **Install Driver**，安装完成后按提示重启电脑。
3. **重要：检查电脑默认扬声器**：安装完 VB-Cable 后，Windows 有时会把默认播放设备切到 `CABLE Input`，导致电脑突然没声。请打开 Windows **「设置 → 系统 → 声音」**：
   - **输出设备**：改回你平时用的 **耳机或音箱**。
   - **输入设备**：可先保持默认，或者在下面选择 `CABLE Output (VB-Audio Virtual Cable)`。

---

## 2. 启动桥接服务并做无硬件自检

在仓库根目录打开 PowerShell，运行一键启动脚本（首次会自动在 `.tools/mic-bridge-venv/` 安装 Python 依赖，不影响全局环境）：

```powershell
# 1）查看系统是否已识别到 CABLE Input
.\tools\antigravity_mic_bridge\start.ps1 --list-devices

# 2）发送 1 秒 440 Hz 测试音，验证 VB-Cable 通路
.\tools\antigravity_mic_bridge\start.ps1 --self-test-tone
```

运行 `--self-test-tone` 时，打开 Windows **「声音设置 → 输入 → CABLE Output」**，能看到音量条跟着跳动，就说明电脑端虚拟麦克风已经通了。

---

## 3. 连接小鲸鱼

### 方式 A：零改密快速切换（推荐）
如果你平时小鲸鱼连的就是这台电脑上的 DSH：
1. 先停掉 DSH 的 AI Passport 连接器（释放默认 `3101` 端口）。
2. 用**和之前一样的 4 位配对码**启动桥接服务（交互输入不留命令历史）：
   ```powershell
   .\tools\antigravity_mic_bridge\start.ps1 --prompt-code
   ```
3. 小鲸鱼不用改任何配置，大约 5 秒会自动连上电脑并响一声，屏幕显示 **「准备好了」**。

### 方式 B：4 软件同时开启 + 免重启秒切（DSH / Antigravity / Claude / Codex）
1. 电脑上照常开着 DSH 连接器（默认 `3101`），同时用 `--multi` 一键启动多软件桥接（自动同时监听 Antigravity `3102`、Claude `3103`、Codex `3104`）：
   ```powershell
   .\tools\antigravity_mic_bridge\start.ps1 --multi --prompt-code
   ```
   - 连上某个软件或开始说话时，桥接服务会自动把对应的桌面窗口切到前台（可用 `--no-focus-window` 关闭，或先跑 `--list-windows` 查看本机窗口名称）。
   - 如果想按住对讲时顺带自动唤醒 Windows 自带的 `Win+H` 语音输入（比如给 Codex / Claude 窗口直接听写打字），可加 `--trigger-win-h`（或用 `--config` 为每个软件单独配快捷键）。
2. 在小鲸鱼上长按 OK →「连接设置 → 重新配置」，手机连 `DSH-Voice-*` 打开 `http://192.168.4.1`：
   - 勾选 **沿用当前 Wi-Fi**，上方保持 DSH（端口 `3101`）；
   - 在下方 **「多软件无线麦」** 卡片中勾出你要用的软件（Antigravity `3102` / Claude 桌面端 `3103` / Codex / ChatGPT `3104`），默认沿用上方电脑 IP 和配对码；
   - （可选）勾选 **切换形象时自动切换软件**，在每个形象的下拉框里指定它绑定谁（比如：**大肥鱼/鲸鱼娘 → DSH**、**哈基米 → Antigravity**、**Claude → Claude**、**ChatGPT → Codex**；未改动的形象默认连 DSH）；
   - 点击 **保存并连接**。
3. **在小鲸鱼上随时秒切软件（无需重启）**：
   - **首页双击 OK**：在已启用的软件间循环切换；
   - **设置 → 连接设置**：第 1 行「连接：DSH / Antigravity / Claude / Codex」按 OK 切换；
   - **形象联动**：在「系统设置 → 形象联动」开启后，换到哪个形象就自动连到对应的软件。

### 防火墙放行（如小鲸鱼提示“连接电脑超时”）
以管理员身份运行 PowerShell，仅在**专用网络**放行对应 TCP 端口（不要关闭整机防火墙）：

```powershell
New-NetFirewallRule -DisplayName "WhaleTalk Multi-Software Bridge" -Direction Inbound -Protocol TCP -LocalPort 3101-3104 -Profile Private -Action Allow
```

---

## 4. 在 Antigravity 中使用

1. 打开 **Windows 声音设置 → 输入**（或 Antigravity 音频输入设置），选择 **`CABLE Output (VB-Audio Virtual Cable)`**。
2. 小鲸鱼按键操作：
   - **长按 DOWN（推荐对讲模式）**：闭麦时按住下键，等顶部出现收音图标再说话，松手即刻结束，不残留杂音。
   - **短按 OK（持续开麦模式）**：按一下开始连续收音，配合 Antigravity 的 **语音听写** 或 **Voice Mode** 连续对话；再次短按 OK 闭麦。
   - **短按 DOWN**：说话途中立刻静音取消。
3. 持续开麦说话时，桥接端会自动向小鲸鱼发送收音状态保活，防止 1 分钟无按键操作导致息屏闭麦；说完安静约 2.5 秒后恢复正常的省电息屏计时。

---

## 5. 常用参数与排错

- 声音偏小/偏大：调整 `--gain 1.5`（默认 `1.0`）。
- 关闭息屏保活反馈：`--no-vad-keepalive`。
- 查看帮助：`.\tools\antigravity_mic_bridge\start.ps1 --help`。
- **问题：命令行显示“已连接”，但 Antigravity 听不到声音**
  1. 确认小鲸鱼已短按 OK 开麦（底部麦克风图标无斜线）或正在按住 DOWN。
  2. 观察桥接终端的 `音量 [###-------]` 是否随说话跳动；若在跳动但 Antigravity 没反应，检查系统输入设备是否选成了电脑自带麦克风而非 `CABLE Output`。
- **问题：电脑突然没声音了**
  - 检查 Windows 默认**输出**设备是否被 VB-Cable 抢占成了 `CABLE Input`，改回耳机或音箱即可。
