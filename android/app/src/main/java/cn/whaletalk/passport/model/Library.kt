package cn.whaletalk.passport.model

import android.app.ActivityManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject
import java.io.*
import java.security.MessageDigest
import java.util.zip.CRC32
import java.util.zip.ZipFile

internal val builtins = listOf("鲸鱼娘", "Claude", "GPT龙娘", "哈基米", "豆包", "梦见月")
internal data class Figure(
    val id: String,
    val title: String,
    val folder: File,
    val files: Set<String>,
    val thumbnail: Bitmap?,
    val credits: String,
    val size: Long,
    val order: Int,
) {
    val temporary get() = folder.name.startsWith(".incoming-")
    fun discard() { if (temporary) folder.deleteRecursively() }
}

internal class ModelError(message: String) : IOException(message)

/** All ZIP work runs on a single background executor. No archive path is used as an absolute path. */
internal class Library(private val ctx: Context) {
    private val prefs = ctx.getSharedPreferences("appearance", 0)
    private val root = File(ctx.noBackupFilesDir, "motion").apply { mkdirs() }
    private val idPattern = Regex("[0-9a-f]{64}")
    private val imageType = Regex("(?i).+\\.(png|webp|jpg|jpeg)")
    private val maxPixels = if (ctx.getSystemService(ActivityManager::class.java).memoryClass < 256) 24_000_000L else 48_000_000L

    fun init(): List<Figure> {
        root.listFiles()?.filter { it.name.startsWith(".incoming-") || it.name.endsWith(".part") }
            ?.forEach { it.deleteRecursively() }
        if (!prefs.getBoolean("seeded", false)) {
            restore()
            prefs.edit().putBoolean("seeded", true).commit()
        }
        // Migrate packages from the first pilot without discarding originals on failure.
        val old = File(ctx.noBackupFilesDir, "avatars")
        old.listFiles()?.filter { it.isFile && it.extension == "livliv" && idPattern.matches(it.nameWithoutExtension) }
            ?.forEach { file ->
                runCatching {
                    val label = prefs.getString(file.name, null) ?: "Live2D"
                    val saved = save(read(file.inputStream(), label))
                    if (prefs.getString("selected", null) == file.name) {
                        prefs.edit().putString("current", saved.id)
                            .putBoolean("full." + saved.id, prefs.getBoolean("whole", false)).commit()
                    }
                    file.delete()
                }
            }
        return list()
    }

    fun list(): List<Figure> = root.listFiles().orEmpty().filter { it.isDirectory && idPattern.matches(it.name) }
        .mapNotNull { runCatching { describe(it, it.name) }.getOrNull() }
        .sortedWith(compareBy<Figure> { it.order }.thenBy { it.folder.lastModified() }.thenBy { it.title })

    fun restore() {
        for ((index, title) in builtins.withIndex()) {
            val previous = prefs.getString("builtin.$index", null)
            if (previous != null && idPattern.matches(previous) && File(root, "$previous/.info").isFile) continue
            val figure = read(ctx.assets.open("models/$title.livliv"), title, index)
            val saved = save(figure)
            prefs.edit().putString("builtin.$index", saved.id).apply()
        }
    }
    fun stage(uri: Uri): Figure {
        if (uri.scheme != "content") throw ModelError("请从系统文件选择器导入模型")
        val cr = ctx.contentResolver
        val name = cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }.orEmpty()
        if (!name.endsWith(".livliv", true)) throw ModelError("请选择 .livliv 文件")
        return read(cr.openInputStream(uri) ?: throw ModelError("无法读取文件"), name.dropLast(7))
    }
    fun save(figure: Figure): Figure {
        if (!figure.temporary) return figure
        val final = File(root, figure.id)
        if (final.exists()) {
            figure.discard()
            return describe(final, figure.id)
        }
        if (!figure.folder.renameTo(final)) throw ModelError("空间不足，无法保存模型")
        return figure.copy(folder = final)
    }
    fun delete(figure: Figure): Boolean {
        require(figure.folder.parentFile == root && idPattern.matches(figure.folder.name))
        val trash = File(root, ".incoming-delete-" + figure.id)
        if (!figure.folder.renameTo(trash)) return false
        trash.deleteRecursively()
        return true
    }

    private fun read(stream: InputStream, rawName: String, order: Int = 100): Figure {
        val title = rawName.replace(Regex("[\\p{Cntrl}/\\\\]"), "").trim().take(42).ifEmpty { "Live2D" }
        val digest = MessageDigest.getInstance("SHA-256")
        var total = 0L
        val part = try { File.createTempFile("bundle-", ".part", root) }
            catch (e: IOException) { stream.close(); throw e }
        try {
            stream.buffered().use { input ->
                part.outputStream().buffered().use { out ->
                    val buffer = ByteArray(65536)
                    while (true) {
                        val n = input.read(buffer)
                        if (n == -1) break
                        total += n
                        if (total > 256L * 1024 * 1024) throw ModelError("模型包超过 256 MiB")
                        digest.update(buffer, 0, n)
                        out.write(buffer, 0, n)
                    }
                }
            }
            val id = digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
            val existing = File(root, id)
            if (File(existing, ".info").isFile) return describe(existing, id)
            val temp = File(root, ".incoming-$id")
            if (!temp.mkdir()) throw ModelError("无法创建临时目录，请检查可用空间")
            try {
                ZipFile(part).use { unpack(it, temp) }
                val names = list().map { it.title }.toSet()
                var unique = title
                var suffix = 2
                while (unique in names && order == 100) unique = "$title (${suffix++})"
                File(temp, ".info").writeText(JSONObject().put("title", unique).put("size", total).put("order", order).toString())
                return describe(temp, id)
            } catch (t: Throwable) {
                temp.deleteRecursively()
                throw t
            }
        } finally { part.delete() }
    }

    private fun validName(path: String) = path.length in 1..320 &&
        path.none { it < ' ' || it in "\\:%?#" } &&
        path.split('/').all { it.isNotEmpty() && it != "." && it != ".." && it.length <= 160 }

    private fun unpack(zip: ZipFile, dest: File) {
        if (zip.size() !in 2..2048) throw ModelError("模型包文件数量异常")
        val entries = zip.entries().asSequence().toList()
        val names = HashSet<String>()
        var declared = 0L
        for (entry in entries) {
            val path = if (entry.isDirectory) entry.name.removeSuffix("/") else entry.name
            require(validName(path) && names.add(path) && entry.method in listOf(0, 8))
            require(entry.size in 0L..67108864L)
            declared += entry.size
            if (declared > 320L * 1024 * 1024) throw ModelError("解包后超过 320 MiB")
        }
        val manifests = entries.filter { it.name == "model.json" ||
            (it.name.endsWith("/model.json") && it.name.count { c -> c == '/' } == 1 && !it.name.startsWith("__MACOSX/")) }
        if (manifests.size != 1) throw ModelError("需要唯一的 model.json 文件")
        val prefix = manifests.single().name.removeSuffix("model.json")
        if (dest.usableSpace < declared + 12L * 1024 * 1024) throw ModelError("可用存储空间不足")
        var pixels = 0L
        var actual = 0L
        val buffer = ByteArray(65536)
        for (entry in entries) {
            if (entry.isDirectory || !entry.name.startsWith(prefix)) continue
            val path = entry.name.substring(prefix.length)
            val image = imageType.matches(path)
            if (!image && !path.endsWith(".json")) continue
            if (path.startsWith("source/")) continue
            if (path == "model.json") require(entry.size in 2..8388608L)
            val file = File(dest, path)
            require(file.canonicalPath.startsWith(dest.canonicalPath + File.separator))
            file.parentFile?.mkdirs()
            var count = 0L
            val crc = CRC32()
            zip.getInputStream(entry).buffered().use { input ->
                file.outputStream().buffered().use { output ->
                    while (true) {
                        val n = input.read(buffer)
                        if (n == -1) break
                        count += n
                        actual += n
                        require(count <= entry.size && actual <= 320L * 1024 * 1024)
                        crc.update(buffer, 0, n)
                        output.write(buffer, 0, n)
                    }
                }
            }
            require(count == entry.size && crc.value == entry.crc)
            if (image) {
                val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeFile(file.path, b)
                if (b.outWidth !in 1..8192 || b.outHeight !in 1..8192) throw ModelError("贴图损坏或尺寸超过 8192")
                pixels += b.outWidth.toLong() * b.outHeight
                if (pixels > maxPixels) throw ModelError("模型贴图占用过大，请选择更轻量的模型")
            }
        }
    }

    private fun describe(dir: File, id: String): Figure {
        val info = JSONObject(File(dir, ".info").readText())
        val json = JSONObject(File(dir, "model.json").readText())
        if (json.optString("format") != "livliv-model" || json.optInt("version") != 4)
            throw ModelError("请使用 LivLiv Player 支持的 v4 模型")
        val canvas = json.getJSONArray("canvas")
        require(canvas.getInt(0) in 16..8192 && canvas.getInt(1) in 16..8192)
        val layers = json.getJSONArray("layers")
        require(layers.length() in 1..1024)
        val allowed = mutableSetOf("model.json")
        fun reference(path: String, image: Boolean) {
            if (!validName(path) || (image && !imageType.matches(path)) || (!image && !path.endsWith(".json")))
                throw ModelError("模型含有不允许的外部引用")
            if (!File(dir, path).isFile) throw ModelError("模型缺少贴图或关键帧文件")
            allowed.add(path)
        }
        fun inspect(value: Any?, depth: Int = 0) {
            require(depth < 48)
            when (value) {
                is String -> {
                    if (value.contains("://") || value.startsWith("data:") || value.startsWith("blob:") ||
                        value.startsWith("/") || value.contains("../")) throw ModelError("模型不能引用外部资源")
                    if (imageType.matches(value)) reference(value, true)
                }
                is JSONObject -> value.keys().forEach { inspect(value.get(it), depth + 1) }
                is JSONArray -> for (i in 0 until value.length()) inspect(value.get(i), depth + 1)
            }
        }
        for (i in 0 until layers.length()) reference(layers.getJSONObject(i).getString("texture"), true)
        inspect(layers)
        val files = json.optJSONObject("files")
        files?.keys()?.forEach { key ->
            val path = files.optString(key)
            if (path.isNotEmpty() && !validName(path)) throw ModelError("模型不能引用外部资源")
            if (key == "keyforms") reference(path, false)
        }
        val avatar = files?.optString("avatar").orEmpty().ifEmpty { "avatar.webp" }
        val thumb = if (validName(avatar) && imageType.matches(avatar) && File(dir, avatar).isFile) {
            val path = File(dir, avatar).path
            val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(path, b)
            b.inJustDecodeBounds = false
            while (maxOf(b.outWidth, b.outHeight) / b.inSampleSize.coerceAtLeast(1) > 340)
                b.inSampleSize = b.inSampleSize.coerceAtLeast(1) * 2
            BitmapFactory.decodeFile(path, b)
        } else null
        val meta = json.optJSONObject("meta")
        val author = meta?.optJSONObject("author")?.optString("name").orEmpty()
        val license = meta?.optJSONObject("license")
        val credits = listOfNotNull(author, license?.optString("id"), license?.optString("text"),
            license?.optString("url")).filter { it.isNotBlank() }.joinToString("\n").take(12000)
        return Figure(id, info.getString("title"), dir, allowed, thumb, credits, info.getLong("size"), info.getInt("order"))
    }
}
