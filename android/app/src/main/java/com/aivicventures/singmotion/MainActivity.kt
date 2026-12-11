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
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.checkbox.MaterialCheckBox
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

    private val prefs by lazy { getSharedPreferences("singmotion", MODE_PRIVATE) }
    private val api by lazy { Api(BuildConfig.API_URL) { account.token } }
    private lateinit var account: AccountUi

    private lateinit var signInCard: View
    private lateinit var signInText: TextView
    private lateinit var accountBar: View
    private lateinit var accountText: TextView
    private lateinit var getVideos: MaterialButton
    private lateinit var consentPhoto: MaterialCheckBox
    private lateinit var consentSong: MaterialCheckBox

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
        // light / dark: applied in SingMotionApp before this screen exists
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        val root = findViewById<View>(R.id.root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val b = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            insets
        }
        account = AccountUi(this, api, prefs, onChanged = { refreshStatus() }, onSignedOut = { showSignIn() },
            showError = { showError(it) })
        signInCard = findViewById(R.id.signInCard)
        signInText = findViewById(R.id.signInText)
        accountBar = findViewById(R.id.accountBar)
        accountText = findViewById(R.id.accountText)
        getVideos = findViewById(R.id.getVideos)
        consentPhoto = findViewById(R.id.consentPhoto)
        consentSong = findViewById(R.id.consentSong)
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

        findViewById<MaterialButton>(R.id.themeButton).setOnClickListener { chooseTheme() }
        findViewById<MaterialButton>(R.id.aboutButton).setOnClickListener { showAbout() }
        findViewById<TextView>(R.id.footer).text =
            getString(R.string.footer_line, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)
        account.extraMenu = listOf(getString(R.string.theme) to { chooseTheme() },
                                   getString(R.string.about_title) to { showAbout() })
        findViewById<MaterialButton>(R.id.signIn).setOnClickListener { hideError(); account.signIn() }
        getVideos.setOnClickListener { account.plans() }
        findViewById<MaterialButton>(R.id.accountMenu).setOnClickListener {
            account.menu(it, prefs.getString("job_id", null) ?: prefs.getString("last_job_id", null))
        }
        consentPhoto.setOnCheckedChangeListener { _, _ -> updateGenerateButton() }
        consentSong.setOnCheckedChangeListener { _, _ -> updateGenerateButton() }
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

        // the photo and song survive a theme switch (the screen is rebuilt in the new colors)
        savedInstanceState?.let { st ->
            st.getString("photo")?.let { u ->
                photoUri = Uri.parse(u)
                photoPreview.setImageURI(photoUri)
                photoPreview.visibility = View.VISIBLE
            }
            st.getString("song")?.let { u ->
                songUri = Uri.parse(u)
                songSeconds = st.getDouble("song_s", -1.0).takeIf { it >= 0 }
                songNameView.text = st.getString("song_label") ?: getString(R.string.no_song)
            }
        }
        if (BuildConfig.API_URL.isBlank()) showError("This build has no cloud address. Rebuild it with android/server.properties.")
    }

    override fun onStart() {
        super.onStart()
        if (!account.signedIn) return showSignIn()
        showAccountBar()
        account.syncPurchases()
        val pending = prefs.getString("job_id", null)
        val last = prefs.getString("last_video", null)?.let(::File)?.takeIf { it.exists() }
        when {
            pending != null -> startPolling(pending)
            last != null -> showResult(last, prefs.getString("last_info", "").orEmpty())
            !busyUploading -> { showForm(); refreshStatus() }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        photoUri?.let { outState.putString("photo", it.toString()) }
        songUri?.let {
            outState.putString("song", it.toString())
            outState.putString("song_label", songNameView.text.toString())
            songSeconds?.let { s -> outState.putDouble("song_s", s) }
        }
    }

    override fun onStop() {
        super.onStop()
        pollJob?.cancel()
        tickJob?.cancel()
    }

    override fun onDestroy() {
        super.onDestroy()
        account.close()
    }

    // ------------------------------------------------------------------ account

    /** Customers who are not signed in see only the sign-in card. */
    private fun showSignIn() {
        pollJob?.cancel()
        tickJob?.cancel()
        video.stopPlayback()
        status = null
        signInCard.visibility = View.VISIBLE
        accountBar.visibility = View.GONE
        form.visibility = View.GONE
        progressCard.visibility = View.GONE
        resultBox.visibility = View.GONE
        reset.visibility = View.GONE
        lifecycleScope.launch {
            val cfg = account.loadConfig()
            signInText.text = when {
                cfg == null -> getString(R.string.sign_in_text) + "\n\nNo connection to the cloud right now."
                !cfg.optBoolean("sign_in_enabled") -> "Sign-in opens soon. Please check back later."
                else -> getString(R.string.sign_in_text)
            }
        }
    }

    private fun showAccountBar() {
        signInCard.visibility = View.GONE
        accountBar.visibility = View.VISIBLE
        reset.visibility = View.VISIBLE
        getVideos.visibility = if (account.owner) View.GONE else View.VISIBLE
        if (account.owner) accountText.text = "Developer account"
        else if (accountText.text.isNullOrBlank()) accountText.text = prefs.getString("email", "").orEmpty()
    }

    /** "Plus plan: 4 of 6 videos left this month (renews 8 Jan) + 2 extra" */
    private fun videosText(v: JSONObject): String = buildString {
        val email = prefs.getString("email", "").orEmpty()
        if (email.isNotBlank()) append(email).append("\n")
        val extra = v.optInt("extra")
        if (!v.isNull("plan")) {
            append("${v.optString("plan_name")} plan: ${v.optInt("plan_left")} of ${v.optInt("allowance")} videos left")
            if (!v.isNull("period_end")) {
                val end = java.text.DateFormat.getDateInstance(java.text.DateFormat.MEDIUM)
                    .format(java.util.Date((v.getDouble("period_end") * 1000).toLong()))
                append(" (renews $end)")
            }
            if (extra > 0) append(" + $extra extra")
        } else {
            append(if (extra > 0) "$extra extra video${if (extra == 1) "" else "s"} left" else "No plan yet: tap Get videos")
        }
    }

    /** The session expired or was signed out elsewhere: back to the sign-in card. */
    private fun sessionEnded() {
        prefs.edit { remove("session"); remove("account_ref") }
        showSignIn()
        showError("Please sign in again.")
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
        if (!account.signedIn) return showSignIn()
        showAccountBar()
        budget.text = getString(R.string.checking)
        lifecycleScope.launch {
            try {
                if (!account.owner) {
                    val me = withContext(Dispatchers.IO) { api.me() }
                    me.optJSONObject("videos")?.let { accountText.text = videosText(it) }
                    if (!me.optBoolean("terms_ok")) account.askTerms()
                }
                val s = withContext(Dispatchers.IO) { api.status() }
                status = s
                val minutes = (s.optDouble("video_seconds", 600.0) / 60).roundToInt()
                budget.text = when {
                    !s.optBoolean("ok") && account.owner ->
                        "The cloud cannot check the spend right now (${s.optString("error")}). Try again later."
                    !s.optBoolean("ok") -> "SingMotion AI cannot take new videos right now. Please try again later."
                    account.owner -> buildString {
                        append(String.format(Locale.US, "Each video costs about $%.2f and takes about %d min.\n",
                            s.getDouble("video_usd"), minutes))
                        append(String.format(Locale.US, "Budget left this month: $%.2f of $%.2f",
                            s.getDouble("left_usd"), s.getDouble("budget_usd")))
                        val n = s.getInt("videos_left")
                        append(if (n > 0) " (about $n video${if (n == 1) "" else "s"})."
                               else ". That is not enough for a video. It renews on the 1st, or raise the Modal usage " +
                                    "limit and the budget in the PC's .env, then start the PC app once.")
                        if (s.optBoolean("busy")) append("\nA video is being made right now.")
                    }
                    else -> buildString {
                        val v = s.optJSONObject("videos")
                        v?.let { accountText.text = videosText(it) }
                        val left = v?.optInt("left") ?: 0
                        append("Each video takes about $minutes min in the cloud and gets a small \"AI-generated\" label.")
                        if (left <= 0) append("\nYou have no videos left. Tap Get videos to choose a plan.")
                        if (!s.optBoolean("service_available", true))
                            append("\nSingMotion AI is very busy right now. Please try again in a few minutes.")
                        if (s.optBoolean("busy")) append("\nYour previous video is still being made.")
                    }
                }
            } catch (e: Api.HttpError) {
                status = null
                if (e.code == 401 && !account.owner) return@launch sessionEnded()
                budget.text = friendly(e)
            } catch (e: IOException) {
                status = null
                budget.text = friendly(e)
            }
            updateGenerateButton()
        }
    }

    private fun updateGenerateButton() {
        val s = status
        val canMake = s != null && s.optBoolean("ok") && !s.optBoolean("busy") && if (account.owner) {
            s.optInt("videos_left") > 0
        } else {
            s.optBoolean("service_available", true) && (s.optJSONObject("videos")?.optInt("left") ?: 0) > 0
        }
        generate.isEnabled = !busyUploading && photoUri != null && songUri != null && canMake &&
            consentPhoto.isChecked && consentSong.isChecked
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
        val minutes = (s.optDouble("video_seconds", 600.0) / 60).roundToInt()
        val message = if (account.owner) String.format(Locale.US,
            "This uses about $%.2f of the cloud budget ($%.2f left) and takes about %d minutes.",
            s.getDouble("video_usd") * len / 10.0, s.getDouble("left_usd"), minutes)
        else {
            val left = s.optJSONObject("videos")?.optInt("left") ?: 0
            "This uses 1 of your $left video${if (left == 1) "" else "s"} and takes about $minutes minutes. " +
                "If the video cannot be made, you get the video back."
        }
        MaterialAlertDialogBuilder(this)
            .setTitle("Make a $len-second video?")
            .setMessage(message)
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
                consentPhoto.isChecked = false   // consent is given again for each video
                consentSong.isChecked = false
                prefs.edit { putString("job_id", id); putString("last_job_id", id); putFloat("job_estimate_s", res.optDouble("estimate_seconds", 600.0).toFloat()) }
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
                            showError("The video could not be made: ${j.optString("error")}\nNothing was saved; you can try again." +
                                if (account.owner) "" else " The video was given back to you.")
                            refreshStatus()
                            return@launch
                        }
                        "deleted", "cancelled" -> {
                            tickJob?.cancel(); prefs.edit { remove("job_id") }; showForm(); refreshStatus(); return@launch
                        }
                    }
                } catch (e: Api.HttpError) {
                    if (e.code == 401 && !account.owner) { tickJob?.cancel(); return@launch sessionEnded() }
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
            if (account.owner && !j.isNull("usd")) append(String.format(Locale.US, "  ·  cost about $%.2f", j.optDouble("usd")))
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
        consentPhoto.isChecked = false
        consentSong.isChecked = false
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

    // ------------------------------------------------------------------ theme and About

    private fun chooseTheme() {
        if (busyUploading) {
            Toast.makeText(this, "Wait until the upload has finished", Toast.LENGTH_SHORT).show()
            return
        }
        val modes = intArrayOf(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM, AppCompatDelegate.MODE_NIGHT_NO,
                               AppCompatDelegate.MODE_NIGHT_YES)
        val labels = arrayOf(getString(R.string.theme_system), getString(R.string.theme_light),
                             getString(R.string.theme_dark))
        val current = modes.indexOf(prefs.getInt("night_mode", AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)).coerceAtLeast(0)
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.theme)
            .setSingleChoiceItems(labels, current) { d, which ->
                d.dismiss()
                if (which != current) {
                    prefs.edit { putInt("night_mode", modes[which]) }
                    AppCompatDelegate.setDefaultNightMode(modes[which])   // rebuilds the screen in the new colors
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun showAbout() {
        val v = layoutInflater.inflate(R.layout.dialog_about, null)
        v.findViewById<TextView>(R.id.aboutVersion).text = getString(R.string.version_line, BuildConfig.VERSION_NAME)
        v.findViewById<TextView>(R.id.aboutBuild).text = getString(R.string.build_line, BuildConfig.VERSION_CODE)
        v.findViewById<MaterialButton>(R.id.aboutPrivacy).setOnClickListener {
            account.showPolicy("privacy-policy.md", "privacy_url")
        }
        v.findViewById<MaterialButton>(R.id.aboutTerms).setOnClickListener {
            account.showPolicy("terms-of-service.md", "terms_url")
        }
        MaterialAlertDialogBuilder(this)
            .setView(v)
            .setPositiveButton("Close", null)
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
        e is Api.HttpError && e.code == 401 && account.owner ->
            "The app key was not accepted by the cloud. Rebuild the app with the current key."
        e is Api.HttpError && e.code == 401 -> "Please sign in again."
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
