package com.aivicventures.singmotion

import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.SharedPreferences
import android.net.Uri
import android.text.InputType
import android.view.View
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.edit
import androidx.credentials.ClearCredentialStateRequest
import androidx.credentials.CredentialManager
import androidx.credentials.CustomCredential
import androidx.credentials.GetCredentialRequest
import androidx.credentials.exceptions.GetCredentialCancellationException
import androidx.credentials.exceptions.GetCredentialException
import androidx.lifecycle.lifecycleScope
import com.google.android.libraries.identity.googleid.GetSignInWithGoogleOption
import com.google.android.libraries.identity.googleid.GoogleIdTokenCredential
import com.google.android.material.button.MaterialButton
import com.google.android.material.checkbox.MaterialCheckBox
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException

/**
 * Customer accounts in the app: Google sign-in, the terms (18+), the Account menu (report a problem, policies,
 * manage subscription, sign out, delete account), plans and extra videos through Google Play.
 * Developer builds (app key in BuildConfig) are the "owner" account and skip all of this.
 */
class AccountUi(
    private val activity: AppCompatActivity,
    private val api: Api,
    private val prefs: SharedPreferences,
    private val onChanged: () -> Unit,        // account, videos or terms changed: refresh the screen
    private val onSignedOut: () -> Unit,
    private val showError: (String) -> Unit,
) {
    val owner: Boolean = BuildConfig.API_TOKEN.isNotBlank()
    var config: JSONObject? = null
        private set
    val signedIn: Boolean get() = owner || !prefs.getString("session", null).isNullOrBlank()
    val token: String? get() = if (owner) BuildConfig.API_TOKEN else prefs.getString("session", null)
    private val accountRef: String get() = prefs.getString("account_ref", "").orEmpty()

    private var billing: Billing? = null

    /** Extra Account-menu entries from the screen (Theme, About). */
    var extraMenu: List<Pair<String, () -> Unit>> = emptyList()

    suspend fun loadConfig(): JSONObject? {
        config = runCatching { withContext(Dispatchers.IO) { api.config() } }.getOrNull() ?: config
        return config
    }

    // ------------------------------------------------------------------ sign-in and terms
    fun signIn() {
        activity.lifecycleScope.launch {
            val cfg = loadConfig()
            val clientId = cfg?.optString("google_web_client_id").orEmpty()
            if (cfg == null) return@launch showError("No connection to the cloud. Check the internet and try again.")
            if (clientId.isBlank()) return@launch showError("Sign-in is not available yet. Please try again later.")
            val idToken = try {
                val request = GetCredentialRequest.Builder()
                    .addCredentialOption(GetSignInWithGoogleOption.Builder(clientId).build())
                    .build()
                val cred = CredentialManager.create(activity).getCredential(activity, request).credential
                if (cred is CustomCredential && cred.type == GoogleIdTokenCredential.TYPE_GOOGLE_ID_TOKEN_CREDENTIAL) {
                    GoogleIdTokenCredential.createFrom(cred.data).idToken
                } else return@launch showError("Google sign-in returned an unexpected answer. Please try again.")
            } catch (e: GetCredentialCancellationException) {
                return@launch
            } catch (e: GetCredentialException) {
                return@launch showError("Google sign-in did not work (${e.type.substringAfterLast('.')}). " +
                    "Make sure a Google account is added to this phone.")
            }
            try {
                val r = withContext(Dispatchers.IO) { api.signInGoogle(idToken) }
                prefs.edit {
                    putString("session", r.getString("session"))
                    putString("account_ref", r.optString("account_ref"))
                    putString("email", r.optString("email"))
                }
                if (r.optBoolean("terms_ok")) onChanged() else askTerms()
                syncPurchases()
            } catch (e: IOException) {
                showError(e.message ?: "Sign-in failed. Please try again.")
            }
        }
    }

    /** The 18+ and terms screen; shown after the first sign-in and whenever the terms change. */
    fun askTerms() {
        val v = activity.layoutInflater.inflate(R.layout.dialog_terms, null)
        val age = v.findViewById<MaterialCheckBox>(R.id.age18)
        val accept = v.findViewById<MaterialCheckBox>(R.id.acceptTerms)
        v.findViewById<MaterialButton>(R.id.readTerms).setOnClickListener { showPolicy("terms-of-service.md", "terms_url") }
        v.findViewById<MaterialButton>(R.id.readPrivacy).setOnClickListener { showPolicy("privacy-policy.md", "privacy_url") }
        val dialog = MaterialAlertDialogBuilder(activity)
            .setTitle("Welcome to SingMotion AI")
            .setView(v)
            .setCancelable(false)
            .setPositiveButton("Continue", null)
            .setNegativeButton("Sign out") { _, _ -> signOut() }
            .create()
        dialog.setOnShowListener {
            val ok = dialog.getButton(androidx.appcompat.app.AlertDialog.BUTTON_POSITIVE)
            fun update() { ok.isEnabled = age.isChecked && accept.isChecked }
            age.setOnCheckedChangeListener { _, _ -> update() }
            accept.setOnCheckedChangeListener { _, _ -> update() }
            update()
            ok.setOnClickListener {
                activity.lifecycleScope.launch {
                    try {
                        val version = config?.optString("terms_version") ?: loadConfig()?.optString("terms_version").orEmpty()
                        withContext(Dispatchers.IO) { api.acceptTerms(version) }
                        dialog.dismiss()
                        onChanged()
                    } catch (e: IOException) {
                        Toast.makeText(activity, e.message ?: "Please try again", Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
        dialog.show()
    }

    /** Shows the policy bundled with the app (assets/policies), with a link to the web version when there is one. */
    fun showPolicy(file: String, urlKey: String) {
        val text = runCatching { activity.assets.open("policies/$file").bufferedReader().use { it.readText() } }
            .getOrDefault("Not available.")
            .lines().joinToString("\n") { it.trimStart('#', ' ').replace("**", "") }
        val tv = TextView(activity).apply {
            this.text = text
            setTextIsSelectable(true)
            setPadding(48, 24, 48, 24)
        }
        val b = MaterialAlertDialogBuilder(activity)
            .setView(ScrollView(activity).apply { addView(tv) })
            .setPositiveButton("Close", null)
        config?.optString(urlKey)?.takeIf { it.startsWith("https://") }?.let { url ->
            b.setNeutralButton("Open web page") { _, _ -> open(url) }
        }
        b.show()
    }

    // ------------------------------------------------------------------ account menu
    fun menu(anchor: View, lastJobId: String?) {
        val m = PopupMenu(activity, anchor)
        val items = mutableListOf<Pair<String, () -> Unit>>()
        items += "Report a problem" to { report(lastJobId) }
        items += "Privacy policy" to { showPolicy("privacy-policy.md", "privacy_url") }
        items += "Terms of service" to { showPolicy("terms-of-service.md", "terms_url") }
        items += extraMenu
        if (!owner) {
            items += "Manage subscription" to {
                open("https://play.google.com/store/account/subscriptions?package=${activity.packageName}")
            }
            items += "Sign out" to { signOut() }
            items += "Delete my account" to { confirmDelete() }
        }
        items.forEachIndexed { i, (title, _) -> m.menu.add(0, i, i, title) }
        m.setOnMenuItemClickListener { items[it.itemId].second(); true }
        m.show()
    }

    fun signOut() {
        activity.lifecycleScope.launch {
            runCatching { withContext(Dispatchers.IO) { api.logout() } }
            runCatching { CredentialManager.create(activity).clearCredentialState(ClearCredentialStateRequest()) }
            prefs.edit { remove("session"); remove("account_ref"); remove("email") }
            onSignedOut()
        }
    }

    private fun confirmDelete() {
        MaterialAlertDialogBuilder(activity)
            .setTitle("Delete your account?")
            .setMessage("This deletes your SingMotion AI account, your remaining videos and any videos still " +
                "stored in the cloud. It cannot be undone.\n\nA subscription is not cancelled by this: cancel it in " +
                "Google Play (Account > Manage subscription) so you are not charged again.")
            .setPositiveButton("Delete") { _, _ ->
                activity.lifecycleScope.launch {
                    try {
                        withContext(Dispatchers.IO) { api.deleteAccount() }
                        Toast.makeText(activity, "Your account was deleted", Toast.LENGTH_LONG).show()
                        prefs.edit { clear() }
                        runCatching { CredentialManager.create(activity).clearCredentialState(ClearCredentialStateRequest()) }
                        onSignedOut()
                    } catch (e: IOException) {
                        showError(e.message ?: "Could not delete the account. Try again.")
                    }
                }
            }
            .setNegativeButton("Keep it", null)
            .show()
    }

    // ------------------------------------------------------------------ report
    fun report(jobId: String?) {
        val reasons = arrayOf("Someone used my face without permission", "Offensive or harmful video",
            "Copyright (song or photo)", "The app or a video does not work", "Other")
        var chosen = -1
        MaterialAlertDialogBuilder(activity)
            .setTitle("Report a problem")
            .setSingleChoiceItems(reasons, -1) { _, which -> chosen = which }
            .setPositiveButton("Next") { _, _ ->
                if (chosen < 0) return@setPositiveButton
                val input = EditText(activity).apply {
                    hint = "What happened? (optional)"
                    inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                    minLines = 3
                }
                MaterialAlertDialogBuilder(activity)
                    .setTitle(reasons[chosen])
                    .setView(FrameLayout(activity).apply { setPadding(48, 16, 48, 0); addView(input) })
                    .setPositiveButton("Send") { _, _ ->
                        activity.lifecycleScope.launch {
                            try {
                                withContext(Dispatchers.IO) { api.report(reasons[chosen], input.text.toString(), jobId.orEmpty()) }
                                Toast.makeText(activity, "Thank you. Your report was sent.", Toast.LENGTH_LONG).show()
                            } catch (e: IOException) {
                                showError(e.message ?: "The report could not be sent. Try again.")
                            }
                        }
                    }
                    .setNegativeButton("Cancel", null)
                    .show()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ------------------------------------------------------------------ plans and extra videos
    private fun billing(): Billing = billing ?: Billing(activity, ::verify) { msg -> showError(msg) }.also { billing = it }

    fun plans() {
        activity.lifecycleScope.launch {
            val cfg = loadConfig() ?: return@launch showError("No connection to the cloud. Check the internet and try again.")
            val plans = cfg.optJSONArray("plans")
            val extra = cfg.optJSONObject("extra_product")
            val ids = (0 until (plans?.length() ?: 0)).map { plans!!.getJSONObject(it).getString("id") }
            val b = billing()
            val found = if (cfg.optBoolean("billing_enabled")) b.load(ids, extra?.optString("id").orEmpty()) else emptyMap()
            if (found.isEmpty()) {
                MaterialAlertDialogBuilder(activity)
                    .setTitle("Plans")
                    .setMessage(buildString {
                        append("Plans can be bought once SingMotion AI is installed from Google Play.\n\n")
                        for (i in 0 until (plans?.length() ?: 0)) {
                            val p = plans!!.getJSONObject(i)
                            append("${p.getString("name")}: ${p.getInt("videos")} videos a month, ${p.getString("list_price")}\n")
                        }
                        extra?.let { append("Extra video: ${it.optString("list_price")} each") }
                    })
                    .setPositiveButton("OK", null)
                    .show()
                return@launch
            }
            val choices = mutableListOf<Pair<String, String>>()   // label, product id
            for (i in 0 until (plans?.length() ?: 0)) {
                val p = plans!!.getJSONObject(i)
                val id = p.getString("id")
                if (id in found) choices += "${p.getString("name")}: ${p.getInt("videos")} videos a month, " +
                    "${b.price(id) ?: p.getString("list_price")}" to id
            }
            extra?.optString("id")?.takeIf { it in found }?.let { id ->
                choices += "1 extra video, ${b.price(id) ?: extra.optString("list_price")} (never expires)" to id
            }
            MaterialAlertDialogBuilder(activity)
                .setTitle("Get videos")
                .setItems(choices.map { it.first }.toTypedArray()) { _, which ->
                    if (!b.buy(activity, choices[which].second, accountRef)) showError("Google Play could not open the purchase.")
                }
                .setNegativeButton("Close", null)
                .show()
        }
    }

    /** Sends a Google Play purchase to the server, which checks it and adds the videos. */
    private fun verify(productId: String, purchaseToken: String) {
        activity.lifecycleScope.launch {
            try {
                val r = withContext(Dispatchers.IO) { api.verifyPurchase(productId, purchaseToken) }
                val left = r.optJSONObject("videos")?.optInt("left") ?: 0
                Toast.makeText(activity, "Thank you! You have $left video${if (left == 1) "" else "s"}.", Toast.LENGTH_LONG).show()
                onChanged()
            } catch (e: IOException) {
                showError(e.message ?: "The purchase could not be confirmed yet. Open the app again to retry.")
            }
        }
    }

    /** Purchases made while the app was closed, or whose confirmation failed, are checked again. */
    fun syncPurchases() {
        if (owner || !signedIn) return
        activity.lifecycleScope.launch {
            val cfg = config ?: loadConfig() ?: return@launch
            if (!cfg.optBoolean("billing_enabled")) return@launch
            for (p in billing().ownedPurchases()) {
                val id = p.products.firstOrNull() ?: continue
                if (id == cfg.optJSONObject("extra_product")?.optString("id") || !p.isAcknowledged) verify(id, p.purchaseToken)
            }
        }
    }

    private fun open(url: String) {
        try {
            activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (e: ActivityNotFoundException) {
            showError("No browser was found to open $url")
        }
    }

    fun close() {
        billing?.close()
    }
}
