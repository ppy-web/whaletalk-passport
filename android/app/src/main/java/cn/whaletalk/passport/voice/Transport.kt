package cn.whaletalk.passport.voice

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Handler
import android.os.Looper
import cn.whaletalk.passport.BuildConfig
import okhttp3.*
import okio.ByteString
import org.json.JSONObject
import java.io.IOException
import java.net.Proxy
import java.util.UUID
import java.util.concurrent.TimeUnit

internal data class LanEndpoint(val ip: String, val port: Int) {
    fun valid(): Boolean {
        if (port !in 1..65535) return false
        if (BuildConfig.BUILD_TYPE == "lab" && ip == "127.0.0.1") return true
        val octets = ip.split('.')
        if (octets.size != 4) return false
        val parts = octets.map {
            val n = it.toIntOrNull() ?: return false
            if (n !in 0..255 || it != n.toString()) return false
            n
        }
        return parts[0] == 10 || (parts[0] == 172 && parts[1] in 16..31) ||
            (parts[0] == 192 && parts[1] == 168)
    }
}

/** A transport owns one confirmed network. Reconnecting can never reroute a PIN to another Wi-Fi. */
internal class Transport(
    context: Context,
    private val onOpen: () -> Unit,
    private val onEvent: (JSONObject) -> Unit,
    private val onDrop: () -> Unit,
    private val onError: (String) -> Unit,
) {
    private val main = Handler(Looper.getMainLooper())
    private val cm = context.getSystemService(ConnectivityManager::class.java)
    private val base = OkHttpClient.Builder().proxy(Proxy.NO_PROXY)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .connectTimeout(5, TimeUnit.SECONDS).readTimeout(6, TimeUnit.SECONDS)
        .pingInterval(12, TimeUnit.SECONDS).build()
    private var client: OkHttpClient? = null
    private var observer: ConnectivityManager.NetworkCallback? = null
    private var wifi: Network? = null
    private var health: Call? = null
    private var socket: WebSocket? = null
    private var epoch = 0
    private var attempts = 0
    private var endpoint: LanEndpoint? = null
    private var pin = ""
    private var established = false
    var ready = false
        private set
    val connected get() = endpoint != null

    @Suppress("DEPRECATION")
    private fun wifiNetwork(): Network? = cm.allNetworks.firstOrNull { network ->
        cm.getNetworkCapabilities(network)?.run {
            hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        } == true &&
            cm.getLinkProperties(network)?.linkAddresses?.any { it.address.address.size == 4 } == true
    }

    fun connect(host: LanEndpoint, code: String) {
        close()
        if (!host.valid() || !Regex("[0-9]{4}").matches(code)) {
            onError("请核对局域网 IPv4、端口和四位配对码")
            return
        }
        val builder = base.newBuilder().connectionPool(ConnectionPool())
        if (host.ip != "127.0.0.1") {
            try {
                val selected = wifiNetwork() ?: return onError("请先连接电脑所在的 Wi-Fi 或电脑热点")
                wifi = selected
                builder.socketFactory(selected.socketFactory)
                val watch = object : ConnectivityManager.NetworkCallback() {
                    override fun onLost(network: Network) {
                        if (network == selected && observer === this) fail("Wi-Fi 已断开，请确认网络后重新连接")
                    }
                }
                cm.registerNetworkCallback(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                    .build(), watch, main)
                observer = watch
            } catch (_: Exception) {
                fail("无法使用 Wi-Fi，请检查本地网络权限")
                return
            }
        }
        client = builder.build()
        endpoint = host
        pin = code
        attempt()
    }

    private fun attempt() {
        val local = client ?: return
        val host = endpoint ?: return
        val session = ++epoch
        val request = Request.Builder().url("http://${host.ip}:${host.port}/api/health")
            .header("Authorization", "Bearer $pin").build()
        health = local.newCall(request).also { call ->
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    main.post { if (epoch == session) lost("无法访问电脑，请检查局域网和端口") }
                }
                override fun onResponse(call: Call, response: Response) {
                    val status = response.code
                    val valid = runCatching {
                        response.use {
                            if (status != 200) false else {
                                val info = JSONObject(it.peekBody(8192).string())
                                info.optBoolean("ok") && info.optString("adapter") == "passport" &&
                                    info.optString("protocol_version") == "7.0.0"
                            }
                        }
                    }.getOrDefault(false)
                    main.post {
                        if (epoch != session) return@post
                        health = null
                        when {
                            status != 200 -> fail(httpError(status))
                            !valid -> fail("请检查终端连接器版本和端口")
                            else -> upgrade(session, request.newBuilder()
                                .url("ws://${host.ip}:${host.port}/api/realtime").build())
                        }
                    }
                }
            })
        }
        main.postDelayed({ if (session == epoch && !ready) lost("握手超时，请检查电脑上的终端连接器") }, 16000)
    }

    private fun upgrade(session: Int, request: Request) {
        socket = client!!.newWebSocket(request, object : WebSocketListener() {
            private fun post(ws: WebSocket, task: () -> Unit) {
                main.post { if (session == epoch && socket === ws) task() }
            }
            override fun onOpen(webSocket: WebSocket, response: Response) = post(webSocket, onOpen)
            override fun onMessage(webSocket: WebSocket, text: String) = post(webSocket) {
                try {
                    require(text.length <= 96 * 1024)
                    onEvent(JSONObject(text))
                } catch (_: Exception) { fail("电脑返回的数据异常") }
            }
            override fun onMessage(webSocket: WebSocket, bytes: ByteString) =
                post(webSocket) { fail("请连接 DSH 的终端端口") }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = post(webSocket) {
                if (response != null) fail(httpError(response.code)) else lost("已断开，请重新连接")
            }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = post(webSocket) {
                webSocket.close(1000, null)
                when (code) {
                    4001 -> fail("此终端已在其他窗口连接")
                    4002 -> fail("终端连接器正被其他设备使用")
                    4003 -> fail("请在电脑核对允许的设备 ID")
                    1001, 1011 -> lost("连接已中断，请重新连接")
                    1013 -> fail("语音服务不可用，请检查 DSH 配置")
                    else -> fail("电脑已关闭连接")
                }
            }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) =
                post(webSocket) { fail("电脑已关闭连接") }
        })
    }

    fun accept() {
        ready = true
        established = true
        val session = epoch
        main.postDelayed({ if (epoch == session && ready) attempts = 0 }, 30000)
    }
    private fun httpError(code: Int) = when (code) {
        401, 403 -> "请核对电脑 IP 和四位配对码"
        429 -> "尝试次数太多，请稍后再试"
        503 -> "连接器忙，请稍后再试"
        else -> "请检查终端连接器端口（HTTP $code）"
    }
    fun send(type: String, data: JSONObject = JSONObject()): Boolean {
        val ws = socket ?: return false
        val ok = ws.queueSize() < 96 * 1024 &&
            ws.send(data.put("type", type).put("event_id", UUID.randomUUID().toString()).toString())
        if (!ok) fail("网络队列已满，本轮已取消")
        return ok
    }
    private fun releaseSocket() {
        epoch++
        ready = false
        health?.cancel()
        health = null
        val previous = socket
        socket = null
        if (previous != null) {
            previous.close(1000, "bye")
            main.postDelayed({ previous.cancel() }, 1200)
        }
    }
    private fun lost(message: String) {
        if (!established || attempts >= 2) return fail(message)
        releaseSocket()
        onDrop()
        val session = epoch
        val delay = if (attempts++ == 0) 850L else 2400L
        main.postDelayed({
            if (session == epoch) {
                if (wifi != null && runCatching { wifiNetwork() }.getOrNull() != wifi) {
                    fail("网络已切换，请重新确认电脑地址")
                } else attempt()
            }
        }, delay)
    }
    fun fail(message: String) {
        close()
        onError(message)
    }
    fun close() {
        releaseSocket()
        observer?.let { runCatching { cm.unregisterNetworkCallback(it) } }
        observer = null
        wifi = null
        client?.connectionPool?.evictAll()
        client = null
        endpoint = null
        pin = ""
        attempts = 0
        established = false
    }
    fun destroy() {
        close()
        base.dispatcher.executorService.shutdown()
    }
}
