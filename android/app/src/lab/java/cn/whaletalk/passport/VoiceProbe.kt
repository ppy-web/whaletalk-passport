package cn.whaletalk.passport

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.widget.TextView
import android.view.Gravity
import cn.whaletalk.passport.voice.AudioInput
import cn.whaletalk.passport.voice.LanEndpoint
import java.io.File
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.UUID

class ProbeScreen : Activity() {
    lateinit var label: TextView
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        label = TextView(this).apply {
            setBackgroundColor(0xff0c1527.toInt())
            setTextColor(0xffbcdbff.toInt())
            gravity = Gravity.CENTER
            textSize = 18f
            text = "鲸语  ·  语音链路测试"
            keepScreenOn = true
        }
        setContentView(label)
    }
}

/** Lab-only, no RECORD_AUDIO permission. Input is a pair of local synthetic PCM fixtures. */
class VoiceProbe : Instrumentation() {
    private lateinit var options: Bundle
    override fun onCreate(arguments: Bundle?) { options = arguments ?: Bundle(); start() }
    private val events = LinkedBlockingQueue<String>()
    private val trace = StringBuilder()
    private var start = 0L
    private var round = 0
    private fun time() = SystemClock.elapsedRealtime()
    private fun record(metric: String) {
        synchronized(trace) { trace.append("$round:$metric@${time() - start} ") }
    }
    private fun waitFor(name: String, seconds: Int = 20) {
        val end = time() + 1000 * seconds
        while (time() < end) {
            val next = events.poll(500, TimeUnit.MILLISECONDS) ?: continue
            if (next.startsWith("error")) error(next)
            if (next == name) return
        }
        error("timeout:$name")
    }
    override fun onStart() {
        val ctx = targetContext
        val status = Bundle()
        var screen: ProbeScreen? = null
        var client: Passport? = null
        val secret = File(ctx.filesDir, "probe.pin")
        try {
            val host = options.getString("host") ?: "127.0.0.1"
            val local = host == "127.0.0.1"
            val port = if (local) 43102 else 3101
            val token = secret.readText().trim()
            secret.delete()
            val samples = listOf(1, 2).map { File(ctx.filesDir, "fixture-$it.pcm").readBytes() }
            val activity = startActivitySync(Intent(ctx, ProbeScreen::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) as ProbeScreen
            screen = activity
            Thread.sleep(400)
            start = time()
            val voice = Passport(activity, "android_" + UUID.randomUUID(),
                { phase, msg ->
                    record(phase)
                    activity.label.text = "鲸语  ·  语音链路测试\n\n" + when(phase) {
                        "capture" -> "正在发送第 $round 段合成语音"
                        "waiting" -> msg
                        "playing" -> "第 $round 轮  ·  正在播报"
                        "failed" -> msg
                        "idle" -> "已连接"
                        else -> "正在连接"
                    } + "\n\n麦克风未启用"
                    events.offer(if (phase == "failed") "error:$msg" else phase)
                },
                source = {
                    val data = samples[(round - 1) % 2]
                    object : AudioInput {
                        var pos = 0
                        override fun next(): ByteArray {
                            Thread.sleep(20)
                            val bytes = ByteArray(640)
                            if (pos < data.size) {
                                val size = minOf(bytes.size, data.size - pos)
                                data.copyInto(bytes, 0, pos, pos + size)
                                pos += size
                                if (pos == data.size) events.offer("drained")
                            }
                            return bytes
                        }
                        override fun close() {}
                    }
                }, metric = { record(it); events.offer(it) }, level = {})
            client = voice
            runOnMainSync { voice.connect(LanEndpoint(host, port), token) }
            waitFor("ready")
            waitFor("idle")
            val count = if (local) 10 else 2
            for (i in 1..count) {
                round = i
                runOnMainSync { voice.press() }
                waitFor("drained")
                Thread.sleep(45)
                runOnMainSync { voice.release() }
                waitFor("commit")
                waitFor("started", 100)
                waitFor("ended", 90)
                waitFor("idle")
                Thread.sleep(350)
            }
            status.putString("result", "PASS")
        } catch (e: Exception) {
            status.putString("result", if(e is IllegalStateException) e.message else e.javaClass.simpleName)
        } finally {
            secret.delete()
            runOnMainSync { client?.destroy(); screen?.finish() }
            status.putString("events_ms", trace.toString())
            finish(if (status.getString("result") == "PASS") Activity.RESULT_OK else Activity.RESULT_CANCELED, status)
        }
    }
}
