package cn.whaletalk.passport

import android.content.Context
import android.graphics.*
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageView
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

internal fun Context.dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()
internal fun Context.dpf(value: Float) = value * resources.displayMetrics.density
internal fun color(value: String) = Color.parseColor("#$value")

internal fun Context.pill(fill: String, r: Int = 60, edge: String = "00FFFFFF", strokeDp: Float = 1f) =
    GradientDrawable().apply {
        setColor(color(fill))
        cornerRadius = dpf(r.toFloat())
        if (strokeDp > 0f && !edge.startsWith("00")) {
            setStroke(maxOf(1, dpf(strokeDp).toInt()), color(edge))
        }
    }

internal fun Context.dashedCard(fill: String, r: Int = 16, edge: String = "44FFFFFF") =
    GradientDrawable().apply {
        setColor(color(fill))
        cornerRadius = dpf(r.toFloat())
        setStroke(maxOf(1, dpf(1f).toInt()), color(edge), dpf(5f), dpf(4f))
    }

internal fun Context.applySceneBlur(image: ImageView, source: Bitmap?, blurPercent: Int) {
    val pct = blurPercent.coerceIn(0, 100)
    if (source == null) {
        image.setImageDrawable(null)
        if (Build.VERSION.SDK_INT >= 31) image.setRenderEffect(null)
        return
    }
    if (Build.VERSION.SDK_INT >= 31) {
        image.setImageBitmap(source)
        if (pct <= 0) {
            image.setRenderEffect(null)
            image.scaleX = 1f
            image.scaleY = 1f
        } else {
            val radius = dpf(pct * 0.26f).coerceAtLeast(1f)
            image.setRenderEffect(RenderEffect.createBlurEffect(radius, radius, Shader.TileMode.CLAMP))
            // Slight overscan hides clamped blur edge fringe cleanly.
            val overscan = 1f + pct * 0.0014f
            image.scaleX = overscan
            image.scaleY = overscan
        }
    } else {
        image.scaleX = 1f
        image.scaleY = 1f
        image.setImageBitmap(if (pct <= 0) source else fastSoftBlur(source, pct))
    }
}

private fun fastSoftBlur(src: Bitmap, pct: Int): Bitmap {
    val scale = (0.28f - pct * 0.002f).coerceIn(0.06f, 0.26f)
    val w = maxOf(8, (src.width * scale).toInt())
    val h = maxOf(8, (src.height * scale).toInt())
    val small = Bitmap.createScaledBitmap(src, w, h, true)
    val passes = (pct / 28).coerceIn(1, 3)
    var cur = small
    repeat(passes) {
        val next = boxBlurPass(cur, 2)
        if (cur !== small) cur.recycle()
        cur = next
    }
    return cur
}

private fun boxBlurPass(src: Bitmap, r: Int): Bitmap {
    val w = src.width
    val h = src.height
    val pix = IntArray(w * h)
    val tmp = IntArray(w * h)
    src.getPixels(pix, 0, w, 0, 0, w, h)
    val div = r * 2 + 1
    for (y in 0 until h) {
        val row = y * w
        for (x in 0 until w) {
            var rr = 0; var gg = 0; var bb = 0
            for (k in -r..r) {
                val c = pix[row + (x + k).coerceIn(0, w - 1)]
                rr += (c shr 16) and 255
                gg += (c shr 8) and 255
                bb += c and 255
            }
            tmp[row + x] = (0xFF shl 24) or ((rr / div) shl 16) or ((gg / div) shl 8) or (bb / div)
        }
    }
    for (x in 0 until w) {
        for (y in 0 until h) {
            var rr = 0; var gg = 0; var bb = 0
            for (k in -r..r) {
                val c = tmp[(y + k).coerceIn(0, h - 1) * w + x]
                rr += (c shr 16) and 255
                gg += (c shr 8) and 255
                bb += c and 255
            }
            pix[y * w + x] = (0xFF shl 24) or ((rr / div) shl 16) or ((gg / div) shl 8) or (bb / div)
        }
    }
    return Bitmap.createBitmap(pix, w, h, Bitmap.Config.ARGB_8888)
}

internal class Ocean(ctx: Context) : FrameLayout(ctx) {
    private val backdrop = ImageView(ctx).apply {
        scaleType = ImageView.ScaleType.CENTER_CROP
    }
    private val atmosphere = AtmosphereView(ctx)

    var scene: Bitmap? = null
        set(value) {
            field = value
            context.applySceneBlur(backdrop, value, blur)
            atmosphere.invalidate()
        }
    var blur = 0
        set(value) {
            val next = value.coerceIn(0, 100)
            if (field == next) return
            field = next
            context.applySceneBlur(backdrop, scene, next)
        }
    var light = 76
        set(value) {
            val next = value.coerceIn(15, 100)
            if (field == next) return
            field = next
            atmosphere.light = next
            atmosphere.invalidate()
        }
    var phase = "offline"
        set(value) {
            if (field == value) return
            field = value
            atmosphere.phase = value
            atmosphere.invalidate()
        }
    var energy = 0f
        set(value) {
            val next = value.coerceIn(0f, 1f)
            if (abs(field - next) < 0.015f) return
            field = next
            atmosphere.energy = next
            atmosphere.invalidate()
        }
    var cancelHighlight = false
        set(value) {
            if (field == value) return
            field = value
            atmosphere.cancelHighlight = value
            atmosphere.invalidate()
        }

    init {
        setBackgroundColor(color("0B1322"))
        clipChildren = true
        addView(backdrop, LayoutParams(-1, -1))
        addView(atmosphere, LayoutParams(-1, -1))
    }

    private class AtmosphereView(ctx: Context) : View(ctx) {
        var light = 76
        var phase = "offline"
        var energy = 0f
        var cancelHighlight = false
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }

        override fun onDraw(canvas: Canvas) {
            val w = width.toFloat()
            val h = height.toFloat()
            if (w <= 0f || h <= 0f) return

            // 1. Brightness / Eye-care dimming layer
            if (light < 82) {
                val dim = ((82 - light) / 82f * 0.72f).coerceIn(0f, 0.74f)
                canvas.drawColor(Color.argb((dim * 255).toInt(), 5, 11, 22))
            } else if (light > 82) {
                val lift = ((light - 82) / 18f * 0.14f).coerceIn(0f, 0.16f)
                canvas.drawColor(Color.argb((lift * 255).toInt(), 215, 232, 255))
            }

            // 2. Top & bottom stage vignettes so the character melts seamlessly into dock
            paint.shader = LinearGradient(
                0f, 0f, 0f, h,
                intArrayOf(color("8A06101E"), color("1406101E"), 0, color("68060E1C"), color("D8060D1A"), color("F2050B16")),
                floatArrayOf(0f, 0.15f, 0.36f, 0.68f, 0.84f, 1f),
                Shader.TileMode.CLAMP,
            )
            canvas.drawRect(0f, 0f, w, h, paint)

            // 3. Top ambient state wash (emerald glow during listening, coral hint when sliding to cancel)
            val topWash = when {
                cancelHighlight -> color("48EF4D46")
                phase == "capture" -> color("4439D98A")
                phase == "playing" -> color("2E68B8FF")
                phase == "waiting" -> color("2AF0B85A")
                else -> 0
            }
            if (topWash != 0) {
                paint.shader = RadialGradient(w * 0.5f, 0f, w * 0.95f, topWash, 0, Shader.TileMode.CLAMP)
                canvas.drawRect(0f, 0f, w, h * 0.48f, paint)
            }

            // 4. Central stage aura aligned behind the avatar's upper body
            val cx = w * 0.5f
            val cy = h * 0.415f
            val baseColor = when {
                cancelHighlight -> 0xEF4D46
                phase == "capture" -> 0x39D98A
                phase == "playing" -> 0x68B8FF
                phase == "waiting" -> 0x7AB6FF
                else -> 0x6EAEF7
            }
            val glowAlpha = ((0.22f + energy * 0.18f) * 255).toInt().coerceIn(28, 125)
            val midAlpha = (glowAlpha * 0.42f).toInt()
            val radius = w * (0.48f + energy * 0.08f)
            paint.shader = RadialGradient(
                cx, cy, radius,
                intArrayOf((glowAlpha shl 24) or baseColor, (midAlpha shl 24) or baseColor, 0),
                floatArrayOf(0f, 0.52f, 1f),
                Shader.TileMode.CLAMP,
            )
            canvas.drawCircle(cx, cy, radius, paint)
            paint.shader = null

            // 5. Delicate concentric stage rings (softly masked toward the bottom)
            val d = resources.displayMetrics.density
            ring.strokeWidth = d * 0.9f
            val innerAlpha = ((0.18f + energy * 0.24f) * 255).toInt().coerceIn(24, 118)
            val outerAlpha = ((0.10f + energy * 0.14f) * 255).toInt().coerceIn(14, 72)
            ring.shader = LinearGradient(
                cx, cy - w * 0.42f, cx, cy + w * 0.42f,
                intArrayOf((innerAlpha shl 24) or baseColor, (innerAlpha shl 24) or baseColor, 0),
                floatArrayOf(0f, 0.62f, 0.96f),
                Shader.TileMode.CLAMP,
            )
            canvas.drawCircle(cx, cy, w * (0.335f + energy * 0.025f), ring)
            ring.shader = LinearGradient(
                cx, cy - w * 0.46f, cx, cy + w * 0.46f,
                intArrayOf((outerAlpha shl 24) or baseColor, (outerAlpha shl 24) or baseColor, 0),
                floatArrayOf(0f, 0.58f, 0.92f),
                Shader.TileMode.CLAMP,
            )
            canvas.drawCircle(cx, cy, w * (0.405f + energy * 0.035f), ring)
            ring.shader = null
        }
    }
}

internal class PageDots(ctx: Context) : View(ctx) {
    /** -1f = left (Connect), 0f = center (Stage), +1f = right (Settings) */
    var position = 0f
        set(value) {
            field = value.coerceIn(-1f, 1f)
            invalidate()
        }
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

    override fun onDraw(canvas: Canvas) {
        val d = resources.displayMetrics.density
        val h = d * 5f
        val gap = d * 8f
        val baseW = d * 5f
        val activeW = d * 16f
        val weights = floatArrayOf(
            (1f - abs(position + 1f)).coerceIn(0f, 1f),
            (1f - abs(position)).coerceIn(0f, 1f),
            (1f - abs(position - 1f)).coerceIn(0f, 1f),
        )
        val widths = FloatArray(3) { baseW + (activeW - baseW) * weights[it] }
        val totalW = widths[0] + widths[1] + widths[2] + gap * 2f
        var x = (width - totalW) / 2f
        val cy = height / 2f
        for (i in 0..2) {
            val alpha = (76 + 175 * weights[i]).toInt().coerceIn(70, 255)
            paint.color = Color.argb(alpha, 232, 243, 255)
            canvas.drawRoundRect(x, cy - h / 2f, x + widths[i], cy + h / 2f, h / 2f, h / 2f, paint)
            x += widths[i] + gap
        }
    }
}

internal class CheckeredView(ctx: Context) : View(ctx) {
    private val dark = Paint().apply { color = color("FF121A2A") }
    private val light = Paint().apply { color = color("FF192438") }
    override fun onDraw(canvas: Canvas) {
        val cell = context.dp(14).coerceAtLeast(8)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), dark)
        var y = 0
        var row = 0
        while (y < height) {
            var x = if (row % 2 == 0) 0 else cell
            while (x < width) {
                canvas.drawRect(x.toFloat(), y.toFloat(), (x + cell).toFloat(), (y + cell).toFloat(), light)
                x += cell * 2
            }
            y += cell
            row++
        }
    }
}

internal class Glyph(ctx: Context, var icon: String) : View(ctx) {
    var tint = Color.WHITE
    var pulse = 0f
        set(value) {
            field = value.coerceIn(0f, 1f)
            if (icon == "wave") invalidate()
        }

    override fun onDraw(c: Canvas) {
        val scale = minOf(width, height) / 48f
        val p = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = tint
            style = Paint.Style.STROKE
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
            strokeWidth = 2.0f
        }
        c.save()
        c.translate(width / 2f, height / 2f)
        c.scale(scale, scale)
        when (icon) {
            "mic", "mute" -> {
                c.drawRoundRect(-3.8f, -10.5f, 3.8f, 2.5f, 3.8f, 3.8f, p)
                c.drawArc(-7.4f, -6.5f, 7.4f, 7.2f, 0f, 180f, false, p)
                c.drawLine(0f, 7.2f, 0f, 11f, p)
                c.drawLine(-3.6f, 11f, 3.6f, 11f, p)
                if (icon == "mute") {
                    p.strokeWidth = 2.2f
                    c.drawLine(-9.5f, -9.5f, 9.5f, 9.5f, p)
                }
            }
            "stop" -> {
                p.style = Paint.Style.FILL
                c.drawRoundRect(-6.8f, -6.8f, 6.8f, 6.8f, 2.4f, 2.4f, p)
            }
            "gear" -> {
                c.drawCircle(0f, 0f, 3.3f, p)
                c.drawCircle(0f, 0f, 7.6f, p)
                repeat(8) {
                    c.drawLine(0f, -7.8f, 0f, -10.4f, p)
                    c.rotate(45f)
                }
            }
            "link" -> {
                c.rotate(-45f)
                c.drawRoundRect(-11.2f, -4.1f, -1.6f, 4.1f, 4.1f, 4.1f, p)
                c.drawRoundRect(1.6f, -4.1f, 11.2f, 4.1f, 4.1f, 4.1f, p)
                c.drawLine(-5.2f, 0f, 5.2f, 0f, p)
            }
            "wave" -> {
                val heights = floatArrayOf(4.2f, 7.8f, 10.6f, 7.8f, 4.2f)
                for (i in 0..4) {
                    val boost = if (pulse > 0.02f) 1f + pulse * (0.45f - abs(i - 2) * 0.1f) else 1f
                    val a = (heights[i] * boost).coerceAtMost(12f)
                    val x = (i - 2) * 4.1f
                    c.drawLine(x, -a, x, a, p)
                }
            }
            "close" -> {
                p.strokeWidth = 2.6f
                c.drawLine(-6f, -6f, 6f, 6f, p)
                c.drawLine(6f, -6f, -6f, 6f, p)
            }
            "check" -> {
                p.strokeWidth = 2.8f
                c.drawLine(-6.5f, 0.5f, -1.5f, 5.5f, p)
                c.drawLine(-1.5f, 5.5f, 7.5f, -5.5f, p)
            }
            "copy" -> {
                c.drawRoundRect(-3.5f, -6.5f, 7.5f, 4.5f, 2f, 2f, p)
                val path = Path().apply {
                    moveTo(-3.5f, -2.5f); lineTo(-7.5f, -2.5f); lineTo(-7.5f, 8.5f); lineTo(3.5f, 8.5f); lineTo(3.5f, 4.5f)
                }
                c.drawPath(path, p)
            }
            "blur" -> {
                val path = Path().apply {
                    moveTo(0f, -10f)
                    cubicTo(7f, -2f, 8.5f, 3.5f, 6.2f, 7.5f)
                    cubicTo(4f, 10.5f, -4f, 10.5f, -6.2f, 7.5f)
                    cubicTo(-8.5f, 3.5f, -7f, -2f, 0f, -10f)
                    close()
                }
                c.drawPath(path, p)
            }
            "sun" -> {
                c.drawCircle(0f, 0f, 4.6f, p)
                repeat(8) {
                    val rad = Math.toRadians(it * 45.0)
                    c.drawLine(
                        (cos(rad) * 7.5).toFloat(), (sin(rad) * 7.5).toFloat(),
                        (cos(rad) * 10.6).toFloat(), (sin(rad) * 10.6).toFloat(), p
                    )
                }
            }
            "image" -> {
                c.drawRoundRect(-10f, -8f, 10f, 8f, 2.5f, 2.5f, p)
                c.drawCircle(-4.5f, -2.5f, 1.8f, p)
                val path = Path().apply {
                    moveTo(-9f, 5.5f); lineTo(-3f, 0.5f); lineTo(1.5f, 4f); lineTo(5f, 1f); lineTo(9f, 5.5f)
                }
                c.drawPath(path, p)
            }
            "hang" -> {
                // Classic arched downward hangup handset
                p.style = Paint.Style.FILL
                val path = Path().apply {
                    moveTo(-12.5f, 1.5f)
                    quadTo(0f, -9.5f, 12.5f, 1.5f)
                    quadTo(13.5f, 3.2f, 11.4f, 4.8f)
                    lineTo(7.4f, 4.8f)
                    quadTo(6.2f, 4.8f, 5.6f, 2.8f)
                    quadTo(4.8f, 0.4f, 0f, 0.4f)
                    quadTo(-4.8f, 0.4f, -5.6f, 2.8f)
                    quadTo(-6.2f, 4.8f, -7.4f, 4.8f)
                    lineTo(-11.4f, 4.8f)
                    quadTo(-13.5f, 3.2f, -12.5f, 1.5f)
                    close()
                }
                c.drawPath(path, p)
            }
            else -> {
                // Phone handset outline (for "切通话")
                val path = Path().apply {
                    moveTo(-8.5f, -8.5f); lineTo(-4.8f, -8.5f); lineTo(-3f, -3.5f); lineTo(-5.2f, -1.6f)
                    quadTo(-3.2f, 2.6f, 1.6f, 5.2f); lineTo(3.5f, 3f); lineTo(8.5f, 4.8f); lineTo(8.5f, 8.5f)
                    cubicTo(-0.5f, 11.2f, -11.2f, 0.5f, -8.5f, -8.5f); close()
                }
                c.drawPath(path, p)
            }
        }
        c.restore()
    }
}
