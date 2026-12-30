# 小智 Android 客户端能否作为鲸语基座

**建议保留[鲸语 Android 原生方案](android-plan.zh_CN.md)，按需复用小智旧版的独立控件。** 如果项目必须从小智源码起步，优先选原生提交 `e5b4fb8`。直接沿用当前 Flutter 主线，很难同时达到单 APK ≤ 5 MiB、DSH 语音对话和本地 `.livliv` 切换三个目标。

## 核对了哪些版本

| 版本 | 实际可利用的部分 | 对鲸语的影响 |
| --- | --- | --- |
| [公开主线 `30a0c80`](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/pubspec.yaml) | Flutter 聊天页已有[按住说话、上滑取消、触觉反馈](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/lib/screens/chat_screen.dart#L876-L924)，可参考交互。 | 依赖 Flutter 引擎和多个音频插件。需要单独接入 Passport 协议、播放回执和形象渲染。 |
| [最后的公开原生快照 `e5b4fb8`](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/app/build.gradle.kts) | Java、XML、系统录放音接口和独立波形控件。已比对 Git，`app/` 与 `v1.9.5` 内容一致，该快照还包含[许可证](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/LICENSE)。 | 该版 `minSdk = 30`，高于鲸语计划的 API 26。整包继承还要移除 Opus、JNI、CMake 及自动开麦等逻辑。 |
| [README 中的商业产品](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/README.md#L86-L176) | 介绍了原生客户端以及 V3 的模型导入和切换。 | 两份公开代码中均未找到 Live2D 播放器或 `.livliv` 导入实现。商业版的源码、授权与格式兼容性未验证。 |

## 连接验证

在回环地址上临时启动 `dsh-xiaomi-tts`（`8511005`）的真实 `PassportBridge`，以测试会话替代真实 Agent，未调用 ASR 或 TTS。用测试客户端重放两版源码定义的首条 JSON 消息，均已通过 WebSocket 鉴权。

| 输入 | 本地结果 |
| --- | --- |
| [Flutter 的 `hello` v1](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/lib/services/xiaozhi_websocket_manager.dart#L185-L198) | 约 10 秒后关闭，`1008 handshake-timeout`。 |
| [原生版的 `hello` v3](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/app/src/main/java/com/lhht/xiaozhi/models/websokcet/send/core/WebSocketSendMsgDataFactory.java#L25-L38) | 同样在约 10 秒后握手超时。 |
| [Passport 的 `session.hello`](protocol.md) 加二进制测试帧 | 握手成功，二进制帧被拒绝，`1008 invalid-event`。 |
| Passport 握手、按下、20 ms 静音 PCM、松手提交 | 收到 `session.ready`、`voice.ready`、`voice.ptt.started` 和同一录音编号的 `voice.ptt.empty`。 |

因此仅替换 IP、端口和配对码无法对话。两版小智都使用 Opus 二进制音频。鲸语要发送 16 kHz PCM16LE 的 Base64 事件，播放 24 kHz PCM，按录音和回复编号处理确认、取消与重连。[原生通话页](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/app/src/main/java/com/lhht/xiaozhi/activities/VoiceCallActivity.java#L720-L753)依据收包间隔推断播报结束并延迟开麦，鲸语需在播放头走完后发送 `playback.ended`，随后保持闭麦。

## 体积与复用实测

- **Flutter 主线的体积风险高。** [上游构建脚本](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/.github/workflows/build.yml#L15-L78)固定 Flutter 3.29.2 并构建 Debug APK。[Flutter 官方说明](https://docs.flutter.dev/perf/app-size)指出调试包无法代表发布体积。按[对应引擎版本](https://raw.githubusercontent.com/flutter/flutter/3.29.2/bin/internal/engine.version)检查了 [ARM64 Release 归档](https://storage.googleapis.com/download.flutter.io/io/flutter/arm64_v8a_release/1.0.0-18b71d647a292a980abb405ac7d16fe1f0b20434/arm64_v8a_release-1.0.0-18b71d647a292a980abb405ac7d16fe1f0b20434.jar)，单个 `libflutter.so` 原始大小 11,057,504 字节，归档压缩后 5,101,058 字节，约 4.86 MiB。按相同预算再加鲸鱼娘和 LivLiv 资源约 203 KiB，已约 5.06 MiB，尚未计入应用逻辑和其他插件。这是分项估算，最终大小需用签名 APK 测量。
- **原生控件可单独抽取。** 用 Android API 37 的 `android.jar` 单独编译了 [WaveformView](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/app/src/main/java/com/lhht/xiaozhi/views/WaveformView.java) 和 [RippleWaveView](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/app/src/main/java/com/lhht/xiaozhi/views/RippleWaveView.java)，D8 以 `--min-api 26` 生成的独立 DEX 为 6,972 字节。接入前要处理单采样点的绘制边界，并在控件离屏时停止循环动画。未做真机绘制或功耗测试。

## 建议落地顺序

1. 沿用 Kotlin 原生工程和当前 DSH 连接器，先用真机验证按住说话、松手、播放回执、第二轮和取消。保留电脑端和 ESP32 的现有协议。
2. 使用 DSH 通话鲸鱼娘作为默认形象。接入 [LivLiv Player](https://github.com/livliv-dev/player)，在手机本地完成两份 `.livliv` 文件的导入、预览、半身与全身切换、重启恢复，验证播报期间切换不中断音频。
3. 只在确有需要时移植旧版波形或涟漪控件。参考 [Apache 2.0 第 4 节](https://github.com/TOM88812/xiaozhi-android-client/blob/e5b4fb85591ca732ebf8011c70c0181e3ccd041e/LICENSE#L89-L123)，随分发提供许可、保留适用声明并标明修改。不要沿用上游的[调试签名](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/android/app/build.gradle.kts#L33-L40)、[凭据日志](https://github.com/TOM88812/xiaozhi-android-client/blob/30a0c80446a3a88772945244739c0e69b79c647c/lib/services/xiaozhi_websocket_manager.dart#L95-L110)或无关权限。
4. 用同一台手机测量签名包大小、启动时间、录放音与模型切换时的峰值内存。只有在跨平台需求成为优先目标且允许放宽体积预算时，再评估 Flutter 主线。

本次完成源码比对、回环协议验证、引擎归档测量和控件单独编译。未构建完整小智或鲸语 APK，未做真机通话，也未将上游代码并入本仓库。
