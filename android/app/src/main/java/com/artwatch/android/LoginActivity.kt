package com.artwatch.android

import android.annotation.SuppressLint
import android.net.Uri
import android.os.Bundle
import android.util.Base64
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.UUID
import kotlin.coroutines.resume

class LoginActivity : ComponentActivity() {
    private lateinit var web: WebView
    private lateinit var status: TextView
    private lateinit var verify: Button
    private lateinit var mode: String
    private var verifier = ""
    private var verifying = false
    private var lastPixivSession = ""
    private val cookies get() = CookieManager.getInstance()

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = intent.getStringExtra("mode").orEmpty()
        if (mode !in setOf(WatchRuntime.PIXIV, WatchRuntime.OAUTH, WatchRuntime.PUBLIC) ||
            mode == WatchRuntime.OAUTH && !WatchRuntime.oauthConfigured) {
            finish()
            return
        }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
        status = TextView(this).apply {
            text = when (mode) {
                WatchRuntime.OAUTH -> "完成 Pixiv 登录后会自动返回"
                WatchRuntime.PIXIV -> "请在此窗口登录。返回 Pixiv 主站后会自动验证。"
                else -> "请在站点登录，完成后点验证"
            }
            setPadding(24, 12, 24, 12)
        }
        layout.addView(status)
        val controls = LinearLayout(this)
        val back = Button(this).apply { text = "返回"; setOnClickListener { finish() } }
        controls.addView(back)
        verify = Button(this).apply { text = "验证并保存"; setOnClickListener { verifyWebsite() } }
        if (mode != WatchRuntime.OAUTH) controls.addView(verify)
        if (mode == WatchRuntime.PIXIV) {
            controls.addView(Button(this).apply {
                setText(R.string.pixiv_home)
                setOnClickListener { web.loadUrl(PIXIV_HOME) }
            })
        }
        if (mode == WatchRuntime.PUBLIC) {
            val restricted = Button(this).apply { text = "打开里站"; setOnClickListener { openRestricted() } }
            controls.addView(restricted)
        }
        layout.addView(controls)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView, url: String) {
                    if (mode != WatchRuntime.PIXIV) return
                    val page = Uri.parse(url)
                    if (view.url == url && allowed(page) && page.host == "www.pixiv.net") {
                        verifyPixiv(automatic = true)
                    }
                }

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val uri = request.url
                    if (!request.isForMainFrame) return uri.scheme != "https"
                    if (mode == WatchRuntime.OAUTH && uri.scheme == "pixiv" &&
                        uri.host == "account" && uri.path == "/login") {
                        val current = view.url?.let(Uri::parse)
                        val code = uri.getQueryParameter("code")
                        if (current?.scheme == "https" && current.host in pixivHosts && !code.isNullOrBlank() &&
                            uri.port == -1 && uri.userInfo == null && verifier.isNotBlank()) {
                            validate(WatchRuntime.OAUTH) { WatchRuntime.exchange(this@LoginActivity, code, verifier); "" }
                        }
                        return true
                    }
                    return !allowed(uri)
                }
            }
        }
        layout.addView(web, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(layout)
        cookies.setAcceptCookie(true)
        web.loadUrl(when (mode) {
            WatchRuntime.PIXIV -> "https://accounts.pixiv.net/login?return_to=https%3A%2F%2Fwww.pixiv.net%2F"
            WatchRuntime.OAUTH -> oauthUrl()
            else -> "$PUBLIC/home.php"
        })
    }

    private fun allowed(uri: Uri): Boolean = uri.scheme == "https" &&
        (uri.port == -1 || uri.port == 443) && uri.userInfo == null &&
        uri.host in (if (mode == WatchRuntime.PUBLIC) galleryHosts else pixivHosts)

    private fun oauthUrl(): String {
        val random = ByteArray(32).also { SecureRandom().nextBytes(it) }
        verifier = Base64.encodeToString(random, b64Flags)
        val hash = MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII))
        val challenge = Base64.encodeToString(hash, b64Flags)
        return Uri.parse("https://app-api.pixiv.net/web/v1/login").buildUpon()
            .appendQueryParameter("code_challenge", challenge)
            .appendQueryParameter("code_challenge_method", "S256")
            .appendQueryParameter("client", "pixiv-android").build().toString()
    }

    private fun openRestricted() {
        val header = cookies.getCookie(PUBLIC).orEmpty()
        val fields = header.split(';').map(String::trim).associate { it.substringBefore('=') to it.substringAfter('=', "") }
        val pair = listOf("ipb_member_id", "ipb_pass_hash").map { name -> name to fields[name].orEmpty() }
        if (pair.any { (_, value) -> value.isBlank() }) {
            status.setText(R.string.gallery_login_needed)
            return
        }
        val old = cookies.getCookie(RESTRICTED).orEmpty()
        if (pair.any { (name, value) -> old.split(';').none { it.trim() == "$name=$value" } }) {
            cookies.setCookie(RESTRICTED, "igneous=; Max-Age=0; Path=/; Secure")
        }
        val (member, hash) = pair
        cookies.setCookie(RESTRICTED, "${member.first}=${member.second}; Path=/; Secure; HttpOnly") {
            cookies.setCookie(RESTRICTED, "${hash.first}=${hash.second}; Path=/; Secure; HttpOnly") {
                if (!isFinishing && !isDestroyed) web.loadUrl("$RESTRICTED/")
            }
        }
    }

    private fun verifyWebsite() {
        if (mode == WatchRuntime.PIXIV) {
            verifyPixiv(automatic = false)
        } else {
            cookies.flush()
            val public = cookies.getCookie(PUBLIC).orEmpty()
            val restricted = cookies.getCookie(RESTRICTED).orEmpty()
            validate(mode) { WatchRuntime.saveGallery(this, public, restricted, true) }
        }
    }

    private fun verifyPixiv(automatic: Boolean) {
        if (verifying || isFinishing || isDestroyed) return
        val header = cookies.getCookie(PIXIV_HOME + "ajax/user/extra").orEmpty()
        val session = header.split(';').asSequence().map(String::trim)
            .firstOrNull { it.startsWith("PHPSESSID=") }.orEmpty().substringAfter('=')
        if (!pixivSession.matches(session)) {
            if (!automatic) status.setText(R.string.pixiv_session_pending)
            return
        }
        if (automatic && session == lastPixivSession) return
        lastPixivSession = session
        cookies.flush()
        verifying = true
        verify.isEnabled = false
        status.text = "正在验证后台访问…"
        lifecycleScope.launch {
            try {
                val blocked = withContext(Dispatchers.IO) { WatchRuntime.saveWebPixiv(this@LoginActivity, header) }
                if (blocked == null) {
                    WatchJobs.run(applicationContext)
                    setResult(RESULT_OK)
                    finish()
                } else if (confirmPixivInPage()) {
                    withContext(Dispatchers.IO) { WatchRuntime.noteWebOnlyPixiv(applicationContext) }
                    setResult(RESULT_OK)
                    status.text = getString(R.string.pixiv_web_only, blocked)
                } else {
                    status.text = getString(R.string.pixiv_background_refused, blocked)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                status.text = watchError(error)
            } finally {
                verifying = false
                verify.isEnabled = true
            }
        }
    }

    private suspend fun confirmPixivInPage(): Boolean {
        val current = web.url?.let(Uri::parse) ?: return false
        if (!allowed(current) || current.host != "www.pixiv.net") return false
        val key = JSONObject.quote("artwatch_" + UUID.randomUUID().toString())
        val started = evaluatePixivPage("""
            (() => {
                if (location.origin !== 'https://www.pixiv.net') return false;
                fetch('/ajax/user/extra', {
                    credentials: 'same-origin',
                    redirect: 'error',
                    headers: {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
                }).then(async response => {
                    if (!response.ok) return false;
                    const data = await response.json();
                    return data?.error === false && data.body != null &&
                        typeof data.body === 'object' && !Array.isArray(data.body);
                }).catch(() => false).then(valid => { window[$key] = valid; });
                return true;
            })()
        """.trimIndent())
        if (started != "true") return false
        return withTimeoutOrNull(12_000) {
            var result = "null"
            while (result == "null" && web.url?.let(Uri::parse)?.host == "www.pixiv.net") {
                result = evaluatePixivPage("""
                    (() => {
                        if (location.origin !== 'https://www.pixiv.net') return false;
                        const result = window[$key];
                        delete window[$key];
                        return result;
                    })()
                """.trimIndent())
                if (result == "null") delay(250)
            }
            result == "true"
        } ?: false
    }

    private suspend fun evaluatePixivPage(script: String): String = suspendCancellableCoroutine { continuation ->
        web.evaluateJavascript(script) { result ->
            if (continuation.isActive) continuation.resume(result ?: "null")
        }
    }

    private fun validate(site: String, check: () -> String) {
        if (verifying) return
        verifying = true
        verify.isEnabled = false
        status.text = "正在验证后台访问…"
        lifecycleScope.launch {
            try {
                val result = withContext(Dispatchers.IO) { check() }
                WatchJobs.run(applicationContext)
                if (site != WatchRuntime.PUBLIC || result == "已验证") {
                    setResult(RESULT_OK)
                    finish()
                } else {
                    setResult(RESULT_OK)
                    status.text = getString(R.string.gallery_login_result, result)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                status.text = watchError(error)
            } finally {
                verifying = false
                verify.isEnabled = true
            }
        }
    }

    override fun onDestroy() {
        if (::web.isInitialized) {
            (web.parent as? ViewGroup)?.removeView(web)
            web.destroy()
        }
        super.onDestroy()
    }

    private companion object {
        const val PUBLIC = "https://e-hentai.org"
        const val RESTRICTED = "https://exhentai.org"
        const val PIXIV_HOME = "https://www.pixiv.net/"
        const val b64Flags = Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP
        val pixivHosts = setOf("pixiv.net", "www.pixiv.net", "accounts.pixiv.net", "app-api.pixiv.net")
        val pixivSession = Regex("[0-9]*[1-9][0-9]*_.+")
        val galleryHosts = setOf("e-hentai.org", "forums.e-hentai.org", "exhentai.org")
    }
}
