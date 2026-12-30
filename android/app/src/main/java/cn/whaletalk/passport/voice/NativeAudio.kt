package cn.whaletalk.passport.voice

import android.annotation.SuppressLint
import android.media.*
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import android.os.Handler
import android.os.SystemClock
import android.util.Log
import java.io.Closeable
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.sqrt

internal fun rmsOf(bytes: ByteArray): Float {
    if (bytes.isEmpty()) return 0f
    var sum = 0.0
    for (i in bytes.indices step 2) {
        val sample = ((bytes[i].toInt() and 255) or (bytes[i + 1].toInt() shl 8)) / 32768.0
        sum += sample * sample
    }
    return sqrt(sum * 2 / bytes.size).toFloat()
}

internal fun levelOf(bytes: ByteArray): Float = (rmsOf(bytes) * 7f).coerceIn(0f, 1f)

/** Only the lab instrumentation supplies a synthetic source. Frames are always 20 ms. */
internal interface AudioInput : Closeable {
    fun next(): ByteArray
}

@SuppressLint("MissingPermission")
internal class Microphone : AudioInput {
    private val record: AudioRecord
    private var aec: AcousticEchoCanceler? = null
    private var ns: NoiseSuppressor? = null
    private var agc: AutomaticGainControl? = null
    private val boost: Float

    init {
        val min = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        check(min > 0)
        val buf = maxOf(min * 2, 5120)
        val sources = intArrayOf(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            MediaRecorder.AudioSource.MIC,
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
        )
        var opened: AudioRecord? = null
        var pickedSource = -1
        for (src in sources) {
            val candidate = runCatching {
                AudioRecord(src, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, buf)
            }.getOrNull() ?: continue
            if (candidate.state == AudioRecord.STATE_INITIALIZED) {
                try {
                    candidate.startRecording()
                    if (candidate.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                        opened = candidate
                        pickedSource = src
                        break
                    }
                } catch (_: Exception) {
                }
            }
            runCatching { candidate.release() }
        }
        record = opened ?: error("AudioRecord init failed")
        val sid = record.audioSessionId
        if (AcousticEchoCanceler.isAvailable()) {
            aec = runCatching { AcousticEchoCanceler.create(sid)?.apply { enabled = true } }.getOrNull()
        }
        if (NoiseSuppressor.isAvailable()) {
            ns = runCatching { NoiseSuppressor.create(sid)?.apply { enabled = true } }.getOrNull()
        }
        if (AutomaticGainControl.isAvailable()) {
            agc = runCatching { AutomaticGainControl.create(sid)?.apply { enabled = true } }.getOrNull()
        }
        // Only apply gentle digital gain if hardware AGC is unavailable and source isn't VOICE_COMMUNICATION.
        boost = if (agc?.enabled == true || pickedSource == MediaRecorder.AudioSource.VOICE_COMMUNICATION) 1.35f else 2.2f
        Log.d("WhalePassport", "Mic opened source=$pickedSource sid=$sid aec=${aec?.enabled} ns=${ns?.enabled} agc=${agc?.enabled} boost=$boost")
    }

    override fun next(): ByteArray {
        val frame = ByteArray(640)
        var count = 0
        while (count < frame.size) {
            val n = record.read(frame, count, frame.size - count, AudioRecord.READ_BLOCKING)
            check(n > 0 && n % 2 == 0)
            count += n
        }
        if (boost > 1.01f) {
            for (i in frame.indices step 2) {
                val raw = (frame[i].toInt() and 255) or (frame[i + 1].toInt() shl 8)
                val scaled = (raw * boost).toInt().coerceIn(-32768, 32767)
                frame[i] = (scaled and 255).toByte()
                frame[i + 1] = ((scaled ushr 8) and 255).toByte()
            }
        }
        return frame
    }

    override fun close() {
        runCatching { aec?.release() }; aec = null
        runCatching { ns?.release() }; ns = null
        runCatching { agc?.release() }; agc = null
        runCatching { record.stop() }
        record.release()
    }
}

internal class Recorder(
    private val main: Handler,
    private val source: () -> AudioInput,
    private val frame: (ByteArray) -> Unit,
    private val done: (String?) -> Unit,
) {
    @Volatile private var running = true
    @Volatile private var discard = false
    private val pending = AtomicInteger()
    private val thread = Thread({
        var failure: String? = null
        try {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_AUDIO)
            if (running) source().use { input ->
                while (running) {
                    val bytes = input.next()
                    if (pending.incrementAndGet() > 32) {
                        failure = "收音队列已满，本轮已取消"
                        discard = true
                        break
                    }
                    main.post {
                        pending.decrementAndGet()
                        if (!discard) frame(bytes)
                    }
                }
            }
        } catch (_: Exception) {
            if (running) failure = "无法录音，请检查麦克风权限或占用情况"
        } finally {
            main.post { done(failure) }
        }
    }, "whale-input")
    fun start() = thread.start()
    fun drain() { running = false }
    fun cancel() { discard = true; running = false }
}

internal class Speaker(
    val id: String,
    private val main: Handler,
    private val attributes: AudioAttributes,
    private val started: () -> Unit,
    private val envelope: (Float) -> Unit,
    private val completed: (Boolean) -> Unit,
) {
    private val frames = ArrayBlockingQueue<ByteArray>(120)
    @Volatile private var live = true
    @Volatile private var track: AudioTrack? = null
    private var receivedEnd = false
    private val worker = Thread({ play() }, "whale-output")
    fun start() = worker.start()
    fun offer(bytes: ByteArray): Boolean {
        if (receivedEnd) return true
        if (bytes.isEmpty()) {
            receivedEnd = true
            return live && frames.offer(bytes)
        }
        // Bound both time and memory, including when a host batches audio chunks.
        var offset = 0
        while (offset < bytes.size) {
            val end = minOf(offset + 960, bytes.size)
            if (!live || !frames.offer(if (offset == 0 && end == bytes.size) bytes else bytes.copyOfRange(offset, end))) return false
            offset = end
        }
        return true
    }
    fun close() {
        live = false
        worker.interrupt()
        runCatching { track?.pause(); track?.flush() }
    }
    private fun play() {
        var output: AudioTrack? = null
        var success = false
        try {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_AUDIO)
            val min = AudioTrack.getMinBufferSize(24000, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
            check(min > 0)
            val capacity = maxOf(min, 5760)
            val speaker = AudioTrack.Builder().setAudioAttributes(attributes)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(24000).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setTransferMode(AudioTrack.MODE_STREAM).setBufferSizeInBytes(capacity).build()
            output = speaker
            track = speaker
            if (!live) return
            speaker.play()
            var samples = 0L
            var notified = false
            var firstWrite = 0L
            var tailTime = 0L
            fun now() = SystemClock.uptimeMillis()
            fun head() = speaker.playbackHeadPosition.toLong() and 0xffffffffL
            fun write(bytes: ByteArray) {
                var offset = 0
                var progress = now()
                while (live && offset < bytes.size) {
                    val n = speaker.write(bytes, offset, bytes.size - offset, AudioTrack.WRITE_NON_BLOCKING)
                    check(n >= 0)
                    if (n == 0) {
                        check(now() - progress < 3500)
                        Thread.sleep(4)
                    } else {
                        offset += n
                        progress = now()
                    }
                }
            }
            fun monitor() {
                if (!notified && samples > 0 && head() > 0) {
                    notified = true
                    main.post { if (live) started() }
                }
            }
            while (live) {
                val bytes = frames.poll(15, TimeUnit.SECONDS) ?: error("no audio")
                if (bytes.isEmpty()) break
                if (samples == 0L) firstWrite = now()
                write(bytes)
                val delay = ((samples - head()) * 1000 / 24000).coerceIn(0, 500)
                samples += bytes.size / 2
                tailTime = now() + delay + bytes.size / 48
                val amount = levelOf(bytes)
                main.postDelayed({ if (live) envelope(amount) }, delay)
                monitor()
            }
            if (!live || samples == 0L) return
            // Flush even sub-buffer clips. Silence is never counted as reply samples.
            write(ByteArray(capacity.coerceAtMost(24000)))
            val fallback = maxOf(firstWrite + samples * 1000 / 24000, tailTime) + 150
            val hardLimit = now() + 3500
            while (live && head() < samples) {
                monitor()
                if (now() >= fallback && head() > 0) break
                check(now() < hardLimit)
                Thread.sleep(8)
            }
            monitor()
            if (live && notified) {
                Thread.sleep(38)
                success = true
            }
        } catch (_: Exception) {
            success = false
        } finally {
            track = null
            runCatching { output?.pause(); output?.flush() }
            output?.release()
            if (live) main.post { if (live) completed(success) }
        }
    }
}
