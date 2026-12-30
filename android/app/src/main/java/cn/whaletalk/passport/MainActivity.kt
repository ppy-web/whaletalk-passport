package cn.whaletalk.passport

import android.Manifest
import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ValueAnimator
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.*
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.*
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.text.method.DigitsKeyListener
import android.view.*
import android.view.animation.DecelerateInterpolator
import android.view.inputmethod.InputMethodManager
import android.widget.*
import cn.whaletalk.passport.model.Figure
import cn.whaletalk.passport.model.Library
import cn.whaletalk.passport.model.ModelError
import cn.whaletalk.passport.model.builtins
import cn.whaletalk.passport.voice.LanEndpoint
import java.io.File
import java.io.FileOutputStream
import java.util.UUID
import java.util.concurrent.Executors
import kotlin.math.abs

class MainActivity : Activity() {
    companion object {
        private const val REQ_AUDIO = 11
        private const val REQ_LAN = 12
        private const val REQ_IMPORT_MODEL = 21
        private const val REQ_PICK_SCENE = 22
        private const val DEFAULT_LIGHT = 76
        private const val DEFAULT_BLUR = 0
    }

    private val prefs by lazy { getSharedPreferences("connection", MODE_PRIVATE) }
    private val look by lazy { getSharedPreferences("appearance", MODE_PRIVATE) }
    private val device by lazy {
        prefs.getString("device", null) ?: ("android_" + UUID.randomUUID()).also {
            prefs.edit().putString("device", it).apply()
        }
    }
    private val pool = Executors.newSingleThreadExecutor()
    private val uiHandler = Handler(Looper.getMainLooper())
    private val library by lazy { Library(applicationContext) }
    private val customSceneFile by lazy { File(noBackupFilesDir, "custom_scene.jpg") }

    // Layers
    private val root by lazy { FrameLayout(this) }
    private val ocean by lazy { Ocean(this) }
    private val mainLayer by lazy { FrameLayout(this) }
    private val avatar by lazy { Avatar(this) }
    private val connectLayer by lazy { SwipeBackHost(this, swipeLeftToClose = true) { animateToPage(0) } }
    private val settingsLayer by lazy { SwipeBackHost(this, swipeLeftToClose = false) { animateToPage(0) } }
    private val overlayLayer by lazy { FrameLayout(this) }

    // Main stage HUD
    private val statusText by lazy { label("未连接", 14, true, "EEF5FF") }
    private val statusWave by lazy { Glyph(this, "wave").apply { tint = color("6EAEF7") } }
    private val statusPill by lazy { row() }
    private val dot by lazy { View(this) }
    private val banner by lazy {
        label("", 13, true, "EAF3FF").apply {
            background = pill("CC121E33", 20, "3A7CC4FF")
            setPadding(dp(16), dp(8), dp(16), dp(8))
            alpha = 0f
            visibility = View.GONE
        }
    }
    private val cancelPill by lazy {
        label("⌃  上滑取消", 13, true, "FFD6D4").apply {
            background = pill("D45A2630", 20, "66FF7B76")
            setPadding(dp(18), dp(7), dp(18), dp(7))
            alpha = 0f
            scaleX = 0.9f
            scaleY = 0.9f
            visibility = View.GONE
        }
    }
    private val mainDots by lazy { PageDots(this) }
    private val dockCols = mutableListOf<LinearLayout>()
    private val dockNames = mutableListOf<TextView>()
    private val dockIcons = mutableListOf<Glyph>()
    private val dockShells = mutableListOf<FrameLayout>()
    private val dockGlow by lazy { View(this) }

    // Voice & model state
    private val client by lazy {
        Passport(this, device, ::render) { level ->
            avatar.voice(phase, level)
            ocean.energy = level
            statusWave.pulse = if (phase == "capture" || phase == "playing") level else 0f
        }
    }
    private var figures = listOf<Figure>()
    private var phase = "offline"
    private var message = ""
    private var call = false
    private var active = false
    private var held = false
    private var slideCancelled = false
    private var currentPage = 0 // -1 = connect, 0 = main, +1 = settings
    private var settingsBgTab = false
    private var pending: (() -> Unit)? = null
    private var pageAnim: ValueAnimator? = null
    private var bannerHide: Runnable? = null

    // Insets cached for overlays and pages
    private var insetTop = 0
    private var insetBottom = 0

    // Scenes
    private val sceneKeys = listOf("night", "sky", "seaside-tea", "moonlit-dream")
    private val sceneTitles = listOf("星夜深海", "晴空蔚海", "晴海茶室", "星夜鲸梦")
    private val sceneThumbCache = arrayOfNulls<Bitmap>(4)
    private var currentSceneBitmap: Bitmap? = null

    // Connect page live refs
    private var connectStatusDot: View? = null
    private var connectStatusTitle: TextView? = null
    private var connectStatusSub: TextView? = null
    private var connectDisconnectBtn: TextView? = null
    private var connectPrimaryBtn: TextView? = null

    // Background preview live refs
    private var previewBgImage: ImageView? = null
    private var previewDimLayer: View? = null
    private var previewAvatarImage: ImageView? = null
    private var previewBadge: TextView? = null
    private var avatarSnapshot: Bitmap? = null
    private var avatarSnapshotId: String? = null

    // Onboarding / import preview overlay
    private var activeOverlay: View? = null
    private var activeOverlayKind = 0 // 0=none, 1=guide, 2=importPreview

    private fun label(s: String, size: Int = 14, bold: Boolean = false, tint: String = "FFFFFF") =
        TextView(this).apply {
            text = s
            textSize = size.toFloat()
            gravity = Gravity.CENTER
            setTextColor(color(tint))
            if (bold) setTypeface(null, Typeface.BOLD)
        }

    private fun row(g: Int = Gravity.CENTER) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = g
    }

    private fun col(g: Int = Gravity.CENTER_HORIZONTAL) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = g
    }

    private fun box(w: Int, h: Int, g: Int = Gravity.CENTER) = FrameLayout.LayoutParams(
        if (w < 0) w else dp(w),
        if (h < 0) h else dp(h),
        g,
    )

    private fun roundedClip(view: View, radiusDp: Int) {
        view.clipToOutline = true
        view.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(v: View, outline: Outline) {
                outline.setRoundRect(0, 0, v.width, v.height, dpf(radiusDp.toFloat()))
            }
        }
    }

    private fun showBanner(text: String, durationMs: Long = 2200L, warn: Boolean = false) {
        if (text.isBlank()) return
        bannerHide?.let { uiHandler.removeCallbacks(it) }
        banner.text = text
        banner.setTextColor(color(if (warn) "FFD6D4" else "EAF3FF"))
        banner.background = pill(if (warn) "D63A1D28" else "CC111D31", 20, if (warn) "66FF7B76" else "3A7CC4FF")
        banner.visibility = View.VISIBLE
        banner.animate().cancel()
        banner.translationY = -dpf(6f)
        banner.animate().alpha(1f).translationY(0f).setDuration(180).start()
        val hide = Runnable {
            banner.animate().alpha(0f).translationY(-dpf(6f)).setDuration(220)
                .withEndAction { banner.visibility = View.GONE }.start()
        }
        bannerHide = hide
        uiHandler.postDelayed(hide, durationMs)
    }

    private fun note(s: String, warn: Boolean = false) {
        showBanner(s, if (warn) 3200L else 1900L, warn)
    }

    private fun hideKeyboard() {
        currentFocus?.let { v ->
            getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(v.windowToken, 0)
            v.clearFocus()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility =
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        }
        if (Build.VERSION.SDK_INT >= 30) {
            root.importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
        }
        call = look.getBoolean("call", false)
        ocean.blur = look.getInt("blur", DEFAULT_BLUR)
        ocean.light = look.getInt("light", DEFAULT_LIGHT)

        setContentView(root)
        root.clipChildren = true
        root.addView(ocean, box(-1, -1))
        root.addView(mainLayer, box(-1, -1))
        connectLayer.visibility = View.GONE
        settingsLayer.visibility = View.GONE
        root.addView(connectLayer, box(-1, -1))
        root.addView(settingsLayer, box(-1, -1))
        root.addView(overlayLayer, box(-1, -1))

        buildMainStage()

        root.setOnApplyWindowInsetsListener { _, ins ->
            @Suppress("DEPRECATION")
            val top = if (Build.VERSION.SDK_INT >= 30) ins.getInsets(WindowInsets.Type.systemBars()).top else ins.systemWindowInsetTop
            @Suppress("DEPRECATION")
            val bottom = if (Build.VERSION.SDK_INT >= 30) ins.getInsets(WindowInsets.Type.systemBars()).bottom else ins.systemWindowInsetBottom
            insetTop = top
            insetBottom = bottom
            applyInsetsToChrome()
            ins
        }

        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(0) { back() }
        }

        refresh()
        loadInitialScene()
        work({ library.init() }) { all ->
            figures = all
            (all.find { it.id == look.getString("current", null) } ?: all.firstOrNull())?.let { select(it, announce = false) }
        }
        if (!look.getBoolean("guide", false)) {
            root.post { showGuideOverlay() }
        }
    }

    private var topBarHolder: FrameLayout? = null
    private var bottomDockHolder: LinearLayout? = null

    private fun applyInsetsToChrome() {
        topBarHolder?.setPadding(0, insetTop + dp(10), 0, 0)
        bottomDockHolder?.setPadding(0, 0, 0, insetBottom + dp(10))
        connectLayer.setPadding(0, insetTop, 0, insetBottom)
        settingsLayer.setPadding(0, insetTop, 0, insetBottom)
        overlayLayer.setPadding(0, insetTop, 0, insetBottom)
    }

    private fun buildMainStage() {
        // 1. Full-bleed Live2D WebView (no hard bottom cut; soft CSS mask dissolves cleanly into dock)
        mainLayer.addView(avatar, box(-1, -1))

        // 2. Central touch gesture layer: supports tap interaction + smooth vertical bust/full drag + smooth horizontal page drag
        val stageTouch = View(this)
        mainLayer.addView(stageTouch, box(-1, -1).apply { topMargin = dp(78); bottomMargin = dp(180) })
        installStageGestures(stageTouch)

        // 3. Minimal symmetric top bar (Left Connect, Center Dynamic Island pill, Right Settings)
        val topBar = FrameLayout(this)
        topBarHolder = topBar
        mainLayer.addView(topBar, box(-1, -2, Gravity.TOP))

        fun topIcon(iconName: String, gravity: Int, desc: String, onClick: () -> Unit): Glyph {
            val g = Glyph(this, iconName).apply {
                background = pill("9E111D30", 24, "33FFFFFF")
                contentDescription = desc
                setOnClickListener {
                    animateTapPulse(this)
                    onClick()
                }
            }
            topBar.addView(g, box(44, 44, Gravity.TOP or gravity).apply {
                setMargins(dp(20), dp(4), dp(20), 0)
            })
            return g
        }
        topIcon("link", Gravity.START, "连接电脑") { openConnectPage() }
        topIcon("gear", Gravity.END, "形象与背景") { openSettingsPage(false) }

        topBar.addView(dot, box(10, 10, Gravity.TOP or Gravity.START).apply {
            setMargins(dp(55), dp(6), 0, 0)
        })

        statusPill.apply {
            background = pill("C80B1322", 22, "2DFFFFFF")
            setPadding(dp(12), 0, dp(16), 0)
            addView(statusWave, LinearLayout.LayoutParams(dp(22), dp(22)).apply { marginEnd = dp(6) })
            addView(statusText)
            setOnClickListener {
                if (!client.ready) openConnectPage()
            }
        }
        topBar.addView(statusPill, box(-2, 38, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
            topMargin = dp(7)
        })

        topBar.addView(banner, box(-2, -2, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
            topMargin = dp(56)
        })

        // 4. Bottom WeChat-style 3-circle dock + floating cancel pill + smooth 3-dot indicator
        val dockWrap = col().apply { clipChildren = false; clipToPadding = false }
        bottomDockHolder = dockWrap
        mainLayer.addView(dockWrap, box(-1, -2, Gravity.BOTTOM))

        dockWrap.addView(cancelPill, LinearLayout.LayoutParams(-2, -2).apply { bottomMargin = dp(12) })

        val dockRow = row(Gravity.BOTTOM).apply {
            clipChildren = false
            clipToPadding = false
            setPadding(dp(20), dp(4), dp(20), dp(4))
        }
        dockWrap.addView(dockRow, LinearLayout.LayoutParams(-1, -2))

        // Exclude bottom dock from OS edge-gesture interception (helps Meizu/Flyme long-press & edge gestures)
        if (Build.VERSION.SDK_INT >= 29) {
            dockRow.addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ ->
                if (v.width > 0 && v.height > 0) {
                    v.systemGestureExclusionRects = listOf(Rect(0, 0, v.width, v.height))
                }
            }
        }

        for (i in 0..2) {
            val column = col().apply { clipChildren = false; clipToPadding = false }
            val circleSize = if (i == 1) 78 else 60
            val shell = FrameLayout(this).apply { clipChildren = false; clipToPadding = false }
            if (i == 1) {
                dockGlow.background = pill("386EAEF7", 60)
                shell.addView(dockGlow, box(92, 92, Gravity.CENTER))
            }
            val g = Glyph(this, "").apply {
                isClickable = true
                isLongClickable = false
                if (Build.VERSION.SDK_INT >= 30) {
                    importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO
                }
            }
            shell.addView(g, box(circleSize, circleSize, Gravity.CENTER))
            column.addView(shell, LinearLayout.LayoutParams(dp(if (i == 1) 94 else 68), dp(if (i == 1) 94 else 74)).apply {
                gravity = Gravity.CENTER_HORIZONTAL
            })
            val name = label("", 13, true, "DCE8F8")
            column.addView(name, LinearLayout.LayoutParams(-2, dp(22)).apply { topMargin = dp(4) })
            dockCols.add(column)
            dockShells.add(shell)
            dockIcons.add(g)
            dockNames.add(name)
            dockRow.addView(column, LinearLayout.LayoutParams(0, -2, 1f))
        }

        dockWrap.addView(mainDots, LinearLayout.LayoutParams(dp(84), dp(18)).apply { topMargin = dp(10) })

        // Left circle: toggle PTT <-> Continuous Call mode
        dockIcons[0].setOnClickListener {
            animateTapPulse(dockIcons[0])
            if (client.micOpen) client.setOpen(false)
            if (client.busy) client.stop()
            call = !call
            refresh()
            showBanner(if (call) "已切换为通话模式" else "已切换为对讲模式", 1400L)
        }

        // Right circle: Stop current turn (when busy) or Disconnect / Connect
        dockIcons[2].setOnClickListener {
            animateTapPulse(dockIcons[2])
            if (client.busy) {
                client.stop()
                showBanner("已停止播报", 1300L)
            } else if (client.connected || phase == "connecting") {
                client.disconnect()
            } else {
                openConnectPage()
            }
        }

        // Center primary circle: PTT hold-to-talk (with barge-in + up-slide cancel) / Call tap-to-toggle mic
        var downRawY = 0f
        dockIcons[1].setOnTouchListener { v, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    v.parent?.requestDisallowInterceptTouchEvent(true)
                    if (!client.ready) {
                        animateTapPulse(v)
                        openConnectPage()
                    } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_AUDIO)
                    } else if (call) {
                        v.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                        animateTapPulse(v)
                        client.setOpen(!client.micOpen)
                        refresh()
                    } else {
                        // PTT mode: allow pressing even during AI playback (barge-in!)
                        downRawY = event.rawY
                        slideCancelled = false
                        client.press()
                        held = client.recording
                        if (held) {
                            v.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                            showPttHoldingUi(true, false)
                            refresh()
                        }
                    }
                }
                MotionEvent.ACTION_MOVE -> {
                    if (held) {
                        val lifted = downRawY - event.rawY
                        val inCancel = lifted > dp(76)
                        if (inCancel != slideCancelled) {
                            slideCancelled = inCancel
                            v.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                            showPttHoldingUi(true, inCancel)
                            refresh()
                        }
                    }
                }
                MotionEvent.ACTION_UP -> {
                    if (held) {
                        val cancelNow = slideCancelled
                        held = false
                        slideCancelled = false
                        showPttHoldingUi(false, false)
                        if (cancelNow) {
                            client.stop()
                            showBanner("已取消发送", 1300L)
                        } else {
                            client.release()
                        }
                        refresh()
                    }
                }
                MotionEvent.ACTION_CANCEL -> {
                    if (held) {
                        val cancelNow = slideCancelled
                        held = false
                        slideCancelled = false
                        showPttHoldingUi(false, false)
                        if (cancelNow) {
                            client.stop()
                            showBanner("已取消发送", 1300L)
                        } else {
                            // If a system gesture interrupted after user already spoke, gracefully release instead of silently losing it.
                            client.release()
                        }
                        refresh()
                    }
                }
            }
            true
        }
    }

    private fun animateTapPulse(v: View) {
        v.animate().cancel()
        v.scaleX = 0.92f
        v.scaleY = 0.92f
        v.animate().scaleX(1f).scaleY(1f).setDuration(180).setInterpolator(DecelerateInterpolator(2f)).start()
    }

    private fun showPttHoldingUi(holding: Boolean, cancelling: Boolean) {
        ocean.cancelHighlight = holding && cancelling
        dockIcons[1].animate().cancel()
        dockIcons[1].animate()
            .scaleX(if (holding) 1.08f else 1f)
            .scaleY(if (holding) 1.08f else 1f)
            .setDuration(160)
            .setInterpolator(DecelerateInterpolator(2f))
            .start()
        val sideAlpha = if (holding) 0.38f else 1f
        dockCols[0].animate().alpha(sideAlpha).setDuration(160).start()
        dockCols[2].animate().alpha(sideAlpha).setDuration(160).start()

        cancelPill.animate().cancel()
        if (holding) {
            cancelPill.text = if (cancelling) "松手取消发送" else "⌃  上滑取消"
            cancelPill.background = pill(if (cancelling) "E8EF4D46" else "C84A2029", 20, if (cancelling) "AAFFFFFF" else "66FF7B76")
            cancelPill.setTextColor(color(if (cancelling) "FFFFFF" else "FFD6D4"))
            cancelPill.visibility = View.VISIBLE
            cancelPill.animate().alpha(1f).scaleX(if (cancelling) 1.05f else 1f).scaleY(if (cancelling) 1.05f else 1f)
                .setDuration(150).start()
        } else {
            cancelPill.animate().alpha(0f).scaleX(0.9f).scaleY(0.9f).setDuration(150)
                .withEndAction { cancelPill.visibility = View.GONE }.start()
        }
    }

    private fun installStageGestures(touchView: View) {
        val slop = ViewConfiguration.get(this).scaledTouchSlop.toFloat()
        var downX = 0f
        var downY = 0f
        var downTime = 0L
        var mode = 0 // 0=undecided, 1=horizontal, 2=vertical
        var startWhole = false
        var dragSide = 0 // -1=connect(right swipe), +1=settings(left swipe)
        var velocity: VelocityTracker? = null

        touchView.setOnTouchListener { v, e ->
            if (activeOverlay != null || currentPage != 0 || held) return@setOnTouchListener false
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    pageAnim?.cancel()
                    downX = e.rawX
                    downY = e.rawY
                    downTime = SystemClock.uptimeMillis()
                    mode = 0
                    dragSide = 0
                    startWhole = avatar.current?.let(::whole) ?: false
                    velocity?.recycle()
                    velocity = VelocityTracker.obtain().apply { addMovement(e) }
                }
                MotionEvent.ACTION_MOVE -> {
                    velocity?.addMovement(e)
                    val dx = e.rawX - downX
                    val dy = e.rawY - downY
                    if (mode == 0 && (abs(dx) > slop || abs(dy) > slop)) {
                        mode = if (abs(dx) > abs(dy) * 1.12f) 1 else 2
                        if (mode == 1) {
                            dragSide = if (dx > 0f) -1 else 1
                            if (dragSide == -1) prepareConnectPage() else prepareSettingsPage(settingsBgTab)
                        }
                    }
                    if (mode == 1) {
                        val w = root.width.coerceAtLeast(1).toFloat()
                        if (dragSide == -1) {
                            val progress = (dx / w).coerceIn(0f, 1f)
                            applyHorizontalProgress(-progress)
                        } else {
                            val progress = (-dx / w).coerceIn(0f, 1f)
                            applyHorizontalProgress(progress)
                        }
                    } else if (mode == 2 && avatar.current != null) {
                        // Interactive smooth camera morph following vertical drag in either direction!
                        val ratio = (abs(dy) / dp(155).toFloat()).coerceIn(0f, 1.12f)
                        val progress = if (startWhole) 1f - ratio else ratio
                        avatar.dragFraming(progress)
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    velocity?.addMovement(e)
                    velocity?.computeCurrentVelocity(1000)
                    val vx = velocity?.xVelocity ?: 0f
                    val vy = velocity?.yVelocity ?: 0f
                    velocity?.recycle()
                    velocity = null

                    val dx = e.rawX - downX
                    val dy = e.rawY - downY
                    val w = root.width.coerceAtLeast(1).toFloat()

                    if (mode == 0 && e.actionMasked == MotionEvent.ACTION_UP && SystemClock.uptimeMillis() - downTime < 420) {
                        // Clean tap on character -> Live2D poke + expression + gesture!
                        val loc = IntArray(2)
                        avatar.getLocationOnScreen(loc)
                        val nx = ((e.rawX - loc[0]) / avatar.width.coerceAtLeast(1).toFloat()).coerceIn(0f, 1f)
                        val ny = ((e.rawY - loc[1]) / avatar.height.coerceAtLeast(1).toFloat()).coerceIn(0f, 1f)
                        avatar.tap(nx, ny)
                        v.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                    } else if (mode == 1) {
                        val commitRight = dragSide == -1 && (dx > w * 0.22f || vx > dp(420))
                        val commitLeft = dragSide == 1 && (-dx > w * 0.22f || vx < -dp(420))
                        val target = when {
                            commitRight -> -1
                            commitLeft -> 1
                            else -> 0
                        }
                        animateToPage(target)
                    } else if (mode == 2 && avatar.current != null) {
                        val fig = avatar.current!!
                        val commit = e.actionMasked == MotionEvent.ACTION_UP &&
                            (abs(dy) > dp(42) || abs(vy) > dp(420))
                        val targetWhole = if (commit) !startWhole else startWhole
                        framing(fig, targetWhole, showTip = commit)
                    }
                    mode = 0
                }
            }
            true
        }
    }

    // Current horizontal page offset: -1f (Connect), 0f (Main), +1f (Settings)
    private var pageOffset = 0f

    private fun applyHorizontalProgress(offset: Float) {
        pageOffset = offset.coerceIn(-1f, 1f)
        val w = root.width.coerceAtLeast(1).toFloat()
        mainDots.position = pageOffset

        // Subtle main stage parallax & depth scale
        mainLayer.translationX = -pageOffset * w * 0.26f
        val depth = 1f - abs(pageOffset) * 0.045f
        mainLayer.scaleX = depth
        mainLayer.scaleY = depth
        mainLayer.alpha = 1f - abs(pageOffset) * 0.35f

        if (pageOffset < -0.001f) {
            if (connectLayer.visibility != View.VISIBLE) connectLayer.visibility = View.VISIBLE
            connectLayer.translationX = (-1f - pageOffset) * w
            settingsLayer.visibility = View.GONE
        } else if (pageOffset > 0.001f) {
            if (settingsLayer.visibility != View.VISIBLE) settingsLayer.visibility = View.VISIBLE
            settingsLayer.translationX = (1f - pageOffset) * w
            connectLayer.visibility = View.GONE
        } else {
            connectLayer.visibility = View.GONE
            settingsLayer.visibility = View.GONE
            mainLayer.translationX = 0f
            mainLayer.scaleX = 1f
            mainLayer.scaleY = 1f
            mainLayer.alpha = 1f
        }
    }

    private fun animateToPage(target: Int) {
        if (target == -1) prepareConnectPage()
        if (target == 1) prepareSettingsPage(settingsBgTab)
        if (target == 0) hideKeyboard()

        pageAnim?.cancel()
        val start = pageOffset
        val end = target.toFloat()
        val dist = abs(end - start)
        if (dist < 0.001f) {
            finishPageSettle(target)
            return
        }
        val anim = ValueAnimator.ofFloat(start, end).apply {
            duration = (180 + dist * 130).toLong().coerceIn(180L, 320L)
            interpolator = DecelerateInterpolator(2.3f)
            addUpdateListener { applyHorizontalProgress(it.animatedValue as Float) }
            addListener(object : AnimatorListenerAdapter() {
                override fun onAnimationEnd(animation: Animator) {
                    finishPageSettle(target)
                }
            })
        }
        pageAnim = anim
        anim.start()
    }

    private fun finishPageSettle(target: Int) {
        currentPage = target
        applyHorizontalProgress(target.toFloat())
        if (target == -1) {
            window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }

    private fun openConnectPage() {
        if (held) return
        prepareConnectPage()
        animateToPage(-1)
    }

    private fun openSettingsPage(bgTab: Boolean = false) {
        if (held) return
        settingsBgTab = bgTab
        prepareSettingsPage(bgTab)
        animateToPage(1)
    }

    private fun render(state: String, text: String) {
        phase = if (state == "failed") {
            if (client.ready) "idle" else "offline"
        } else state
        message = text
        if (state == "failed") note(text, warn = true)
        avatar.voice(phase, 0f)
        ocean.phase = phase
        if (phase != "capture" && phase != "playing") {
            ocean.energy = 0f
            statusWave.pulse = 0f
        }
        if (state == "idle" && currentPage == -1 && client.ready) {
            animateToPage(0)
        }
        refresh()
    }

    private fun refresh() {
        statusText.text = when (phase) {
            "connecting", "waiting" -> message.ifEmpty { "正在处理" }
            "capture" -> "正在聆听"
            "playing" -> "正在播报"
            else -> if (client.ready) "已连接" else "未连接"
        }
        val stateHex = when {
            held && slideCancelled -> "EF4D46"
            phase == "capture" -> "39D98A"
            phase == "playing" -> "68B8FF"
            phase == "waiting" || phase == "connecting" -> "F0B85A"
            client.ready -> "6EAEF7"
            else -> "899AB4"
        }
        statusWave.tint = color(stateHex)
        statusWave.invalidate()
        dot.background = pill(
            if (client.ready) "39D98A" else if (phase == "connecting") "F0B85A" else "7D8EA8",
            12,
            "FF0D1626",
            1.5f,
        )

        // Update Connect page live status card if mounted
        connectStatusDot?.background = pill(if (client.ready) "39D98A" else if (phase == "connecting") "F0B85A" else "7D8EA8", 12)
        connectStatusTitle?.text = when {
            client.ready -> "DSH 已连接"
            phase == "connecting" -> "正在连接电脑..."
            else -> "未连接电脑"
        }
        val savedIp = prefs.getString("ip", "").orEmpty()
        val savedPort = prefs.getInt("port", 3101)
        connectStatusSub?.text = if (savedIp.isNotEmpty()) "$savedIp:$savedPort" else "请输入电脑局域网 IPv4 和配对码"
        connectDisconnectBtn?.visibility = if (client.connected || phase == "connecting") View.VISIBLE else View.GONE
        connectDisconnectBtn?.text = if (phase == "connecting") "取消" else "断开"
        connectPrimaryBtn?.text = if (client.ready) "保存并重新连接" else if (phase == "connecting") "取消连接" else "保存并连接"

        // Update WeChat-style 3-circle bottom dock
        val busy = client.busy
        val mic = if (call) client.micOpen else (held || client.recording)
        val labels = listOf(
            if (call) "切对讲" else "切通话",
            if (call) {
                if (mic) "开麦中" else "点击开麦"
            } else {
                when {
                    held && slideCancelled -> "松手取消"
                    mic -> "松手发送"
                    else -> "按住说话"
                }
            },
            if (busy && !held) "停止" else "断开",
        )
        val styles = listOf(
            if (call) "wave" else "phone",
            if (call && !mic) "mute" else "mic",
            if (busy && !held) "stop" else "hang",
        )

        for (i in 0..2) {
            dockNames[i].text = labels[i]
            dockNames[i].setTextColor(color(when {
                i == 1 && held && slideCancelled -> "FF9D99"
                i == 1 && !call && mic -> "6FF2B7"
                i == 1 && mic -> "FFFFFF"
                i == 2 && busy && !held -> "FFACA8"
                else -> "C9D8EC"
            }))
            dockIcons[i].apply {
                contentDescription = labels[i]
                icon = styles[i]
                when (i) {
                    0 -> {
                        tint = color("E9F2FF")
                        background = pill("B819263B", 60, "2CFFFFFF")
                    }
                    1 -> {
                        if (!call) {
                            // PTT mode: idle white circle, holding emerald green, cancel coral red
                            val fill = when {
                                held && slideCancelled -> "EF4D46"
                                mic -> "34D688"
                                else -> "F7FBFF"
                            }
                            tint = color(if (mic) "FFFFFF" else "102238")
                            background = pill(fill, 60, if (mic) "66FFFFFF" else "44FFFFFF")
                            dockGlow.background = pill(
                                when {
                                    held && slideCancelled -> "4AEF4D46"
                                    mic -> "4C39D98A"
                                    else -> "266EAEF7"
                                },
                                60,
                            )
                        } else {
                            // Call mode: WeChat active white mic vs muted dark glass mic
                            tint = color(if (mic) "102238" else "DCE8F8")
                            background = pill(if (mic) "F7FBFF" else "CC1A273C", 60, if (mic) "55FFFFFF" else "30FFFFFF")
                            dockGlow.background = pill(if (mic) "36FFFFFF" else "00FFFFFF", 60)
                        }
                    }
                    else -> {
                        val stopNow = busy && !held
                        tint = color(if (stopNow) "FFFFFF" else "FF8F94")
                        background = pill(
                            if (stopNow) "EF4D46" else "B24A232D",
                            60,
                            if (stopNow) "55FFFFFF" else "3AFF8F94",
                        )
                    }
                }
                invalidate()
            }
        }
    }

    private fun <T> work(fn: () -> T, done: (T) -> Unit) {
        pool.execute {
            val result = runCatching(fn)
            runOnUiThread {
                if (!isDestroyed) result.fold(done) {
                    note((it as? ModelError)?.message ?: "读取失败，请检查文件和可用空间", warn = true)
                }
            }
        }
    }

    private fun whole(f: Figure) = look.getBoolean("full.${f.id}", false)
    private fun random(f: Figure) = look.getBoolean("random.${f.id}", true)

    private fun framing(f: Figure, full: Boolean, showTip: Boolean = false) {
        look.edit().putBoolean("full.${f.id}", full).apply()
        avatar.fit(full, random(f), animate = true)
        if (showTip) showBanner(if (full) "全身视图" else "半身视图", 1100L)
        if (currentPage == 1 && !settingsBgTab) prepareSettingsPage(false)
    }

    private fun select(f: Figure, announce: Boolean = true) {
        avatar.show(f, whole(f), random(f)) { ok ->
            if (ok) {
                look.edit().putString("current", f.id).apply()
                avatarSnapshot = null
                avatarSnapshotId = null
                refreshAvatarSnapshot(f.id)
                if (currentPage == 1) prepareSettingsPage(settingsBgTab)
                if (announce) showBanner("已切换为 ${f.title}", 1200L)
            } else {
                note("模型暂时无法显示，仍可语音对话", warn = true)
            }
        }
    }

    private fun refreshAvatarSnapshot(expectedId: String) {
        uiHandler.postDelayed({
            if (isDestroyed || avatar.current?.id != expectedId) return@postDelayed
            avatar.snapshot { bmp ->
                if (bmp != null && avatar.current?.id == expectedId) {
                    avatarSnapshot = cropTransparentAvatar(bmp)
                    avatarSnapshotId = expectedId
                    previewAvatarImage?.setImageBitmap(avatarSnapshot)
                }
            }
        }, 280)
    }

    /** Crops the upper character portion from a transparent WebGL canvas snapshot for the background preview card. */
    private fun cropTransparentAvatar(src: Bitmap): Bitmap {
        val w = src.width
        val h = src.height
        if (w <= 0 || h <= 0) return src
        val top = (h * 0.10f).toInt().coerceIn(0, h - 1)
        val bot = (h * 0.72f).toInt().coerceIn(top + 1, h)
        return runCatching { Bitmap.createBitmap(src, 0, top, w, bot - top) }.getOrDefault(src)
    }

    private fun loadInitialScene() {
        val useCustom = look.getBoolean("scene_custom", false) && customSceneFile.isFile
        if (useCustom) {
            loadCustomScene(savePref = false)
        } else {
            loadBuiltInScene(look.getInt("scene", 0).coerceIn(0, sceneKeys.lastIndex), savePref = false)
        }
    }

    private fun loadBuiltInScene(index: Int, savePref: Boolean = true) {
        val idx = index.coerceIn(0, sceneKeys.lastIndex)
        work({
            assets.open("scenes/${sceneKeys[idx]}.webp").use { BitmapFactory.decodeStream(it) }
        }) { bmp ->
            currentSceneBitmap = bmp
            ocean.scene = bmp
            if (savePref) {
                look.edit().putInt("scene", idx).putBoolean("scene_custom", false).apply()
            }
            updateBgPreview()
            if (currentPage == 1 && settingsBgTab) prepareSettingsPage(true)
        }
    }

    private fun loadCustomScene(savePref: Boolean = true) {
        work({
            if (!customSceneFile.isFile) throw ModelError("未找到自定义背景图")
            BitmapFactory.decodeFile(customSceneFile.path) ?: throw ModelError("无法解码自定义背景图")
        }) { bmp ->
            currentSceneBitmap = bmp
            ocean.scene = bmp
            if (savePref) {
                look.edit().putBoolean("scene_custom", true).apply()
            }
            updateBgPreview()
            if (currentPage == 1 && settingsBgTab) prepareSettingsPage(true)
        }
    }

    private fun currentSceneName(): String =
        if (look.getBoolean("scene_custom", false) && customSceneFile.isFile) "自定义相册"
        else sceneTitles[look.getInt("scene", 0).coerceIn(0, sceneTitles.lastIndex)]

    private fun updateBgPreview() {
        val img = previewBgImage ?: return
        applySceneBlur(img, currentSceneBitmap, ocean.blur)
        previewBadge?.text = "实时预览 · ${currentSceneName()}"
        val dimView = previewDimLayer ?: return
        val light = ocean.light
        if (light < 82) {
            val dim = ((82 - light) / 82f * 0.72f).coerceIn(0f, 0.74f)
            dimView.setBackgroundColor(Color.argb((dim * 255).toInt(), 5, 11, 22))
        } else {
            val lift = ((light - 82) / 18f * 0.14f).coerceIn(0f, 0.16f)
            dimView.setBackgroundColor(Color.argb((lift * 255).toInt(), 215, 232, 255))
        }
    }

    // ==================== CONNECT PAGE (Screen 4) ====================
    private fun prepareConnectPage() {
        connectLayer.removeAllViews()
        connectLayer.setBackgroundColor(color("FF0B1322"))

        val outer = col().apply { setPadding(dp(20), dp(10), dp(20), dp(12)) }
        connectLayer.addView(outer, box(-1, -1))

        // Top bar
        val header = row(Gravity.CENTER_VERTICAL)
        header.addView(label("连接电脑", 22, true, "F4F8FF").apply { gravity = Gravity.START or Gravity.CENTER_VERTICAL }, LinearLayout.LayoutParams(0, -2, 1f))
        val backBtn = label("主舞台  →", 13, true, "DCE9FA").apply {
            background = pill("CC17243A", 18, "2CFFFFFF")
            setPadding(dp(14), dp(8), dp(14), dp(8))
            setOnClickListener { animateToPage(0) }
        }
        header.addView(backBtn, LinearLayout.LayoutParams(-2, -2))
        outer.addView(header, LinearLayout.LayoutParams(-1, dp(48)))

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            isVerticalScrollBarEnabled = false
            overScrollMode = View.OVER_SCROLL_NEVER
        }
        outer.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        val content = col().apply { setPadding(0, dp(10), 0, dp(18)) }
        scroll.addView(content, FrameLayout.LayoutParams(-1, -2))

        // Online Status Card
        val statusCard = row(Gravity.CENTER_VERTICAL).apply {
            background = pill("D0131F33", 18, "22FFFFFF")
            setPadding(dp(16), dp(14), dp(14), dp(14))
        }
        val sDot = View(this)
        connectStatusDot = sDot
        statusCard.addView(sDot, LinearLayout.LayoutParams(dp(10), dp(10)).apply { marginEnd = dp(12) })
        val sTextCol = col(Gravity.START)
        val sTitle = label("", 15, true, "F2F7FF").apply { gravity = Gravity.START }
        val sSub = label("", 12, false, "8EA4C4").apply { gravity = Gravity.START }
        connectStatusTitle = sTitle
        connectStatusSub = sSub
        sTextCol.addView(sTitle, LinearLayout.LayoutParams(-2, -2))
        sTextCol.addView(sSub, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(2) })
        statusCard.addView(sTextCol, LinearLayout.LayoutParams(0, -2, 1f))
        val discBtn = label("断开", 13, true, "FF9B9B").apply {
            background = pill("B24A222D", 14, "44FF7E82")
            setPadding(dp(14), dp(7), dp(14), dp(7))
            setOnClickListener { client.disconnect() }
        }
        connectDisconnectBtn = discBtn
        statusCard.addView(discBtn, LinearLayout.LayoutParams(-2, -2))
        content.addView(statusCard, LinearLayout.LayoutParams(-1, -2))

        // Card 1: IPv4 + 4-digit PIN slots + Remember switch
        val pairCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "22FFFFFF")
            setPadding(dp(16), dp(16), dp(16), dp(14))
        }
        content.addView(pairCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })

        val ipHead = row(Gravity.CENTER_VERTICAL)
        ipHead.addView(label("电脑局域网 IPv4", 13, true, "CBD9EE").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        ipHead.addView(label("局域网 / 热点", 12, false, "68B8FF"))
        pairCard.addView(ipHead, LinearLayout.LayoutParams(-1, -2))

        val ipInput = EditText(this).apply {
            background = pill("FF0C1524", 13, "2AFFFFFF")
            setTextColor(color("F4F8FF"))
            setHintTextColor(color("566B8A"))
            hint = "例如 192.168.1.108"
            setPadding(dp(14), 0, dp(14), 0)
            isSingleLine = true
            textSize = 16f
            typeface = Typeface.MONOSPACE
            inputType = InputType.TYPE_CLASS_NUMBER
            keyListener = DigitsKeyListener.getInstance("0123456789.")
            filters = arrayOf(InputFilter.LengthFilter(15))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            setText(prefs.getString("ip", "").orEmpty())
        }
        pairCard.addView(ipInput, LinearLayout.LayoutParams(-1, dp(48)).apply { topMargin = dp(8) })

        val pinHead = row(Gravity.CENTER_VERTICAL)
        pinHead.addView(label("4 位配对码", 13, true, "CBD9EE").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        pinHead.addView(label("保留前导 0", 12, false, "7B91B0"))
        pairCard.addView(pinHead, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })

        // 4 individual visual digit boxes backed by one EditText for seamless IME & backspace
        val pinWrap = FrameLayout(this)
        val pinSlotsRow = row(Gravity.CENTER)
        val digitBoxes = Array(4) {
            label("", 20, true, "F4F8FF").apply {
                typeface = Typeface.MONOSPACE
                background = pill("FF0C1524", 13, "2AFFFFFF")
            }
        }
        for (i in 0..3) {
            pinSlotsRow.addView(digitBoxes[i], LinearLayout.LayoutParams(0, dp(52), 1f).apply {
                if (i > 0) marginStart = dp(10)
            })
        }
        val initialPin = runCatching { Secret.read(prefs) }.getOrNull().orEmpty()
        val pinInput = EditText(this).apply {
            background = null
            setTextColor(Color.TRANSPARENT)
            isCursorVisible = false
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_NUMBER
            filters = arrayOf(InputFilter.LengthFilter(4))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            contentDescription = "4 位配对码"
            setText(initialPin)
        }
        fun syncPinSlots(s: String, focused: Boolean) {
            for (i in 0..3) {
                digitBoxes[i].text = s.getOrNull(i)?.toString().orEmpty()
                val activeSlot = focused && (i == s.length || (s.length == 4 && i == 3))
                digitBoxes[i].background = pill("FF0C1524", 13, if (activeSlot) "CC68B8FF" else "2AFFFFFF", if (activeSlot) 1.5f else 1f)
            }
        }
        pinInput.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) { syncPinSlots(s?.toString().orEmpty(), pinInput.hasFocus()) }
        })
        pinInput.setOnFocusChangeListener { _, has ->
            if (has) pinInput.setSelection(pinInput.text.length)
            syncPinSlots(pinInput.text.toString(), has)
        }
        pinInput.setOnClickListener { pinInput.setSelection(pinInput.text.length) }
        syncPinSlots(initialPin, false)
        pinWrap.addView(pinSlotsRow, box(-1, 52))
        pinWrap.addView(pinInput, box(-1, 52))
        pairCard.addView(pinWrap, LinearLayout.LayoutParams(-1, dp(52)).apply { topMargin = dp(8) })

        val divider = View(this).apply { setBackgroundColor(color("18FFFFFF")) }
        pairCard.addView(divider, LinearLayout.LayoutParams(-1, 1).apply { topMargin = dp(16); bottomMargin = dp(12) })

        val remRow = row(Gravity.CENTER_VERTICAL)
        val remTextCol = col(Gravity.START)
        remTextCol.addView(label("记住配对码", 14, true, "E8F1FF").apply { gravity = Gravity.START })
        remTextCol.addView(label("通过系统密钥库本地加密保存", 11, false, "7B91B0").apply { gravity = Gravity.START })
        remRow.addView(remTextCol, LinearLayout.LayoutParams(0, -2, 1f))
        val remember = styledSwitch(prefs.contains("pin"))
        remRow.addView(remember, LinearLayout.LayoutParams(-2, -2))
        pairCard.addView(remRow, LinearLayout.LayoutParams(-1, -2))

        // Card 2: Advanced settings (Port + Device ID with copy)
        val advCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "22FFFFFF")
            setPadding(dp(16), dp(14), dp(16), dp(16))
        }
        content.addView(advCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })

        val advHead = row(Gravity.CENTER_VERTICAL)
        advHead.addView(label("高级设置", 13, true, "CBD9EE").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        advHead.addView(label("默认端口 3101", 12, false, "7B91B0"))
        advCard.addView(advHead, LinearLayout.LayoutParams(-1, -2))

        val advRow = row(Gravity.CENTER_VERTICAL)
        // Left: Port box
        val portBox = col(Gravity.START).apply {
            background = pill("FF0C1524", 13, "22FFFFFF")
            setPadding(dp(12), dp(8), dp(12), dp(8))
        }
        portBox.addView(label("端口", 11, false, "7B91B0").apply { gravity = Gravity.START })
        val portInput = EditText(this).apply {
            background = null
            setTextColor(color("F4F8FF"))
            setPadding(0, dp(2), 0, 0)
            isSingleLine = true
            textSize = 15f
            typeface = Typeface.MONOSPACE
            inputType = InputType.TYPE_CLASS_NUMBER
            filters = arrayOf(InputFilter.LengthFilter(5))
            setText(prefs.getInt("port", 3101).toString())
        }
        portBox.addView(portInput, LinearLayout.LayoutParams(-1, -2))
        advRow.addView(portBox, LinearLayout.LayoutParams(0, -2, 0.95f))

        // Right: Device ID box with copy button
        val devBox = row(Gravity.CENTER_VERTICAL).apply {
            background = pill("FF0C1524", 13, "22FFFFFF")
            setPadding(dp(12), dp(8), dp(10), dp(8))
            setOnClickListener {
                getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("鲸语设备ID", device))
                showBanner("已复制设备 ID", 1400L)
            }
        }
        val devCol = col(Gravity.START)
        devCol.addView(label("本机设备 ID", 11, false, "7B91B0").apply { gravity = Gravity.START })
        devCol.addView(label(device.take(15) + "…", 13, false, "DCE9FA").apply {
            gravity = Gravity.START
            typeface = Typeface.MONOSPACE
            setPadding(0, dp(4), 0, 0)
        })
        devBox.addView(devCol, LinearLayout.LayoutParams(0, -2, 1f))
        devBox.addView(Glyph(this, "copy").apply { tint = color("8EA6C8") }, LinearLayout.LayoutParams(dp(24), dp(24)))
        advRow.addView(devBox, LinearLayout.LayoutParams(0, -1, 1.35f).apply { marginStart = dp(10) })
        advCard.addView(advRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })

        // Primary connect button + forget button
        val primary = label("保存并重新连接", 16, true, "072415").apply {
            background = pill("FF2BD482", 16, "44FFFFFF")
            setOnClickListener {
                hideKeyboard()
                if (phase == "connecting") {
                    client.disconnect()
                    return@setOnClickListener
                }
                val host = LanEndpoint(ipInput.text.toString().trim(), portInput.text.toString().toIntOrNull() ?: 0)
                val code = pinInput.text.toString()
                if (!host.valid()) return@setOnClickListener note("请填写电脑的局域网 IPv4 和端口", warn = true)
                if (!code.matches(Regex("[0-9]{4}"))) return@setOnClickListener note("请输入 4 位数字配对码", warn = true)
                val action = {
                    prefs.edit().putString("ip", host.ip).putInt("port", host.port).remove("pin").apply()
                    if (remember.isChecked) {
                        runCatching { Secret.write(prefs, code) }.onFailure { note("本次未保存配对码", warn = true) }
                    }
                    client.connect(host, code)
                }
                val perm = "android.permission.ACCESS_LOCAL_NETWORK"
                if (Build.VERSION.SDK_INT >= 37 && checkSelfPermission(perm) != PackageManager.PERMISSION_GRANTED) {
                    pending = action
                    requestPermissions(arrayOf(perm), REQ_LAN)
                } else {
                    action()
                }
            }
        }
        connectPrimaryBtn = primary
        content.addView(primary, LinearLayout.LayoutParams(-1, dp(52)).apply { topMargin = dp(20) })

        val forget = label("忘记这台电脑", 13, true, "EF6B6B").apply {
            setPadding(dp(16), dp(12), dp(16), dp(8))
            setOnClickListener {
                client.disconnect()
                prefs.edit().remove("ip").remove("port").remove("pin").apply()
                prepareConnectPage()
                showBanner("已清除本机配对信息", 1500L)
            }
        }
        content.addView(forget, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(4) })

        outer.addView(PageDots(this).apply { position = -1f }, LinearLayout.LayoutParams(dp(84), dp(18)).apply { topMargin = dp(4) })
        refresh()
    }

    // ==================== SETTINGS PAGE: AVATAR & BACKGROUND (Screens 5 & 6) ====================
    private fun prepareSettingsPage(bgTab: Boolean) {
        settingsBgTab = bgTab
        previewBgImage = null
        previewDimLayer = null
        previewAvatarImage = null
        previewBadge = null

        settingsLayer.removeAllViews()
        settingsLayer.setBackgroundColor(color("FF0B1322"))

        val outer = col().apply { setPadding(dp(18), dp(10), dp(18), dp(12)) }
        settingsLayer.addView(outer, box(-1, -1))

        // Top bar: Left ← 主舞台 pill, centered 形象与背景
        val header = FrameLayout(this)
        val backPill = label("←  主舞台", 13, true, "DCE9FA").apply {
            background = pill("CC17243A", 18, "2CFFFFFF")
            setPadding(dp(14), dp(8), dp(14), dp(8))
            setOnClickListener { animateToPage(0) }
        }
        header.addView(backPill, box(-2, -2, Gravity.START or Gravity.CENTER_VERTICAL))
        header.addView(label("形象与背景", 18, true, "F4F8FF"), box(-2, -2, Gravity.CENTER))
        outer.addView(header, LinearLayout.LayoutParams(-1, dp(46)))

        // Segmented 2-tab switch
        val tabBar = row().apply {
            background = pill("FF131F33", 15, "22FFFFFF")
            setPadding(dp(4), dp(4), dp(4), dp(4))
        }
        fun tabBtn(title: String, activeTab: Boolean, onClick: () -> Unit) =
            label(title, 14, true, if (activeTab) "F4F9FF" else "879DBB").apply {
                background = if (activeTab) pill("FF223756", 12, "3C68B8FF") else null
                setOnClickListener {
                    if (!activeTab) {
                        prepareSettingsPage(!bgTab)
                        // Subtle crossfade when switching tabs
                        settingsLayer.alpha = 0.92f
                        settingsLayer.animate().alpha(1f).setDuration(160).start()
                    }
                }
            }
        tabBar.addView(tabBtn("形象与模式", !bgTab) {}, LinearLayout.LayoutParams(0, dp(38), 1f))
        tabBar.addView(tabBtn("舞台背景", bgTab) {}, LinearLayout.LayoutParams(0, dp(38), 1f))
        outer.addView(tabBar, LinearLayout.LayoutParams(-1, dp(46)).apply { topMargin = dp(8) })

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            isVerticalScrollBarEnabled = false
            overScrollMode = View.OVER_SCROLL_NEVER
        }
        outer.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f).apply { topMargin = dp(10) })
        val content = col().apply { setPadding(0, dp(2), 0, dp(18)) }
        scroll.addView(content, FrameLayout.LayoutParams(-1, -2))

        if (bgTab) {
            populateBackgroundTab(content)
        } else {
            populateAvatarTab(content)
        }

        outer.addView(PageDots(this).apply { position = 1f }, LinearLayout.LayoutParams(dp(84), dp(18)).apply { topMargin = dp(4) })
    }

    private fun populateAvatarTab(content: LinearLayout) {
        // Info strip
        val tip = label("✦  切换形象仅改变画面，不中断当前语音与播报", 12, false, "9AC7FF").apply {
            background = pill("99162742", 14, "2868B8FF")
            setPadding(dp(12), dp(9), dp(12), dp(9))
        }
        content.addView(tip, LinearLayout.LayoutParams(-1, -2))

        val selected = avatar.current

        // Card 1: Live2D 构图视图 (2-way: 半身视图 / 全身视图)
        val frameCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "20FFFFFF")
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        val frameHead = row(Gravity.CENTER_VERTICAL)
        frameHead.addView(label("Live2D 构图视图", 13, true, "DCE8F8").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        frameHead.addView(label("舞台上下滑也可快切", 11, false, "7B91B0"))
        frameCard.addView(frameHead, LinearLayout.LayoutParams(-1, -2))

        val isFull = selected?.let(::whole) ?: false
        val frameSeg = row().apply {
            background = pill("FF0C1524", 13, "1EFFFFFF")
            setPadding(dp(3), dp(3), dp(3), dp(3))
        }
        fun segOption(title: String, picked: Boolean, onClick: () -> Unit) =
            label(title, 13, true, if (picked) "F4F9FF" else "879DBB").apply {
                background = if (picked) pill("FF223756", 10, "4468B8FF") else null
                setOnClickListener { onClick() }
            }
        frameSeg.addView(segOption("半身视图", !isFull) { selected?.let { framing(it, false) } }, LinearLayout.LayoutParams(0, dp(36), 1f))
        frameSeg.addView(segOption("全身视图", isFull) { selected?.let { framing(it, true) } }, LinearLayout.LayoutParams(0, dp(36), 1f))
        frameCard.addView(frameSeg, LinearLayout.LayoutParams(-1, dp(42)).apply { topMargin = dp(10) })
        content.addView(frameCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })

        // Card 2: 内置与导入模型 + 导入 .livliv + 3-column grid
        val modelCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "20FFFFFF")
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        val modelHead = row(Gravity.CENTER_VERTICAL)
        modelHead.addView(label("内置与导入模型 · 均可删除", 13, true, "DCE8F8").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        val importBtn = label("+ 导入 .livliv", 12, true, "85C7FF").apply {
            background = pill("CC1B3252", 14, "4868B8FF")
            setPadding(dp(12), dp(6), dp(12), dp(6))
            setOnClickListener {
                if (client.busy || client.micOpen) {
                    note("请先结束说话或关闭麦克风", warn = true)
                } else {
                    startActivityForResult(
                        Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE),
                        REQ_IMPORT_MODEL,
                    )
                }
            }
        }
        modelHead.addView(importBtn, LinearLayout.LayoutParams(-2, -2))
        modelCard.addView(modelHead, LinearLayout.LayoutParams(-1, -2))

        if (figures.isEmpty()) {
            modelCard.addView(
                label("模型列表为空，点击右上角导入或下方恢复内置模型", 13, false, "7B91B0").apply {
                    setPadding(0, dp(20), 0, dp(14))
                },
                LinearLayout.LayoutParams(-1, -2),
            )
        } else {
            figures.chunked(3).forEach { group ->
                val gridRow = row(Gravity.CENTER)
                group.forEachIndexed { idx, f ->
                    val isSel = f.id == selected?.id
                    val tile = FrameLayout(this).apply {
                        background = pill(
                            if (isSel) "FF1B304D" else "FF101A2C",
                            14,
                            if (isSel) "FF68B8FF" else "22FFFFFF",
                            if (isSel) 1.5f else 1f,
                        )
                        setPadding(dp(6), dp(6), dp(6), dp(6))
                        setOnClickListener {
                            select(f)
                            animateToPage(0)
                        }
                        setOnLongClickListener {
                            AlertDialog.Builder(this@MainActivity)
                                .setTitle(f.title)
                                .setMessage(f.credits.ifBlank { "Live2D (.livliv) 模型" })
                                .setPositiveButton("关闭", null)
                                .setNeutralButton("删除") { _, _ -> removeFigure(f) }
                                .show()
                            true
                        }
                    }
                    val tileBody = col()
                    val thumbWrap = FrameLayout(this).apply {
                        setBackgroundColor(color("FF1B2840"))
                        roundedClip(this, 10)
                    }
                    val thumb = ImageView(this).apply {
                        setImageBitmap(f.thumbnail)
                        scaleType = ImageView.ScaleType.CENTER_CROP
                    }
                    thumbWrap.addView(thumb, box(-1, -1))
                    tileBody.addView(thumbWrap, LinearLayout.LayoutParams(-1, dp(84)))
                    val nameLbl = label(f.title, 12, isSel, if (isSel) "FFFFFF" else "C8D7EC").apply {
                        maxLines = 1
                        setSingleLine(true)
                        ellipsize = android.text.TextUtils.TruncateAt.END
                    }
                    tileBody.addView(nameLbl, LinearLayout.LayoutParams(-1, dp(22)).apply { topMargin = dp(4) })
                    tile.addView(tileBody, box(-1, -1))

                    // Small top-right × delete circle button (matching Screen 5)
                    val del = Glyph(this, "close").apply {
                        tint = color("DCE8F8")
                        background = pill("CC0E1728", 14, "44FFFFFF")
                        setPadding(dp(4), dp(4), dp(4), dp(4))
                        contentDescription = "删除 ${f.title}"
                        setOnClickListener { removeFigure(f) }
                    }
                    tile.addView(del, box(22, 22, Gravity.TOP or Gravity.END).apply {
                        setMargins(0, dp(3), dp(3), 0)
                    })

                    gridRow.addView(tile, LinearLayout.LayoutParams(0, dp(122), 1f).apply {
                        if (idx > 0) marginStart = dp(8)
                    })
                }
                repeat(3 - group.size) {
                    gridRow.addView(View(this), LinearLayout.LayoutParams(0, dp(122), 1f).apply { marginStart = dp(8) })
                }
                modelCard.addView(gridRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
            }
        }

        // Show subtle restore built-ins link when fewer than all 6 built-ins are present
        val hasAllBuiltins = builtins.all { name -> figures.any { it.title == name } }
        if (!hasAllBuiltins) {
            val restoreBtn = label("恢复已删除的内置形象", 12, true, "7CC2FF").apply {
                setPadding(dp(8), dp(12), dp(8), dp(2))
                setOnClickListener {
                    work({ library.restore(); library.list() }) { list ->
                        figures = list
                        if (avatar.current == null) list.firstOrNull()?.let { select(it, announce = false) }
                        prepareSettingsPage(false)
                        showBanner("已恢复内置形象", 1400L)
                    }
                }
            }
            modelCard.addView(restoreBtn, LinearLayout.LayoutParams(-2, -2).apply { gravity = Gravity.CENTER_HORIZONTAL })
        }
        content.addView(modelCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })

        // Card 3: 默认语音模式 & Live2D 随机表情
        val modeCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "20FFFFFF")
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        val modeHead = row(Gravity.CENTER_VERTICAL)
        modeHead.addView(label("默认语音模式", 13, true, "DCE8F8").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        modeHead.addView(label("主屏左圆随时切换", 11, false, "7B91B0"))
        modeCard.addView(modeHead, LinearLayout.LayoutParams(-1, -2))

        val defCall = look.getBoolean("call", false)
        val modeSeg = row().apply {
            background = pill("FF0C1524", 13, "1EFFFFFF")
            setPadding(dp(3), dp(3), dp(3), dp(3))
        }
        modeSeg.addView(segOption("对讲模式（优先）", !defCall) {
            look.edit().putBoolean("call", false).apply()
            if (!client.busy && !client.micOpen) call = false
            refresh()
            prepareSettingsPage(false)
        }, LinearLayout.LayoutParams(0, dp(36), 1f))
        modeSeg.addView(segOption("通话模式", defCall) {
            look.edit().putBoolean("call", true).apply()
            if (!client.busy && !client.micOpen) call = true
            refresh()
            prepareSettingsPage(false)
        }, LinearLayout.LayoutParams(0, dp(36), 1f))
        modeCard.addView(modeSeg, LinearLayout.LayoutParams(-1, dp(42)).apply { topMargin = dp(10) })

        if (selected != null) {
            val div = View(this).apply { setBackgroundColor(color("18FFFFFF")) }
            modeCard.addView(div, LinearLayout.LayoutParams(-1, 1).apply { topMargin = dp(14); bottomMargin = dp(10) })
            val randRow = row(Gravity.CENTER_VERTICAL)
            randRow.addView(label("Live2D 随机表情", 14, true, "E8F1FF").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
            val randSwitch = styledSwitch(random(selected)).apply {
                setOnCheckedChangeListener { _, checked ->
                    look.edit().putBoolean("random.${selected.id}", checked).apply()
                    avatar.fit(whole(selected), checked, animate = false)
                }
            }
            randRow.addView(randSwitch, LinearLayout.LayoutParams(-2, -2))
            modeCard.addView(randRow, LinearLayout.LayoutParams(-1, -2))
        }
        content.addView(modeCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
    }

    private fun populateBackgroundTab(content: LinearLayout) {
        // 1. Top live preview window (matching Screen 6)
        val previewCard = FrameLayout(this).apply {
            background = pill("FF0E1729", 18, "2AFFFFFF")
            roundedClip(this, 18)
        }
        val bgImg = ImageView(this).apply { scaleType = ImageView.ScaleType.CENTER_CROP }
        previewBgImage = bgImg
        previewCard.addView(bgImg, box(-1, -1))

        val dimView = View(this)
        previewDimLayer = dimView
        previewCard.addView(dimView, box(-1, -1))

        // Subtle vignette inside preview card
        val previewVig = View(this).apply {
            background = GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                intArrayOf(color("30050B16"), 0, color("B8050B16")),
            )
        }
        previewCard.addView(previewVig, box(-1, -1))

        val avImg = ImageView(this).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        previewAvatarImage = avImg
        val curFig = avatar.current
        if (curFig != null && avatarSnapshot != null && avatarSnapshotId == curFig.id) {
            avImg.setImageBitmap(avatarSnapshot)
        } else if (curFig != null) {
            // Request live transparent WebGL snapshot immediately (fallback gracefully without opaque square box)
            avatar.snapshot { bmp ->
                if (bmp != null && avatar.current?.id == curFig.id) {
                    avatarSnapshot = cropTransparentAvatar(bmp)
                    avatarSnapshotId = curFig.id
                    previewAvatarImage?.setImageBitmap(avatarSnapshot)
                }
            }
        }
        previewCard.addView(avImg, box(-1, 174, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL))

        val badge = label("实时预览 · ${currentSceneName()}", 11, true, "E8F2FF").apply {
            background = pill("B20A1322", 14, "33FFFFFF")
            setPadding(dp(10), dp(4), dp(10), dp(4))
        }
        previewBadge = badge
        previewCard.addView(badge, box(-2, -2, Gravity.TOP or Gravity.START).apply {
            setMargins(dp(12), dp(12), 0, 0)
        })
        content.addView(previewCard, LinearLayout.LayoutParams(-1, dp(176)))
        updateBgPreview()

        // 2. Built-in 4 scenes thumbnail grid + album import button
        val sceneCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "20FFFFFF")
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        sceneCard.addView(label("内置背景（4 套）与自定义", 13, true, "DCE8F8").apply { gravity = Gravity.START })

        val isCustom = look.getBoolean("scene_custom", false) && customSceneFile.isFile
        val activeIdx = if (isCustom) -1 else look.getInt("scene", 0).coerceIn(0, 3)

        val thumbRow = row(Gravity.CENTER)
        for (i in 0..3) {
            val isSel = i == activeIdx
            val itemCol = col()
            val frame = FrameLayout(this).apply {
                background = pill("FF0D1627", 12, if (isSel) "FF68B8FF" else "26FFFFFF", if (isSel) 1.8f else 1f)
                setPadding(dp(2), dp(2), dp(2), dp(2))
                setOnClickListener { loadBuiltInScene(i, savePref = true) }
            }
            val imgWrap = FrameLayout(this).apply { roundedClip(this, 10) }
            val iv = ImageView(this).apply { scaleType = ImageView.ScaleType.CENTER_CROP }
            sceneThumbCache[i]?.let { iv.setImageBitmap(it) } ?: work({
                val opts = BitmapFactory.Options().apply { inSampleSize = 4 }
                assets.open("scenes/${sceneKeys[i]}.webp").use { BitmapFactory.decodeStream(it, null, opts) }
            }) { bmp ->
                sceneThumbCache[i] = bmp
                iv.setImageBitmap(bmp)
            }
            imgWrap.addView(iv, box(-1, -1))
            frame.addView(imgWrap, box(-1, -1))
            if (isSel) {
                val chk = Glyph(this, "check").apply {
                    tint = Color.WHITE
                    background = pill("FF4EA8FF", 12)
                    setPadding(dp(3), dp(3), dp(3), dp(3))
                }
                frame.addView(chk, box(18, 18, Gravity.TOP or Gravity.END).apply {
                    setMargins(0, dp(4), dp(4), 0)
                })
            }
            itemCol.addView(frame, LinearLayout.LayoutParams(-1, dp(80)))
            itemCol.addView(label(sceneTitles[i], 11, isSel, if (isSel) "FFFFFF" else "9EB2CE").apply {
                setPadding(0, dp(6), 0, 0)
            })
            thumbRow.addView(itemCol, LinearLayout.LayoutParams(0, -2, 1f).apply {
                if (i > 0) marginStart = dp(8)
            })
        }
        sceneCard.addView(thumbRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })

        // Album custom background button
        val pickRow = row(Gravity.CENTER).apply {
            background = dashedCard(if (isCustom) "CC1B3252" else "80111D30", 13, if (isCustom) "AA68B8FF" else "4068B8FF")
            setPadding(dp(12), dp(12), dp(12), dp(12))
            setOnClickListener {
                startActivityForResult(
                    Intent(Intent.ACTION_OPEN_DOCUMENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE),
                    REQ_PICK_SCENE,
                )
            }
        }
        pickRow.addView(Glyph(this, "image").apply { tint = color("88C7FF") }, LinearLayout.LayoutParams(dp(20), dp(20)).apply { marginEnd = dp(8) })
        pickRow.addView(label(if (isCustom) "更换相册自定义背景图（当前使用中）" else "+ 从相册导入自定义背景图", 13, true, "9ACBFF"))
        sceneCard.addView(pickRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        content.addView(sceneCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })

        // 3. Background visual effects: Blur + Brightness + Reset default (matching Screen 6)
        val fxCard = col(Gravity.START).apply {
            background = pill("D0131F33", 18, "20FFFFFF")
            setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        val fxHead = row(Gravity.CENTER_VERTICAL)
        fxHead.addView(label("背景视觉效果", 13, true, "DCE8F8").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        val blurValLabel = label("${ocean.blur}%", 12, true, "85C7FF")
        val lightValLabel = label("${ocean.light}%", 12, true, "F3C86A")
        lateinit var blurBar: SeekBar
        lateinit var lightBar: SeekBar

        val resetBtn = label("恢复默认", 12, true, "68B8FF").apply {
            setPadding(dp(8), dp(2), dp(2), dp(2))
            setOnClickListener {
                ocean.blur = DEFAULT_BLUR
                ocean.light = DEFAULT_LIGHT
                look.edit().putInt("blur", DEFAULT_BLUR).putInt("light", DEFAULT_LIGHT).apply()
                blurBar.progress = DEFAULT_BLUR
                lightBar.progress = DEFAULT_LIGHT - 15
                blurValLabel.text = "$DEFAULT_BLUR%"
                lightValLabel.text = "$DEFAULT_LIGHT%"
                updateBgPreview()
                showBanner("已恢复默认背景效果", 1200L)
            }
        }
        fxHead.addView(resetBtn, LinearLayout.LayoutParams(-2, -2))
        fxCard.addView(fxHead, LinearLayout.LayoutParams(-1, -2))

        // Blur slider
        val blurHead = row(Gravity.CENTER_VERTICAL)
        blurHead.addView(Glyph(this, "blur").apply { tint = color("85C7FF") }, LinearLayout.LayoutParams(dp(18), dp(18)).apply { marginEnd = dp(6) })
        blurHead.addView(label("背景模糊", 13, true, "E8F1FF").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        blurHead.addView(blurValLabel)
        fxCard.addView(blurHead, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })

        blurBar = styledSeekBar(100, ocean.blur, "68B8FF") { v, fromUser ->
            if (fromUser) {
                ocean.blur = v
                blurValLabel.text = "$v%"
                updateBgPreview()
            }
        }
        blurBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(s: SeekBar, v: Int, fromUser: Boolean) {
                if (fromUser) {
                    ocean.blur = v
                    blurValLabel.text = "$v%"
                    updateBgPreview()
                }
            }
            override fun onStartTrackingTouch(s: SeekBar) { settingsLayer.lockSwipe = true }
            override fun onStopTrackingTouch(s: SeekBar) {
                settingsLayer.lockSwipe = false
                look.edit().putInt("blur", s.progress).apply()
            }
        })
        fxCard.addView(blurBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(4) })

        val blurCaps = row(Gravity.CENTER_VERTICAL)
        blurCaps.addView(label("清晰原图", 11, false, "7B91B0").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        blurCaps.addView(label("柔焦虚化", 11, false, "7B91B0"))
        fxCard.addView(blurCaps, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(2) })

        // Brightness slider (15% .. 100%)
        val lightHead = row(Gravity.CENTER_VERTICAL)
        lightHead.addView(Glyph(this, "sun").apply { tint = color("F3C86A") }, LinearLayout.LayoutParams(dp(18), dp(18)).apply { marginEnd = dp(6) })
        lightHead.addView(label("背景亮暗", 13, true, "E8F1FF").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        lightHead.addView(lightValLabel)
        fxCard.addView(lightHead, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })

        lightBar = styledSeekBar(85, (ocean.light - 15).coerceIn(0, 85), "F3C86A") { _, _ -> }
        lightBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(s: SeekBar, v: Int, fromUser: Boolean) {
                if (fromUser) {
                    val real = v + 15
                    ocean.light = real
                    lightValLabel.text = "$real%"
                    updateBgPreview()
                }
            }
            override fun onStartTrackingTouch(s: SeekBar) { settingsLayer.lockSwipe = true }
            override fun onStopTrackingTouch(s: SeekBar) {
                settingsLayer.lockSwipe = false
                look.edit().putInt("light", s.progress + 15).apply()
            }
        })
        fxCard.addView(lightBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(4) })

        val lightCaps = row(Gravity.CENTER_VERTICAL)
        lightCaps.addView(label("深暗护眼", 11, false, "7B91B0").apply { gravity = Gravity.START }, LinearLayout.LayoutParams(0, -2, 1f))
        lightCaps.addView(label("明亮通透", 11, false, "7B91B0"))
        fxCard.addView(lightCaps, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(2) })

        content.addView(fxCard, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
    }

    private fun styledSwitch(checked: Boolean) = Switch(this).apply {
        isChecked = checked
        thumbTintList = ColorStateList.valueOf(Color.WHITE)
        trackTintList = ColorStateList(
            arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
            intArrayOf(color("FF2FD684"), color("FF28374E")),
        )
    }

    private fun styledSeekBar(maxVal: Int, value: Int, accentHex: String, onChange: (Int, Boolean) -> Unit) =
        SeekBar(this).apply {
            max = maxVal
            progress = value
            progressTintList = ColorStateList.valueOf(color("FF$accentHex"))
            thumbTintList = ColorStateList.valueOf(Color.WHITE)
            progressBackgroundTintList = ColorStateList.valueOf(color("FF2A3B56"))
            setPadding(dp(8), dp(6), dp(8), dp(6))
        }

    // ==================== FIRST-LAUNCH GESTURE SCRIM (Screen 7) ====================
    private fun showGuideOverlay() {
        dismissOverlay()
        val scrim = FrameLayout(this).apply {
            setBackgroundColor(color("CC07101E"))
            isClickable = true
            alpha = 0f
        }
        val boxCol = col().apply {
            gravity = Gravity.CENTER
            setPadding(dp(26), dp(40), dp(26), dp(36))
        }

        val topTag = label("手势小提示 · 仅首次显示", 12, true, "85C7FF").apply {
            background = pill("CC132642", 18, "5568B8FF")
            setPadding(dp(16), dp(7), dp(16), dp(7))
        }
        scrim.addView(topTag, box(-2, -2, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply { topMargin = dp(24) })

        fun hintCard(symbol: String, title: String, sub: String): LinearLayout {
            return col().apply {
                background = dashedCard("9E142238", 16, "66A9C9F2")
                setPadding(dp(14), dp(16), dp(14), dp(16))
                addView(label(symbol, 18, true, "DCEBFF"))
                addView(label(title, 15, true, "FFFFFF").apply { setPadding(0, dp(4), 0, dp(2)) })
                addView(label(sub, 12, false, "9CB4D4"))
            }
        }
        boxCol.addView(
            hintCard("↕", "舞台上下滑", "切换 Live2D 半身 / 全身"),
            LinearLayout.LayoutParams(dp(220), -2),
        )
        val pairRow = row()
        pairRow.addView(hintCard("→", "向右滑", "打开连接电脑"), LinearLayout.LayoutParams(0, -2, 1f))
        pairRow.addView(hintCard("←", "向左滑", "打开形象与背景"), LinearLayout.LayoutParams(0, -2, 1f).apply { marginStart = dp(12) })
        boxCol.addView(pairRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })
        scrim.addView(boxCol, box(-1, -1))

        val okBtn = label("我知道了", 15, true, "0F1E33").apply {
            background = pill("FFF7FBFF", 26, "44FFFFFF")
            setPadding(dp(36), dp(13), dp(36), dp(13))
            setOnClickListener {
                look.edit().putBoolean("guide", true).apply()
                dismissOverlay()
            }
        }
        scrim.addView(okBtn, box(-2, -2, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply { bottomMargin = dp(44) })

        overlayLayer.addView(scrim, box(-1, -1))
        activeOverlay = scrim
        activeOverlayKind = 1
        scrim.animate().alpha(1f).setDuration(240).start()
    }

    // ==================== IMPORT .LIVLIV OFFLINE PREVIEW (Screen 8) ====================
    private fun showImportPreviewOverlay(staged: Figure) {
        dismissOverlay()
        var saving = false
        var previewWhole = false
        val previewAvatar = Avatar(this, compact = true)

        val panel = col().apply {
            setBackgroundColor(color("FA0B1322"))
            isClickable = true
            setPadding(dp(18), dp(10), dp(18), dp(18))
            alpha = 0f
        }

        val header = FrameLayout(this)
        val backBtn = label("←  返回", 13, true, "DCE9FA").apply {
            background = pill("CC17243A", 18, "2CFFFFFF")
            setPadding(dp(14), dp(7), dp(14), dp(7))
            setOnClickListener { dismissOverlay() }
        }
        val verifyTag = label("校验中...", 12, true, "F0B85A").apply {
            background = pill("CC2E2818", 16, "55F0B85A")
            setPadding(dp(12), dp(6), dp(12), dp(6))
        }
        header.addView(backBtn, box(-2, -2, Gravity.START or Gravity.CENTER_VERTICAL))
        header.addView(label("导入预览", 17, true, "F4F8FF"), box(-2, -2, Gravity.CENTER))
        header.addView(verifyTag, box(-2, -2, Gravity.END or Gravity.CENTER_VERTICAL))
        panel.addView(header, LinearLayout.LayoutParams(-1, dp(44)))

        val stageCard = FrameLayout(this).apply {
            background = pill("FF111A2B", 20, "2CFFFFFF")
            roundedClip(this, 20)
        }
        stageCard.addView(CheckeredView(this), box(-1, -1))
        stageCard.addView(previewAvatar, box(-1, -1))
        panel.addView(stageCard, LinearLayout.LayoutParams(-1, 0, 1f).apply { topMargin = dp(12) })

        // Bust / Full preview switch
        val segRow = row().apply {
            background = pill("FF131F33", 14, "22FFFFFF")
            setPadding(dp(3), dp(3), dp(3), dp(3))
        }
        val bustBtn = label("半身构图", 13, true, "F4F9FF").apply { background = pill("FF223756", 11, "4468B8FF") }
        val fullBtn = label("全身构图", 13, true, "879DBB")
        fun syncPreviewSeg() {
            bustBtn.background = if (!previewWhole) pill("FF223756", 11, "4468B8FF") else null
            bustBtn.setTextColor(color(if (!previewWhole) "F4F9FF" else "879DBB"))
            fullBtn.background = if (previewWhole) pill("FF223756", 11, "4468B8FF") else null
            fullBtn.setTextColor(color(if (previewWhole) "F4F9FF" else "879DBB"))
        }
        bustBtn.setOnClickListener { previewWhole = false; syncPreviewSeg(); previewAvatar.fit(false, false, animate = true) }
        fullBtn.setOnClickListener { previewWhole = true; syncPreviewSeg(); previewAvatar.fit(true, false, animate = true) }
        segRow.addView(bustBtn, LinearLayout.LayoutParams(dp(106), dp(34)))
        segRow.addView(fullBtn, LinearLayout.LayoutParams(dp(106), dp(34)))
        panel.addView(segRow, LinearLayout.LayoutParams(-2, dp(40)).apply { topMargin = dp(14) })

        val mb = String.format("%.2f MB", staged.size / (1024f * 1024f))
        val metaLine = label("${staged.title}.livliv · $mb · 正在加载 WebGL2", 12, false, "8EA4C4")
        panel.addView(metaLine, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(10) })

        val actionRow = row()
        val cancelBtn = label("取消", 15, true, "DCE8F8").apply {
            background = pill("FF182438", 16, "28FFFFFF")
            setOnClickListener { dismissOverlay() }
        }
        val saveBtn = label("保存并使用", 15, true, "072415").apply {
            background = pill("FF2BD482", 16, "44FFFFFF")
            isEnabled = false
            alpha = 0.45f
            setOnClickListener {
                saving = true
                isEnabled = false
                work({ library.save(staged) }) { saved ->
                    figures = figures.filterNot { it.id == saved.id } + saved
                    dismissOverlay()
                    select(saved)
                    animateToPage(0)
                }
            }
        }
        actionRow.addView(cancelBtn, LinearLayout.LayoutParams(0, dp(50), 0.72f))
        actionRow.addView(saveBtn, LinearLayout.LayoutParams(0, dp(50), 1.3f).apply { marginStart = dp(12) })
        panel.addView(actionRow, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })

        panel.setTag(Runnable {
            previewAvatar.close()
            if (!saving) pool.execute { staged.discard() }
        })

        overlayLayer.addView(panel, box(-1, -1))
        activeOverlay = panel
        activeOverlayKind = 2
        panel.animate().alpha(1f).setDuration(220).start()

        previewAvatar.show(staged, false, false) { ok ->
            if (activeOverlay !== panel) return@show
            if (ok) {
                verifyTag.text = "校验通过"
                verifyTag.setTextColor(color("6BF5B5"))
                verifyTag.background = pill("CC133326", 16, "5539D98A")
                metaLine.text = "${staged.title}.livliv · $mb · WebGL2 正常"
                saveBtn.isEnabled = true
                saveBtn.alpha = 1f
            } else {
                verifyTag.text = "校验失败"
                verifyTag.setTextColor(color("FF9E9A"))
                verifyTag.background = pill("CC3A1B20", 16, "55EF4D46")
                metaLine.text = "模型无法播放，请更换 LivLiv v4 模型包"
            }
        }
    }

    private fun dismissOverlay() {
        val v = activeOverlay ?: return
        activeOverlay = null
        activeOverlayKind = 0
        (v.tag as? Runnable)?.run()
        v.animate().alpha(0f).setDuration(180).withEndAction {
            overlayLayer.removeView(v)
        }.start()
    }

    private fun removeFigure(f: Figure) {
        AlertDialog.Builder(this)
            .setTitle("删除形象")
            .setMessage("确定删除「${f.title}」？内置形象后续仍可恢复。")
            .setNegativeButton("取消", null)
            .setPositiveButton("删除") { _, _ ->
                work({ check(library.delete(f)); library.list() }) { list ->
                    figures = list
                    if (avatar.current?.id == f.id) {
                        avatar.close()
                        look.edit().remove("current").apply()
                        list.firstOrNull()?.let { select(it, announce = false) }
                    }
                    if (currentPage == 1) prepareSettingsPage(settingsBgTab)
                    showBanner("已删除 ${f.title}", 1300L)
                }
            }
            .show()
    }

    private fun saveCustomSceneFromUri(uri: Uri) {
        work({
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
                ?: throw ModelError("无法读取所选图片")
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) throw ModelError("不支持的图片格式")
            var sample = 1
            while (maxOf(bounds.outWidth, bounds.outHeight) / sample > 2048) sample *= 2
            val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
            val bmp = contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, decodeOpts) }
                ?: throw ModelError("图片解码失败")
            val tmp = File(noBackupFilesDir, "custom_scene.tmp")
            FileOutputStream(tmp).use { out ->
                bmp.compress(Bitmap.CompressFormat.JPEG, 90, out)
            }
            if (!tmp.renameTo(customSceneFile)) {
                tmp.copyTo(customSceneFile, overwrite = true)
                tmp.delete()
            }
            bmp
        }) { bmp ->
            currentSceneBitmap = bmp
            ocean.scene = bmp
            look.edit().putBoolean("scene_custom", true).apply()
            updateBgPreview()
            if (currentPage == 1 && settingsBgTab) prepareSettingsPage(true)
            showBanner("已应用自定义背景图", 1400L)
        }
    }

    @Deprecated("For older Android")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        super.onActivityResult(code, result, data)
        if (result != RESULT_OK) return
        val uri = data?.data ?: return
        when (code) {
            REQ_IMPORT_MODEL -> work({ library.stage(uri) }) { f ->
                if (!f.temporary) {
                    select(f)
                    animateToPage(0)
                } else {
                    showImportPreviewOverlay(f)
                }
            }
            REQ_PICK_SCENE -> saveCustomSceneFromUri(uri)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        val granted = results.firstOrNull() == PackageManager.PERMISSION_GRANTED
        if (requestCode == REQ_AUDIO) note(if (granted) "已授权麦克风，请重新操作" else "请允许使用麦克风权限", warn = !granted)
        if (requestCode == REQ_LAN) {
            val fn = pending
            pending = null
            if (granted && active) fn?.invoke() else note("需要本地网络权限才能连接电脑", warn = true)
        }
    }

    private fun back() {
        when {
            activeOverlayKind == 1 -> {
                look.edit().putBoolean("guide", true).apply()
                dismissOverlay()
            }
            activeOverlay != null -> dismissOverlay()
            currentPage != 0 -> animateToPage(0)
            else -> moveTaskToBack(true)
        }
    }

    @Deprecated("For older Android")
    override fun onBackPressed() = back()

    override fun onStart() {
        super.onStart()
        active = true
        avatar.resume()
    }

    override fun onStop() {
        active = false
        held = false
        slideCancelled = false
        showPttHoldingUi(false, false)
        client.disconnect()
        avatar.pause()
        super.onStop()
    }

    override fun onDestroy() {
        pageAnim?.cancel()
        uiHandler.removeCallbacksAndMessages(null)
        dismissOverlay()
        client.destroy()
        avatar.close()
        pool.shutdown()
        super.onDestroy()
    }

    /** Lightweight container allowing natural finger-following horizontal swipe back to Main Stage without blocking SeekBars or vertical ScrollViews. */
    private inner class SwipeBackHost(
        ctx: Context,
        private val swipeLeftToClose: Boolean,
        private val onClose: () -> Unit,
    ) : FrameLayout(ctx) {
        var lockSwipe = false
        private val slop = ViewConfiguration.get(ctx).scaledTouchSlop.toFloat()
        private var startX = 0f
        private var startY = 0f
        private var dragging = false
        private var vt: VelocityTracker? = null

        override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
            if (lockSwipe) return false
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    startX = ev.rawX
                    startY = ev.rawY
                    dragging = false
                    vt?.recycle()
                    vt = VelocityTracker.obtain().apply { addMovement(ev) }
                }
                MotionEvent.ACTION_MOVE -> {
                    vt?.addMovement(ev)
                    val dx = ev.rawX - startX
                    val dy = ev.rawY - startY
                    val matchesDir = if (swipeLeftToClose) dx < -slop else dx > slop
                    if (matchesDir && abs(dx) > abs(dy) * 1.35f) {
                        dragging = true
                        hideKeyboard()
                        return true
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    vt?.recycle()
                    vt = null
                    dragging = false
                }
            }
            return false
        }

        override fun onTouchEvent(ev: MotionEvent): Boolean {
            if (!dragging) return super.onTouchEvent(ev)
            vt?.addMovement(ev)
            val w = root.width.coerceAtLeast(1).toFloat()
            val dx = ev.rawX - startX
            when (ev.actionMasked) {
                MotionEvent.ACTION_MOVE -> {
                    if (swipeLeftToClose) {
                        val p = (-dx / w).coerceIn(0f, 1f)
                        applyHorizontalProgress(-1f + p)
                    } else {
                        val p = (dx / w).coerceIn(0f, 1f)
                        applyHorizontalProgress(1f - p)
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    vt?.computeCurrentVelocity(1000)
                    val vx = vt?.xVelocity ?: 0f
                    vt?.recycle()
                    vt = null
                    dragging = false
                    val close = if (swipeLeftToClose) {
                        -dx > w * 0.22f || vx < -dp(420)
                    } else {
                        dx > w * 0.22f || vx > dp(420)
                    }
                    if (close) onClose() else animateToPage(if (swipeLeftToClose) -1 else 1)
                }
            }
            return true
        }
    }
}
