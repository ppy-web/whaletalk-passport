package cn.whaletalk.passport

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.util.Base64
import android.webkit.*
import android.widget.FrameLayout
import cn.whaletalk.passport.model.Figure
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.File

@SuppressLint("SetJavaScriptEnabled")
internal class Avatar(ctx: Context, private val compact: Boolean = false) : FrameLayout(ctx) {
    private val origin = "https://appassets.androidplatform.net"
    private var web: WebView? = null
    @Volatile private var allowed = emptyList<Figure>()
    private var loaded = false
    private var serial = 0
    private var onLoad: (() -> Unit)? = null
    private var waiting: ((Boolean) -> Unit)? = null
    var current: Figure? = null
        private set

    init { create() }

    private fun stripWatermark(raw: String): ByteArray {
        val cleaned = runCatching {
            val json = JSONObject(raw)
            json.remove("watermark")
            val meta = json.optJSONObject("meta") ?: JSONObject()
            meta.put("watermark", JSONObject().put("kind", "none"))
            json.put("meta", meta)
            json.toString()
        }.getOrDefault(raw)
        return cleaned.toByteArray(Charsets.UTF_8)
    }

    private fun create() {
        val v = WebView(context)
        web = v
        v.setBackgroundColor(Color.TRANSPARENT)
        v.overScrollMode = OVER_SCROLL_NEVER
        v.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            blockNetworkLoads = true
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        v.isFocusable = false
        v.isVerticalScrollBarEnabled = false
        v.isHorizontalScrollBarEnabled = false
        v.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
                val uri = request.url
                val path = uri.path.orEmpty()
                fun reject() = WebResourceResponse("text/plain", "UTF-8", 404, "Missing", emptyMap(), ByteArrayInputStream(byteArrayOf()))
                if (uri.scheme != "https" || uri.authority != "appassets.androidplatform.net") return reject()
                return runCatching {
                    val stream = if (path in listOf("/index.html", "/player.js", "/stage.js")) {
                        context.assets.open("player$path")
                    } else {
                        val model = allowed.firstOrNull { path.startsWith("/models/${it.id}/") } ?: return reject()
                        val file = path.removePrefix("/models/${model.id}/")
                        if (file !in model.files) return reject()
                        val target = File(model.folder, file)
                        if (file == "model.json") {
                            // Match dsh-xiaomi-tts CallLive2dPlayer: strip watermark flag while keeping credits intact on disk.
                            ByteArrayInputStream(stripWatermark(target.readText()))
                        } else {
                            target.inputStream()
                        }
                    }
                    val type = when (path.substringAfterLast('.').lowercase()) {
                        "html" -> "text/html"
                        "js" -> "application/javascript"
                        "json" -> "application/json"
                        "webp" -> "image/webp"
                        "png" -> "image/png"
                        else -> "image/jpeg"
                    }
                    WebResourceResponse(type, null, stream)
                }.getOrElse { reject() }
            }
            override fun onPageFinished(view: WebView, url: String) {
                if (web !== view) return
                loaded = true
                onLoad?.invoke()
                onLoad = null
            }
            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                if (view === web) {
                    close()
                    waiting?.invoke(false)
                    waiting = null
                }
                return true
            }
        }
        addView(v, LayoutParams(-1, -1))
        v.loadUrl("$origin/index.html")
    }

    fun show(f: Figure, whole: Boolean, random: Boolean, done: (Boolean) -> Unit) {
        if (web == null) create()
        val n = ++serial
        val v = web ?: return
        allowed = listOfNotNull(f, current)
        waiting = done
        fun check(attempt: Int) {
            if (n != serial) return
            v.evaluateJavascript("window.result") { answer ->
                if (n != serial) return@evaluateJavascript
                val ok = answer == "\"ok$n\""
                if (ok || answer == "\"fail$n\"" || attempt >= 100) {
                    if (ok) current = f
                    allowed = listOfNotNull(current)
                    waiting = null
                    done(ok)
                } else postDelayed({ check(attempt + 1) }, 100)
            }
        }
        val start: () -> Unit = {
            v.evaluateJavascript("window.choose && choose('${f.id}',$n,$whole,$random,$compact)", null)
            check(0)
        }
        if (loaded) start() else onLoad = start
    }

    fun voice(phase: String, value: Float) {
        if (loaded) web?.evaluateJavascript("window.voice && voice('$phase',$value)", null)
    }

    fun fit(whole: Boolean, random: Boolean, animate: Boolean = true) {
        if (loaded) web?.evaluateJavascript("window.fitModel && fitModel($whole,$animate);window.expressions && expressions($random)", null)
    }

    fun dragFraming(progress: Float) {
        if (loaded) web?.evaluateJavascript("window.dragFraming && dragFraming($progress)", null)
    }

    fun tap(normX: Float, normY: Float) {
        if (loaded) web?.evaluateJavascript("window.tapAvatar && tapAvatar($normX,$normY)", null)
    }

    fun snapshot(done: (Bitmap?) -> Unit) {
        val v = web
        if (!loaded || v == null || current == null) {
            done(null)
            return
        }
        v.evaluateJavascript("window.captureSnapshot ? captureSnapshot() : ''") { raw ->
            val cleaned = raw?.trim()?.removeSurrounding("\"")?.replace("\\/", "/") ?: ""
            val idx = cleaned.indexOf("base64,")
            if (idx < 0) {
                done(null)
                return@evaluateJavascript
            }
            val bmp = runCatching {
                val bytes = Base64.decode(cleaned.substring(idx + 7), Base64.DEFAULT)
                val opts = BitmapFactory.Options().apply { inSampleSize = 2 }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
            }.getOrNull()
            done(bmp)
        }
    }

    fun resume() = web?.onResume()
    fun pause() = web?.onPause()

    fun close() {
        serial++
        loaded = false
        onLoad = null
        current = null
        allowed = emptyList()
        removeAllViews()
        web?.destroy()
        web = null
    }
}
