package cn.whaletalk.passport

import android.content.Context
import android.media.*
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.util.Log
import cn.whaletalk.passport.voice.*
import org.json.JSONArray
import org.json.JSONObject

/** All protocol state is serialized on the main looper. I/O threads never own a turn. */
internal class Passport(
    ctx: Context,
    private val deviceId: String,
    private val ui: (String, String) -> Unit,
    private val source: () -> AudioInput = { Microphone() },
    private val metric: (String) -> Unit = {},
    private val level: (Float) -> Unit,
) {
    private val main = Handler(Looper.getMainLooper())
    private val am = ctx.getSystemService(AudioManager::class.java)
    private val attributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
    private var focus: AudioFocusRequest? = null
    private var transport = Transport(ctx, ::hello, ::receive, {
        reset()
        ui("connecting", "正在重连")
    }, { message ->
        reset()
        ui("failed", message)
    })
    private var negotiated = false
    private var feedback = false
    private var recorder: Recorder? = null
    private var manual: Manual? = null
    private var sequence = 0L
    private var inTurn = false
    private var processing = false
    private var turnId = ""
    private var output: Speaker? = null
    private var acked = ""
    private var generation = 0
    private var pendingMute = false
    private val settled = LinkedHashSet<String>()
    private val oldAudio = LinkedHashSet<String>()
    var micOpen = false
        private set
    val ready get() = transport.ready
    val connected get() = transport.connected
    val recording get() = manual != null
    val busy get() = recording || inTurn || output != null
    val speaking get() = output != null

    private class Manual(val id: String) {
        val preRoll = ArrayDeque<ByteArray>()
        var confirmed = false
        var drained = false
        var frames = 0
        var peakRms = 0f
    }
    private var openFrames = 0
    private var openPeakRms = 0f
    private fun id(name: String, value: String) = JSONObject().put(name, value)
    private fun send(name: String, data: JSONObject = JSONObject()) = transport.send(name, data)
    fun connect(host: LanEndpoint, code: String) {
        disconnect(false)
        ui("connecting", "正在连接")
        transport.connect(host, code)
    }
    private fun hello() {
        send("session.hello", JSONObject()
            .put("protocol", JSONObject().put("min", "7.0.0").put("max", "7.0.0"))
            .put("client", JSONObject().put("instance_id", deviceId).put("type", "dsh-passport")
                .put("version", BuildConfig.VERSION_NAME))
            .put("capabilities", JSONArray(listOf("input.audio", "playback.receipts", "input.push_to_talk", "voice.feedback")))
            .put("connection", JSONObject().put("voice_enabled", true).put("input_enabled", false).put("output_enabled", true))
            .put("locale", "zh-CN"))
    }
    private fun receive(e: JSONObject) {
        val type = e.optString("type")
        val turn = e.optString("turnId")
        val response = e.optString("responseId")
        if (turn in settled || response in oldAudio) return
        if (turn.isNotEmpty() && turnId.isNotEmpty() && turn != turnId) return
        when (type) {
            "session.ready" -> {
                val list = e.optJSONArray("capabilities") ?: JSONArray()
                val caps = (0 until list.length()).map { list.optString(it) }
                if (negotiated || e.optString("protocol_version") != "7.0.0" ||
                    !caps.containsAll(listOf("input.audio", "playback.receipts", "input.push_to_talk"))) {
                    transport.fail("请更新电脑上的终端连接器")
                } else {
                    negotiated = true
                    feedback = "voice.feedback" in caps
                }
            }
            "voice.ready" -> {
                if (!negotiated || ready || e.optInt("inputSampleRate") != 16000 || e.optInt("outputSampleRate") != 24000) {
                    transport.fail("语音格式不兼容")
                    return
                }
                transport.accept()
                metric("ready")
                ui("idle", "")
            }
            "voice.ownership" -> if (e.optString("state") == "busy") transport.fail("终端连接器正被其他设备使用")
            "error" -> {
                val reason = explain(e.optString("code"))
                if (!ready) transport.fail(reason) else if (busy || micOpen) finish(reason)
            }
            else -> if (ready) receiveVoice(type, turn, response, e)
        }
    }
    private fun receiveVoice(type: String, turn: String, response: String, e: JSONObject) {
        if (type != "audio.delta") Log.d("WhalePassport", "rx $type state=${e.optString("state")} phase=${e.optString("phase")} status=${e.optString("status")} code=${e.optString("code")}")
        if (type == "voice.ptt.started") {
            val request = manual ?: return
            if (request.id != e.optString("captureId") || request.confirmed) return
            request.confirmed = true
            while (request.preRoll.isNotEmpty() && manual === request) append(request.preRoll.removeFirst())
            commit(request)
            return
        }
        // A new manual capture causes clear/listening for the previous epoch before its start ACK.
        if (manual?.confirmed == false) return
        when (type) {
            "voice.ptt.empty" -> if (inTurn && !processing && e.optString("captureId") == sequence.toString()) {
                finish("没听清，再说一次吧")
            }
            "voice.state" -> when (e.optString("state")) {
                "processing" -> if ((inTurn || micOpen) && !recording && !processing) {
                    processing = true
                    stopInput()
                    if (!inTurn) waiting()
                    ui("waiting", "正在识别")
                }
                "listening" -> if (inTurn && processing && output == null && !recording) finish()
            }
            "voice.progress" -> {
                if (!feedback || turn.isBlank() || (!busy && !micOpen)) return
                val phase = e.optString("phase")
                if (recording && phase != "capturing") return
                if (phase == "capturing" && !processing && (micOpen || recording || inTurn)) {
                    turnId = turn
                    if (micOpen && !inTurn) ui("capture", "")
                } else if (inTurn && output == null) {
                    turnId = turn
                    when (phase) {
                        "recognizing" -> ui("waiting", "正在识别")
                        "thinking", "tool" -> ui("waiting", "正在思考")
                        "synthesizing" -> ui("waiting", "准备回答")
                    }
                }
            }
            "voice.result" -> {
                if (!feedback || turn.isBlank() || (!busy && !micOpen)) return
                val status = e.optString("status")
                if (turnId.isEmpty() && status == "cancelled") return
                if (recording && status != "failed") return
                if (turnId.isBlank()) turnId = turn
                when (status) {
                    "failed" -> finish(explain(e.optString("code")))
                    "cancelled" -> finish()
                    "completed" -> if (output == null) finish()
                }
            }
            "response.started" -> {
                if (recording || !inTurn || response.isBlank() || output != null || acked.isNotEmpty()) return
                if (!audioFocus()) {
                    send("playback.cancelled", id("responseId", response))
                    finish("无法获取音频焦点")
                    return
                }
                val extra = id("responseId", response)
                val speaker = Speaker(response, main, attributes, {
                    if (send("playback.started", extra)) {
                        metric("started")
                        ui("playing", "")
                    }
                }, level, { success ->
                    if (!success) stop("声音播放中断") else {
                        output = null
                        acked = response
                        level(0f)
                        if (send("playback.ended", id("responseId", response))) {
                            metric("ended")
                            // Wait for delivery before reopening the hands-free mic.
                            val epoch = generation
                            main.postDelayed({ if (generation == epoch && acked == response) finish() }, 1600)
                        }
                    }
                })
                output = speaker
                speaker.start()
            }
            "audio.delta" -> output?.takeIf { it.id == response }?.let {
                require(e.optInt("sampleRate") == 24000)
                val pcm = Base64.decode(e.getString("audio"), Base64.DEFAULT)
                require(pcm.isNotEmpty() && pcm.size % 2 == 0 && pcm.size <= 16384)
                if (!it.offer(pcm)) stop("播放缓冲区已满")
            }
            "audio.done" -> output?.takeIf { it.id == response }?.let {
                if (!it.offer(ByteArray(0))) stop("播放异常")
            }
            "response.done" -> if (!feedback && response.isNotEmpty() && response == acked) finish()
            "playback.clear", "response.interrupted" -> if (output != null && (response.isEmpty() || response == output?.id)) {
                finish()
            }
        }
    }
    private fun explain(code: String) = when (code) {
        "passport-turn-failed" -> "电脑端未能继续会话，请检查 DSH 消息或模型设置"
        "passport-asr-unavailable", "passport-recognition-failed" -> "请检查电脑语音识别服务"
        "passport-session-unavailable", "passport-preset-unavailable", "passport-preset-changed" -> "请检查 DSH 会话和预设"
        "passport-speech-too-short", "passport-no-speech" -> "没听清，再说一次吧"
        "passport-recording-too-long" -> "收音超时，本轮已取消"
        "passport-speech-failed", "passport-playback-failed", "passport-playback-timeout" -> "播报失败，请检查电脑语音服务"
        "passport-reply-too-long" -> "回复过长，请让助手简短回答"
        "passport-request-timeout" -> "电脑处理超时，请重试"
        else -> "本轮未完成，请重试"
    }

    private fun audioFocus(): Boolean {
        if (focus != null) return true
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes).setOnAudioFocusChangeListener({ change ->
                if (change < 0 && focus != null) {
                    setOpen(false)
                    if (busy) stop("音频已中断")
                }
            }, main).build()
        if (am.requestAudioFocus(request) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return false
        focus = request
        return true
    }
    private fun abandonFocus() {
        focus?.let { am.abandonAudioFocusRequest(it) }
        focus = null
    }
    private fun stopInput() {
        recorder?.cancel()
        recorder = null
        level(0f)
    }
    fun setOpen(open: Boolean) {
        if (!ready || micOpen == open || recording) return
        if (open) {
            if (!audioFocus()) return ui("failed", "无法获取音频焦点")
            micOpen = true
            pendingMute = false
            if (!inTurn) resumeListening()
        } else {
            micOpen = false
            stopInput()
            // Host input.mute cancels playback too, so defer it while a reply is in progress.
            if (inTurn) pendingMute = true else {
                if (send("input.mute")) finish()
            }
        }
    }
    private fun resumeListening() {
        if (!ready || !micOpen || inTurn || recorder != null) return
        if (!send("wake") || !send("input.unmute")) return
        ui("capture", "")
        startInput(null)
    }
    fun press() {
        if (!ready || recording || micOpen) return
        if (busy) stop()
        if (!ready) return
        if (!audioFocus()) return ui("failed", "无法获取音频焦点")
        val request = Manual((++sequence).toString())
        if (!send("input_audio_buffer.start", id("captureId", request.id))) return
        manual = request
        Log.d("WhalePassport", "ptt.press captureId=${request.id}")
        ui("capture", "")
        startInput(request)
        main.postDelayed({ if (manual === request && !request.confirmed) stop("收音确认超时") }, 3000)
        main.postDelayed({ if (manual === request) stop("录音超过时限，本轮已取消") }, 30000)
    }
    fun release() {
        if (manual != null) {
            Log.d("WhalePassport", "ptt.release frames=${manual?.frames} peakRms=${"%.4f".format(manual?.peakRms ?: 0f)}")
            recorder?.drain()
        }
    }
    private fun startInput(request: Manual?) {
        openFrames = 0
        openPeakRms = 0f
        lateinit var incoming: Recorder
        incoming = Recorder(main, source, { bytes ->
            if (recorder === incoming) {
                val rms = rmsOf(bytes)
                if (request != null) {
                    request.frames++
                    if (rms > request.peakRms) request.peakRms = rms
                } else {
                    openFrames++
                    if (rms > openPeakRms) openPeakRms = rms
                    if (openFrames % 75 == 0) {
                        Log.d("WhalePassport", "call.mic frames=$openFrames peakRms=${"%.4f".format(openPeakRms)}")
                        openPeakRms = 0f
                    }
                }
                if (request != null && !request.confirmed) {
                    if (request.preRoll.size >= 48) stop("网络延迟过高，本轮已取消")
                    else request.preRoll.add(bytes)
                } else append(bytes)
                if (recorder === incoming) level((rms * 7f).coerceIn(0f, 1f))
            }
        }, { error ->
            if (recorder === incoming) {
                recorder = null
                if (error != null) {
                    Log.w("WhalePassport", "mic.error=$error")
                    if (micOpen) { micOpen = false; pendingMute = true }
                    stop(error)
                } else if (request != null && manual === request) {
                    request.drained = true
                    commit(request)
                }
            }
        })
        recorder = incoming
        incoming.start()
    }
    private fun append(bytes: ByteArray) = send("input_audio_buffer.append",
        JSONObject().put("audio", Base64.encodeToString(bytes, Base64.NO_WRAP)))
    private fun commit(request: Manual) {
        if (manual !== request || !request.confirmed || !request.drained) return
        if (request.frames < 4) return stop("请按住麦克风再说话")
        manual = null
        Log.d("WhalePassport", "ptt.commit captureId=${request.id} frames=${request.frames} peakRms=${"%.4f".format(request.peakRms)}")
        if (!send("input_audio_buffer.commit", id("captureId", request.id))) return
        metric("commit")
        waiting()
        ui("waiting", "正在识别")
    }
    private fun waiting() {
        inTurn = true
        level(0f)
        val token = ++generation
        main.postDelayed({ if (token == generation && inTurn) stop("本轮等待超时") }, 185000)
    }
    fun stop(problem: String = "") {
        if (ready && (busy || micOpen)) {
            val playing = output
            if (playing == null) send("response.cancel")
            else send("playback.cancelled", id("responseId", playing.id))
        }
        finish(problem)
    }
    private fun remember(set: LinkedHashSet<String>, value: String) {
        if (value.isEmpty()) return
        set.add(value)
        if (set.size > 64) set.remove(set.first())
    }
    private fun finish(problem: String = "") {
        val epoch = ++generation
        remember(settled, turnId)
        remember(oldAudio, output?.id ?: acked)
        turnId = ""
        acked = ""
        manual = null
        inTurn = false
        processing = false
        stopInput()
        output?.close()
        output = null
        if (!micOpen) abandonFocus()
        if (!ready) return
        if (pendingMute) {
            pendingMute = false
            if (!send("input.mute")) return
        }
        if (problem.isNotEmpty()) ui("failed", problem)
        if (micOpen) {
            ui("idle", "")
            main.postDelayed({ if (epoch == generation) resumeListening() }, 220)
        } else if (problem.isEmpty()) ui("idle", "")
    }
    private fun reset() {
        negotiated = false
        feedback = false
        micOpen = false
        pendingMute = false
        finish()
        settled.clear()
        oldAudio.clear()
    }
    fun disconnect(show: Boolean = true) {
        if (ready && (busy || micOpen)) {
            val playing = output
            if (playing != null) send("playback.cancelled", id("responseId", playing.id))
            else send("response.cancel")
        }
        transport.close()
        reset()
        if (show) ui("offline", "")
    }
    fun destroy() {
        disconnect(false)
        main.removeCallbacksAndMessages(null)
        transport.destroy()
    }
}
