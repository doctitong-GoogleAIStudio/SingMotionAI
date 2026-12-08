package com.aivicventures.singmotion

import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.UUID

/**
 * The SingMotion cloud API (singmotion/phone_api.py). Every call blocks: run it off the main thread.
 * [token] gives the bearer token for each call: the customer's session after Google sign-in, or the developer's
 * app key in developer builds.
 */
class Api(private val base: String, private val token: () -> String?) {

    class HttpError(val code: Int, message: String) : IOException(message)

    /** The song as the phone has it: opened on demand and streamed, never loaded into memory whole. */
    class Upload(val fileName: String, val mime: String, val size: Long, val open: () -> InputStream)

    private fun open(path: String, method: String = "GET", readTimeoutMs: Int = 60_000): HttpURLConnection =
        (URL(base.trimEnd('/') + path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            token()?.takeIf { it.isNotBlank() }?.let { setRequestProperty("Authorization", "Bearer $it") }
            setRequestProperty("Accept", "application/json")
            connectTimeout = 30_000
            readTimeout = readTimeoutMs
        }

    private fun HttpURLConnection.json(): JSONObject {
        try {
            val code = responseCode
            val body = (if (code in 200..299) inputStream else errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                throw HttpError(code, detail?.takeIf { it.isNotBlank() } ?: "The cloud answered with error $code")
            }
            return JSONObject(body)
        } finally {
            disconnect()
        }
    }

    private fun postJson(path: String, body: JSONObject): JSONObject {
        val c = open(path, "POST")
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/json")
        c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        return c.json()
    }

    // ------------------------------------------------------------------ account
    fun config(): JSONObject = open("/v1/config").json()

    /** Exchanges a Google ID token for a SingMotion session. */
    fun signInGoogle(idToken: String): JSONObject = postJson("/v1/auth/google", JSONObject().put("id_token", idToken))

    fun logout(): JSONObject = postJson("/v1/auth/logout", JSONObject())

    fun me(): JSONObject = open("/v1/me").json()

    fun acceptTerms(version: String): JSONObject =
        postJson("/v1/me/terms", JSONObject().put("version", version).put("age_confirmed", true))

    fun deleteAccount(): JSONObject = open("/v1/me", "DELETE").json()

    fun verifyPurchase(productId: String, purchaseToken: String): JSONObject =
        postJson("/v1/billing/verify", JSONObject().put("product_id", productId).put("purchase_token", purchaseToken))

    fun report(reason: String, details: String, jobId: String): JSONObject =
        postJson("/v1/report", JSONObject().put("reason", reason).put("details", details).put("job_id", jobId))

    // ------------------------------------------------------------------ videos
    fun status(): JSONObject = open("/v1/status").json()

    fun job(id: String): JSONObject = open("/v1/jobs/${URLEncoder.encode(id, "UTF-8")}").json()

    fun delete(id: String): JSONObject = open("/v1/jobs/${URLEncoder.encode(id, "UTF-8")}", "DELETE").json()

    /** Uploads the photo (JPEG bytes) and the song and starts the video. Returns {id, estimate_seconds}. */
    fun createJob(photoJpeg: ByteArray, song: Upload, startS: Double, durationS: Int,
                  progress: (sent: Long, total: Long) -> Unit): JSONObject {
        val boundary = "SingMotion" + UUID.randomUUID().toString().replace("-", "")
        val c = open("/v1/jobs", "POST", readTimeoutMs = 180_000)
        c.doOutput = true
        c.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
        c.setChunkedStreamingMode(64 * 1024)
        val total = photoJpeg.size + maxOf(song.size, 0L)
        var sent = 0L
        try {
            c.outputStream.buffered(64 * 1024).use { out ->
                fun text(s: String) = out.write(s.toByteArray(Charsets.UTF_8))
                fun field(name: String, value: String) =
                    text("--$boundary\r\nContent-Disposition: form-data; name=\"$name\"\r\n\r\n$value\r\n")
                fun fileHeader(name: String, fileName: String, mime: String) =
                    text("--$boundary\r\nContent-Disposition: form-data; name=\"$name\"; filename=\"$fileName\"\r\n" +
                         "Content-Type: $mime\r\n\r\n")

                field("start_s", startS.toString())
                field("duration_s", durationS.toString())
                // the customer ticked both boxes on the form (the button stays off until they do)
                field("consent_photo", "true")
                field("consent_song", "true")
                fileHeader("photo", "photo.jpg", "image/jpeg")
                out.write(photoJpeg)
                text("\r\n")
                sent += photoJpeg.size
                progress(sent, total)
                fileHeader("song", song.fileName, song.mime)
                song.open().use { input ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        sent += n
                        progress(sent, total)
                    }
                }
                text("\r\n--$boundary--\r\n")
            }
        } catch (e: IOException) {
            c.disconnect()
            throw e
        }
        return c.json()
    }

    /** Downloads the finished video to [to] (written to a .part file first). */
    fun download(id: String, to: File, progress: (got: Long, total: Long) -> Unit) {
        val c = open("/v1/jobs/${URLEncoder.encode(id, "UTF-8")}/video", readTimeoutMs = 120_000)
        if (c.responseCode !in 200..299) {
            c.json()   // throws with the server's message
            return
        }
        val total = c.contentLengthLong
        val part = File(to.path + ".part")
        try {
            c.inputStream.use { input ->
                part.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    var got = 0L
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        got += n
                        progress(got, total)
                    }
                }
            }
        } finally {
            c.disconnect()
        }
        if (total > 0 && part.length() != total) {
            part.delete()
            throw IOException("The download was cut off. Try again.")
        }
        to.delete()
        if (!part.renameTo(to)) throw IOException("Could not save the video on the phone")
    }
}
