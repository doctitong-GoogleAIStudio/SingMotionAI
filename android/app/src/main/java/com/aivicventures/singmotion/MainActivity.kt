package com.aivicventures.singmotion

import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.view.View
import android.widget.ImageView
import android.widget.TextView
import android.widget.Toast
import android.widget.VideoView
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.textfield.TextInputEditText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity() {

    private val api by lazy { Api(BuildConfig.API_URL, BuildConfig.API_TOKEN) }
    private val prefs by lazy { getSharedPreferences("singmotion", MODE_PRIVATE) }

    private lateinit var form: View
    private lateinit var reset: MaterialButton
    private lateinit var photoPreview: ImageView
    private lateinit var songNameView: TextView
    private lateinit var startTime: TextInputEditText
    private lateinit var lengthGroup: MaterialButtonToggleGroup
    private lateinit var budget: TextView
    private lateinit var generate: MaterialButton
    private lateinit var progressCard: View
    private lateinit var timer: TextView
    private lateinit var eta: TextView
    private lateinit var progress: LinearProgressIndicator
    private lateinit var stage: TextView
    private lateinit var resultBox: View
    private lateinit var video: VideoView
    private lateinit var resultInfo: TextView
    private lateinit var error: TextView

    private var photoUri: Uri? = null
    private var songUri: Uri? = null
    private var songSeconds: Double? = null
    private var status: JSONObject? = null
    private var pollJob: Job? = null
    private var tickJob: Job? = null
    private var busyUploading = false
    private var uploadJob: Job? = null

    /** The system camera app, asked for the front camera (camera apps that ignore the hint open the back one). */
    private class TakeSelfie : ActivityResultContracts.TakePicture() {
        override fun createIntent(context: Context, input: Uri): Intent = super.createIntent(context, input).apply {
            putExtra("android.intent.extras.CAMERA_FACING", 1)
            putExtra("android.intent.extras.LENS_FACING_FRONT", 1)
            putExtra("android.intent.extra.USE_FRONT_CAMERA", true)
        }
    }

    private var pendingSelfie: Uri? = null
    private val takeSelfie = registerForActivityResult(TakeSelfie()) { ok ->
        val uri = pendingSelfie
        if (ok && uri != null) {
            photoUri = uri
            photoPreview.setImageDrawable(null)   // same URI as a previous selfie: force a reload
            photoPreview.setImageURI(uri)
            photoPreview.visibility = View.VISIBLE
            updateGenerateButton()
        }
    }

    private val pickPhoto = registerForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            photoUri = uri
            photoPreview.setImageURI(uri)
            photoPreview.visibility = View.VISIBLE
            updateGenerateButton()
        }
    }

    private val pickSong = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            songUri = uri
            songSeconds = runCatching {
                MediaMetadataRetriever().use { r ->
                    r.setDataSource(this, uri)
                    r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toDouble()?.div(1000)
                }
            }.getOrNull()
            val (name, _) = nameAndSize(uri)
            songNameView.text = name + (songSeconds?.let { "  ·  " + clock(it) } ?: "")
            updateGenerateButton()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        val root = findViewById<View>(R.id.root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val b = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            insets
        }
        form = findViewById(R.id.form)
        reset = findViewById(R.id.reset)
        photoPreview = findViewById(R.id.photoPreview)
        songNameView = findViewById(R.id.songName)
        startTime = findViewById(R.id.startTime)
        lengthGroup = findViewById(R.id.lengthGroup)
        budget = findViewById(R.id.budget)
        generate = findViewById(R.id.generate)
        progressCard = findViewById(R.id.progressCard)
        timer = findViewById(R.id.timer)
        eta = findViewById(R.id.eta)
        progress = findViewById(R.id.progress)
        stage = findViewById(R.id.stage)
        resultBox = findViewById(R.id.resultBox)
        video = findViewById(R.id.video)
        resultInfo = findViewById(R.id.resultInfo)
        error = findViewById(R.id.error)

        findViewById<MaterialButton>(R.id.takeSelfie).setOnClickListener { openCamera() }
        reset.setOnClickListener { if (prefs.getString("job_id", null) != null) confirmCancel() else startOver() }
        findViewById<MaterialButton>(R.id.choosePhoto).setOnClickListener {
            pickPhoto.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
        }
        findViewById<MaterialButton>(R.id.chooseSong).setOnClickListener { pickSong.launch(arrayOf("audio/*", "video/*")) }
        generate.setOnClickListener { confirmAndGenerate() }
        findViewById<MaterialButton>(R.id.save).setOnClickListener { saveToGallery() }
        findViewById<MaterialButton>(R.id.share).setOnClickListener { share() }
        findViewById<MaterialButton>(R.id.newVideo).setOnClickListener {
            video.stopPlayback()
            prefs.edit { remove("last_video"); remove("last_info") }
            showForm()
            refreshStatus()
        }
        video.setOnPreparedListener { it.isLooping = true }
        video.setOnClickListener { if (video.isPlaying) video.pause() else video.start() }

        if (BuildConfig.API_URL.isBlank()) showError("This build has no cloud address. Rebuild it with android/server.properties.")
    }

    override fun onStart() {
        super.onStart()
        val pending = prefs.getString("job_id", null)
        val last = prefs.getString("last_video", null)?.let(::File)?.takeIf { it.exists() }
        when {
            pending != null -> startPolling(pending)
            last != null -> showResult(last, prefs.getString("last_info", "").orEmpty())
            !busyUploading -> { showForm(); refreshStatus() }
        }
    }

    override fun onStop() {
        super.onStop()
        pollJob?.cancel()
        tickJob?.cancel()
    }

    // ------------------------------------------------------------------ form

    private fun showForm() {
        setResetButton(cancel = false)
        form.visibility = View.VISIBLE
        progressCard.visibility = View.GONE
        resultBox.visibility = View.GONE
        updateGenerateButton()
    }

    private fun refreshStatus() {
        budget.text = getString(R.string.checking)
        lifecycleScope.launch {
            try {
                val s = withContext(Dispatchers.IO) { api.status() }
                status = s
                budget.text = if (!s.optBoolean("ok")) {
                    "The cloud cannot check the spend right now (${s.optString("error")}). Try again later."
                } else buildString {
                    append(String.format(Locale.US, "Each video costs about $%.2f and takes about %d min.\n",
                        s.getDouble("video_usd"), (s.getDouble("video_seconds") / 60).roundToInt()))
                    append(String.format(Locale.US, "Budget left this month: $%.2f of $%.2f",
                        s.getDouble("left_usd"), s.getDouble("budget_usd")))
                    val n = s.getInt("videos_left")
                    append(if (n > 0) " (about $n video${if (n == 1) "" else "s"})."
                           else ". That is not enough for a video. It renews on the 1st, or raise the Modal usage " +
                                "limit and the budget in the PC's .env, then start the PC app once.")
                    if (s.optBoolean("busy")) append("\nAnother video is being made right now.")
                }
            } catch (e: IOException) {
                status = null
                budget.text = friendly(e)
            }
            updateGenerateButton()
        }
    }

    private fun updateGenerateButton() {
        val s = status
        generate.isEnabled = !busyUploading && photoUri != null && songUri != null && s != null &&
            s.optBoolean("ok") && s.optInt("videos_left") > 0 && !s.optBoolean("busy")
    }

    private fun lengthSeconds() = if (lengthGroup.checkedButtonId == R.id.len6) 6 else 10

    /** "1:23", "1:23.5" or "83" seconds. */
    private fun parseStart(): Double? {
        val t = startTime.text?.toString()?.trim().orEmpty().ifEmpty { "0" }
        val parts = t.split(":")
        return runCatching {
            when (parts.size) {
                1 -> parts[0].toDouble()
                2 -> parts[0].toInt() * 60 + parts[1].toDouble()
                3 -> parts[0].toInt() * 3600 + parts[1].toInt() * 60 + parts[2].toDouble()
                else -> null
            }
        }.getOrNull()?.takeIf { it >= 0 }
    }

    private fun confirmAndGenerate() {
        hideError()
        val start = parseStart() ?: return showError("Start time: write it as minutes:seconds, for example 0:45.")
        val len = lengthSeconds()
        songSeconds?.let { total ->
            if (start + len > total + 0.05) return showError("The song is only ${clock(total)} long: start at ${clock(max(0.0, total - len))} or earlier.")
        }
        val s = status ?: return
        MaterialAlertDialogBuilder(this)
            .setTitle("Make a $len-second video?")
            .setMessage(String.format(Locale.US,
                "This uses about $%.2f of the cloud budget ($%.2f left) and takes about %d minutes.",
                s.getDouble("video_usd") * len / 10.0, s.getDouble("left_usd"), (s.getDouble("video_seconds") / 60).roundToInt()))
            .setPositiveButton("Make it") { _, _ -> upload(start, len) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun upload(start: Double, len: Int) {
        val photo = photoUri ?: return
        val song = songUri ?: return
        busyUploading = true
        updateGenerateButton()
        form.visibility = View.GONE
        reset.isEnabled = false   // while uploading; becomes "Cancel video" once the cloud has the job
        progressCard.visibility = View.VISIBLE
        timer.text = "0:00"
        eta.text = "Uploading…"
        stage.text = ""
        progress.isIndeterminate = false
        progress.setProgressCompat(0, false)
        uploadJob = lifecycleScope.launch {
            try {
                val res = withContext(Dispatchers.IO) {
                    val jpeg = photoJpeg(photo)
                    val (name, size) = nameAndSize(song)
                    val mime = contentResolver.getType(song) ?: "application/octet-stream"
                    val upload = Api.Upload("song" + extension(name, mime), mime, size) {
                        contentResolver.openInputStream(song) ?: throw IOException("Cannot read the song")
                    }
                    api.createJob(jpeg, upload, start, len) { sent, total ->
                        runOnUiThread {
                            if (total > 0) progress.setProgressCompat((sent * 1000 / total).toInt(), false)
                            eta.text = String.format(Locale.US, "Uploading %.1f / %.1f MB", sent / 1e6, total / 1e6)
                        }
                    }
                }
                val id = res.getString("id")
                prefs.edit { putString("job_id", id); putFloat("job_estimate_s", res.optDouble("estimate_seconds", 600.0).toFloat()) }
                busyUploading = false
                startPolling(id)
            } catch (e: Exception) {
                busyUploading = false
                showForm()
                showError(if (e is IOException) friendly(e) else "Could not prepare the files: ${e.message}")
                refreshStatus()
            }
        }
    }

    // ------------------------------------------------------------------ progress

    private fun startPolling(id: String) {
        pollJob?.cancel()
        setResetButton(cancel = true)
        form.visibility = View.GONE
        resultBox.visibility = View.GONE
        progressCard.visibility = View.VISIBLE
        hideError()
        eta.text = "Connecting to the cloud…"
        val estimate = prefs.getFloat("job_estimate_s", 600f).toDouble()
        var startedAt: Long? = null      // elapsedRealtime at the job's creation
        tickJob?.cancel()
        tickJob = lifecycleScope.launch {
            while (isActive) {
                startedAt?.let { t0 ->
                    val s = (SystemClock.elapsedRealtime() - t0) / 1000.0
                    timer.text = clock(s)
                    progress.setProgressCompat((s / estimate * 1000).toInt().coerceIn(0, 990), true)
                    eta.text = if (s < estimate) "About ${clock(estimate - s)} left (estimate ${clock(estimate)})"
                               else "Taking a little longer than the estimate (${clock(estimate)})…"
                }
                delay(1000)
            }
        }
        pollJob = lifecycleScope.launch {
            var misses = 0
            while (isActive) {
                try {
                    val j = withContext(Dispatchers.IO) { api.job(id) }
                    misses = 0
                    startedAt = SystemClock.elapsedRealtime() - (j.optDouble("elapsed_s", 0.0) * 1000).toLong()
                    stage.text = j.optString("stage")
                    when (j.optString("status")) {
                        "done" -> { tickJob?.cancel(); fetchVideo(id, j); return@launch }
                        "failed" -> {
                            tickJob?.cancel()
                            prefs.edit { remove("job_id") }
                            showForm()
                            showError("The video could not be made: ${j.optString("error")}\nNothing was saved; you can try again.")
                            refreshStatus()
                            return@launch
                        }
                        "deleted", "cancelled" -> {
                            tickJob?.cancel(); prefs.edit { remove("job_id") }; showForm(); refreshStatus(); return@launch
                        }
                    }
                } catch (e: Api.HttpError) {
                    if (e.code == 404) {
                        tickJob?.cancel()
                        prefs.edit { remove("job_id") }
                        showForm()
                        showError("The cloud no longer has this video.")
                        refreshStatus()
                        return@launch
                    }
                    stage.text = friendly(e)
                } catch (e: IOException) {
                    misses++
                    stage.text = "No connection to the cloud (try $misses). The video keeps being made; retrying…"
                }
                delay(5000)
            }
        }
    }

    private suspend fun fetchVideo(id: String, j: JSONObject) {
        eta.text = "Downloading the video…"
        progress.setProgressCompat(0, false)
        val dir = File(filesDir, "videos").apply { mkdirs() }
        val file = File(dir, "SingMotionAI_$id.mp4")
        try {
            withContext(Dispatchers.IO) {
                api.download(id, file) { got, total ->
                    if (total > 0) runOnUiThread { progress.setProgressCompat((got * 1000 / total).toInt(), false) }
                }
                runCatching { api.delete(id) }   // the cloud copy is not needed any more
                dir.listFiles()?.filter { it != file && it.name.endsWith(".mp4") }?.forEach { it.delete() }
            }
        } catch (e: IOException) {
            showError(friendly(e) + "\nOpen the app again to retry the download.")
            return
        }
        val info = buildString {
            append("Made in ${clock(j.optDouble("seconds_total", j.optDouble("elapsed_s", 0.0)))}")
            if (!j.isNull("usd")) append(String.format(Locale.US, "  ·  cost about $%.2f", j.optDouble("usd")))
            fun check(key: String) = if (j.isNull(key)) "not checked" else if (j.optBoolean(key)) "passed" else "not passed"
            append("\nLip-sync check: ${check("accuracy_pass")}  ·  Calm check: ${check("calm_pass")}")
        }
        prefs.edit { remove("job_id"); putString("last_video", file.path); putString("last_info", info) }
        showResult(file, info)
    }

    // ------------------------------------------------------------------ result

    private fun showResult(file: File, info: String) {
        setResetButton(cancel = false)
        form.visibility = View.GONE
        progressCard.visibility = View.GONE
        resultBox.visibility = View.VISIBLE
        resultInfo.text = info
        video.setVideoURI(Uri.fromFile(file))
        video.start()
    }

    private fun currentVideo() = prefs.getString("last_video", null)?.let(::File)?.takeIf { it.exists() }

    private fun saveToGallery() {
        val f = currentVideo() ?: return
        lifecycleScope.launch {
            val ok = withContext(Dispatchers.IO) {
                runCatching {
                    val values = ContentValues().apply {
                        put(MediaStore.Video.Media.DISPLAY_NAME, f.name)
                        put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                        put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/SingMotion AI")
                        put(MediaStore.Video.Media.IS_PENDING, 1)
                    }
                    val uri = contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
                        ?: throw IOException("no gallery entry")
                    contentResolver.openOutputStream(uri)!!.use { out -> f.inputStream().use { it.copyTo(out) } }
                    values.clear()
                    values.put(MediaStore.Video.Media.IS_PENDING, 0)
                    contentResolver.update(uri, values, null, null)
                }.isSuccess
            }
            Toast.makeText(this@MainActivity, if (ok) "Saved to Movies/SingMotion AI" else "Could not save the video",
                Toast.LENGTH_LONG).show()
        }
    }

    private fun share() {
        val f = currentVideo() ?: return
        val uri = FileProvider.getUriForFile(this, "$packageName.files", f)
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "video/mp4"
            putExtra(Intent.EXTRA_STREAM, uri)
            putExtra(Intent.EXTRA_TEXT, "Made with SingMotion AI (AI-generated video)")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(send, getString(R.string.share)))
    }

    // ------------------------------------------------------------------ selfie, start over, cancel

    private fun openCamera() {
        val dir = File(cacheDir, "camera").apply { mkdirs() }
        // a new name each time, so the preview never shows an older selfie from the image cache
        dir.listFiles()?.forEach { it.delete() }
        val file = File(dir, "selfie_${System.currentTimeMillis()}.jpg")
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        pendingSelfie = uri
        try {
            takeSelfie.launch(uri)
        } catch (e: ActivityNotFoundException) {
            showError("No camera app was found on this phone. Use Choose photo instead.")
        }
    }

    private fun setResetButton(cancel: Boolean) {
        reset.isEnabled = true
        reset.text = getString(if (cancel) R.string.cancel_video else R.string.start_over)
    }

    /** Clears the photo, song, start time, length, messages and the last video, and checks the budget again. */
    private fun startOver() {
        video.stopPlayback()
        photoUri = null
        songUri = null
        songSeconds = null
        photoPreview.setImageDrawable(null)
        photoPreview.visibility = View.GONE
        songNameView.text = getString(R.string.no_song)
        startTime.setText("0:00")
        lengthGroup.check(R.id.len10)
        hideError()
        File(cacheDir, "camera").listFiles()?.forEach { it.delete() }
        prefs.edit { remove("last_video"); remove("last_info") }
        showForm()
        refreshStatus()
    }

    private fun confirmCancel() {
        val id = prefs.getString("job_id", null) ?: return
        MaterialAlertDialogBuilder(this)
            .setTitle("Cancel this video?")
            .setMessage("The cloud stops making it now. The cloud time already used is still charged, and the " +
                "video cannot be recovered.")
            .setPositiveButton("Cancel video") { _, _ ->
                reset.isEnabled = false
                lifecycleScope.launch {
                    try {
                        withContext(Dispatchers.IO) { api.delete(id) }
                    } catch (e: Api.HttpError) {
                        if (e.code != 404) { reset.isEnabled = true; showError(friendly(e)); return@launch }
                    } catch (e: IOException) {
                        reset.isEnabled = true
                        showError(friendly(e))
                        return@launch
                    }
                    pollJob?.cancel()
                    tickJob?.cancel()
                    prefs.edit { remove("job_id") }
                    showForm()
                    Toast.makeText(this@MainActivity, "Video cancelled", Toast.LENGTH_SHORT).show()
                    refreshStatus()
                }
            }
            .setNegativeButton("Keep making it", null)
            .show()
    }

    // ------------------------------------------------------------------ helpers

    /** The photo as a JPEG of at most 2048 px on the long side, upright (ImageDecoder applies EXIF rotation). */
    private fun photoJpeg(uri: Uri): ByteArray {
        val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(contentResolver, uri)) { d, info, _ ->
            val longSide = max(info.size.width, info.size.height)
            if (longSide > 2048) {
                val k = 2048.0 / longSide
                d.setTargetSize((info.size.width * k).roundToInt(), (info.size.height * k).roundToInt())
            }
            d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }
        return ByteArrayOutputStream().use { out -> bmp.compress(Bitmap.CompressFormat.JPEG, 92, out); out.toByteArray() }
    }

    private fun nameAndSize(uri: Uri): Pair<String, Long> {
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val name = c.getString(0) ?: "song"
                val size = if (c.isNull(1)) -1L else c.getLong(1)
                return name to size
            }
        }
        return "song" to -1L
    }

    private fun extension(name: String, mime: String): String {
        val ext = name.substringAfterLast('.', "").lowercase(Locale.US)
        if (ext.isNotEmpty() && ext.length <= 5 && ext.all { it.isLetterOrDigit() }) return ".$ext"
        return when (mime) {
            "audio/mpeg" -> ".mp3"
            "audio/mp4", "audio/x-m4a" -> ".m4a"
            "audio/aac" -> ".aac"
            "audio/wav", "audio/x-wav" -> ".wav"
            "audio/flac" -> ".flac"
            "audio/ogg" -> ".ogg"
            "video/quicktime" -> ".mov"
            "video/webm" -> ".webm"
            else -> ".mp4"
        }
    }

    private fun clock(seconds: Double): String {
        val s = seconds.roundToInt().coerceAtLeast(0)
        return String.format(Locale.US, "%d:%02d", s / 60, s % 60)
    }

    private fun friendly(e: IOException): String = when {
        e is Api.HttpError && e.code == 401 -> "The app key was not accepted by the cloud. Rebuild the app with the current key."
        e is Api.HttpError -> e.message ?: "Cloud error ${e.code}"
        else -> "No connection to the cloud. Check the internet and try again."
    }

    private fun showError(msg: String) {
        error.text = msg
        error.visibility = View.VISIBLE
    }

    private fun hideError() {
        error.visibility = View.GONE
    }
}
