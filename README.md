# WhaleTalk Passport · 鲸语通行证

把 FoloToy AI Passport 变成可随身携带的 DSH 语音终端。

设备收音，经 Wi-Fi 发送给电脑上的 DSH，由本机 ASR 转写、专用 Agent 对话，
再把插件生成的语音送回设备播放。设备端无需配置模型 API Key。

这是从 [dsh-xiaomi-tts](https://github.com/ppy-web/dsh-plugin-xiaomi-mimo-tts)
中独立的**设备应用仓库**，包含固件、官方 BSP、构建验证工具和连接排错技能。
DSH 的 AI Passport 连接器、ASR、Agent 与 TTS 继续由电脑端提供。

## 界面预览

内置大肥鱼、鲸鱼娘、Claude、ChatGPT 和哈基米五种形象。另有「仅背景」选项，可完整显示自定义背景。五套立绘各有待机、聆听、思考、说话、眨眼和错误表情。
长按 OK 打开设置，在「系统设置 → 界面」短按 OK 循环切换，再长按 OK 返回首页。选择在重启后保留。

![鲸语设备界面：五套角色、对话状态、形象设置与配网](docs/images/device-preview.png)

以上由当前应用的真实 LVGL 渲染器生成，为**合成状态预览，并非实机截图**。

手机配网页顶部提供三个独立标签页：**「连接鲸语」**、**「多软件无线麦」** 与 **「自定义背景」**。

| 连接鲸语 | 自定义背景 |
| --- | --- |
| <img src="docs/images/connection-page.jpg" alt="连接鲸语页签：网络选择与连接说明" width="320"> | <img src="docs/images/background-page.jpg" alt="自定义背景页签：背景选择、预览与图片上传" width="320"> |

网页截图为本地预览，未连接设备，因此读取配置失败、刷新、上传和保存按钮禁用属于预期状态；实际使用需连接设备热点。

背景菜单内置晴海茶室、星夜鲸梦、春日樱庭、夏日浅滩、秋枫暖湖和冬日雪屋。
可在设备「系统设置 → 背景」或手机配网页选择。
八张原始示例 PNG 也可以下载上传，见[背景示例与上传说明](docs/background-examples.md)。

## 体验

- 各角色共用内置与自定义背景，使用三个实体按键操作。
- 设备配网热点无需密码；日常接入只填电脑 IP 与 4 位配对码。
- 默认关闭麦克风，短按 OK 开始/暂停，DOWN 取消，UP 调音量，长按 OK 设置。
- 16 kHz 录音、24 kHz 播放，完成播放后回执，再恢复收音。
- 可保留 Wi-Fi，仅修改电脑地址与配对码。

支持 ESP32-C3、8 MB Flash、240×320 屏幕、ES8311、无 PSRAM 的 AI Passport。
设备介绍与官方文档见 [AI Passport 官网](https://ai-passport.folotoy.cn/)。
电脑需要持续运行 DSH；不包含声学回声消除、声音自动打断或独立云端后台。

## 接入

给机器刷入本应用

安装>= dsh@0.2.2版本

```bash
npm install -g @deepseek-ai/dsh@latest
```

安装dsh配套插件（内有AI Passport连接器组件）

```bash
dsh plugin --profile web add dsh-xiaomi-tts@latest
```

设置好语音识别服务ApiKey（小米，豆包，Breeze）三选一，配置好确认能朗读

1. 在配套插件设置页中，找到并启用AI Passport 连接器。
2. 在 DSH 中启用语音输入，安装本地识别模型，准备好 ASR、对话模型和 配套插件 TTS 服务商。
3. 生成 4 位配对码。监听默认 `0.0.0.0:3101`，设备填写实际电脑网卡 IP。
4. 设备进入配网后，手机先扫左侧二维码加入 `DSH-Voice-*`，再扫右侧打开 `http://192.168.4.1`；也可手动连接。
5. 选择 2.4 GHz Wi-Fi，填电脑 IP 与相同配对码，保存重启，短按 OK 对话。

最多保留最近 6 组连接配置。长按 OK 进入设置，在「连接设置」的配网历史中短按 OK 选择，长按 DOWN 删除，也可进入「重新配置」。
同名 Wi-Fi 更新原记录，新增第 7 组替换最久未使用的一组。

连接器设置页可以生成配对码，并查看设备连接、麦克风和语音识别状态：

![AI Passport 连接器：设备连接、麦克风、语音识别状态与配对码](docs/images/connector-preview.png)

连接电脑的 Windows 移动热点时，电脑地址通常为 `192.168.137.1`，以系统实际网卡为准。
网页端口 `3080` 与设备接口 `3101` 独立。完整步骤与范围受限的防火墙示例见
[中文指南](docs/guide.zh_CN.md)；English readers can use the [English guide](docs/guide.md).
如果不想克隆源码仓库，也可以直接在 [GitHub Releases](https://github.com/ppy-web/whaletalk-passport/releases/latest) 下载开箱即用的电脑端无线麦中文控制台压缩包（`whaletalk-mic-console-v*.zip`），解压后双击 `start-console.bat` 即可使用。

### 电脑端无线麦中文控制台（下载解压即用）

想把小鲸鱼同时连向 **DSH (`3101`) / Antigravity (`3102`) / Claude (`3103`) / Codex / ChatGPT (`3104`)**，支持首页双击 OK 秒切软件、开启**双向形象联动**、自动唤醒内置听写（`Ctrl+M` / `Ctrl+Shift+D`）与松手自动回车发送，可按以下 4 步直接运行：

1. **安装前置组件（仅首次）**：
   - 安装 **Python 3.10+**（从 [Python 官网](https://www.python.org/downloads/) 安装时务必勾选 **`Add python.exe to PATH`**）；
   - 安装免费虚拟声卡 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)（管理员运行 `VBCABLE_Setup_x64.exe` 安装后重启电脑），并在 Windows「声音设置」保持默认**输出**为你的耳机/音箱、选择 **`CABLE Output`** 作为**输入**。
2. **下载并完整解压**：
   - 前往 [Releases 页面](https://github.com/ppy-web/whaletalk-passport/releases/latest) 下载 `whaletalk-mic-console-vX.Y.Z.zip`（建议顺便用同目录 `*.sha256` 核对校验值）；
   - 将压缩包**完整解压**到一个固定目录（不要直接在压缩软件预览窗内双击）。
3. **启动中文网页控制台**：
   - 双击解压目录里的 **`start-console.bat`**，首次运行会自动在包目录创建局部 `.venv` 并安装依赖，随后自动在浏览器打开 `http://127.0.0.1:3100/`；
   - 如需在 PowerShell 中使用命令行能力（如检测设备或发送 440Hz 测试音），可在解压目录执行：
     ```powershell
     .\start.ps1 --list-devices
     .\start.ps1 --self-test-tone
     .\start.ps1 --list-windows
     .\start.ps1 --help
     ```
4. **连接小鲸鱼**：
   - 小鲸鱼长按 OK 进入「连接设置 → 重新配置」，手机连上热点 `DSH-Voice-*` 打开 `http://192.168.4.1`，在 **「多软件无线麦」** 页签勾选需要的软件并核对电脑 IP 与控制台显示的 4 位配对码即可。
   - 更多玩法与排错见 [多软件无线麦克风指南](docs/antigravity-voice.zh_CN.md)。

**Host 版本要求：** 需要包含 4 位配对、会话恢复以及发送节拍补偿的连接器。
这些配套改动独立维护在插件中；若已安装的发布版尚未包含，请使用对应的开发源码构建，
不能仅更新设备固件来获得电脑端播放节拍修正。线协议见 [protocol.md](docs/protocol.md)。

本次独立托管的是设备源码；配套连接器的开发改动仍需在插件仓库单独提交和发布，
因此暂不把此仓库作为面向普通用户的一键固件发行版。

## 鲸语 Android 轻量版（手机免硬件直连）

仓库 `android/` 目录新增纯原生 Kotlin 安卓客户端，可将一部普通 Android 手机直接变成 DSH 的局域网语音终端（复刻同一套 GCP 7.0.0 音频协议）：

- **双模式通话舞台**：默认优先按住对讲（支持上滑取消与插话打断），底部微信通话式三圆钮一键切换自由麦通话模式；支持左右跟手滑切页、上下滑 60fps 丝滑切换半身/全身、点击人物表情动作互动。
- **内置 Live2D 与舞台背景**：内置 6 套可删除 `.livliv` 模型并保留本地离线导入预览；内置 4 套舞台背景 + 相册自定义背景图 + 实时模糊/亮暗调节。
- 详细设计与真机说明见 [UI 设计与交互规范](docs/android-ui-preview.md)、[开发计划](docs/android-plan.zh_CN.md) 与 [真机试用记录](docs/android-preview.zh_CN.md)。

## 开发

Windows PowerShell，从本仓库根目录执行：

```powershell
./tools/setup.ps1
. ./tools/activate.ps1
python tools/validate.py
python tools/validate.py --preview
```

ESP-IDF 固定为 **5.5.3**。工具默认安装在本仓库忽略的 `.tools/`，可以通过脚本参数
复用已有 IDF、工具和 Host 编译器；不依赖原插件所在目录。Node.js 仅字体重新生成时需要。
Linux/macOS 激活同版本 IDF、安装本机 C 编译器后也可运行 Python gate。

产物是 `build/WhaleTalk-Passport-full.bin`，按内容哈希归档的匹配 ELF/MAP 和 manifest
在 `build/firmware/`。完整镜像写 `0x0` 会影响保存的配网；兼容布局上的应用更新可按
manifest 仅写应用分区 `0x10000`。构建不会自动刷机，也不自动发布二进制。

如需制作并发布 GitHub Release（必须同步打包并上传可独立下载解压即用的 `whaletalk-mic-console-vX.Y.Z.zip` 及其 `.sha256`），请遵循 [发版规则](docs/release.zh_CN.md)：

```powershell
python tools/package_mic_console.py --version vX.Y.Z --output-dir build/release
```

## 给开发助手

连接、调试与排错已沉淀为
[whaletalk-connect-debug](.agents/skills/whaletalk-connect-debug/SKILL.md)，
包含主机探测、无复位串口采集和日志分析脚本。先阅读 [AGENTS.md](AGENTS.md) 与 [发版规则](docs/release.zh_CN.md)。

## 来源与许可

MIT，保留 FoloToy 原版权声明。UI 和对话流程参考 Qwen Voice Bean，BSP 与构建验证工具
来自 AI Passport SDK，字体为 SIL OFL 1.1。具体来源和固定参考版本见 [NOTICE](NOTICE)。
