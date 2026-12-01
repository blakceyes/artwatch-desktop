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
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.security.MessageDigest
import java.security.SecureRandom

internal fun galleryCookie(header: String, name: String): String =
    header.split(';').asSequence().map(String::trim)
        .firstOrNull { it.substringBefore('=') == name }.orEmpty().substringAfter('=', "")

class LoginActivity : ComponentActivity() {
    private lateinit var web: WebView
    private lateinit var status: TextView
    private lateinit var verify: Button
    private lateinit var mode: String
    private var verifier = ""
    private var verifying = false
    private var lastPixivSession = ""
    private var galleryPublic = ""
    private var lastGalleryIdentity: List<String>? = null
    private var awaitingRestricted = false
    private var restrictedTimeout: Job? = null
    private val cookies get() = CookieManager.getInstance()

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = intent.getStringExtra("mode").orEmpty()
        if (mode !in setOf(WatchRuntime.PIXIV, WatchRuntime.OAUTH, WatchRuntime.PUBLIC, WatchRuntime.AO3, WatchRuntime.LOFTER) ||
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
                WatchRuntime.AO3 -> "请完成 AO3 要求的浏览器验证，再点「验证并保存」。"
                WatchRuntime.LOFTER -> "请登录 LOFTER，确认标签页能打开，再点「验证并保存」。"
                else -> getString(R.string.gallery_login_hint)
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
        if (mode == WatchRuntime.AO3) {
            controls.addView(Button(this).apply {
                text = "登录 AO3"
                setOnClickListener { web.loadUrl("$AO3_ORIGIN/users/login") }
            })
        }
        layout.addView(controls)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView, url: String) {
                    val page = Uri.parse(url)
                    if (view.url != url || !allowed(page)) return
                    when (mode) {
                        WatchRuntime.PIXIV -> if (page.host == "www.pixiv.net") verifyPixiv(automatic = true)
                        WatchRuntime.PUBLIC -> when {
                            awaitingRestricted && page.host == "exhentai.org" -> verifyRestricted()
                            !awaitingRestricted && page.host != "exhentai.org" -> verifyPublic(automatic = true)
                        }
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
        if (mode == WatchRuntime.LOFTER) cookies.setAcceptThirdPartyCookies(web, true)
        val target = when (mode) {
            WatchRuntime.PIXIV -> "https://accounts.pixiv.net/login?return_to=https%3A%2F%2Fwww.pixiv.net%2F"
            WatchRuntime.OAUTH -> oauthUrl()
            WatchRuntime.AO3, WatchRuntime.LOFTER -> null
            else -> FORUM_LOGIN
        }
        if (target != null) {
            web.loadUrl(target)
        } else {
            verify.isEnabled = false
            lifecycleScope.launch {
                try {
                    val url = withContext(Dispatchers.IO) { WatchRuntime.browserTarget(applicationContext, mode) }
                    if (allowed(Uri.parse(url))) web.loadUrl(url)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (error: Exception) {
                    status.text = watchError(error)
                } finally {
                    verify.isEnabled = true
                }
            }
        }
    }

    private fun allowed(uri: Uri): Boolean = uri.scheme == "https" &&
        (uri.port == -1 || uri.port == 443) && uri.userInfo == null &&
        uri.host in when (mode) {
            WatchRuntime.PUBLIC -> galleryHosts
            WatchRuntime.AO3 -> setOf("archiveofourown.org", "www.archiveofourown.org")
            WatchRuntime.LOFTER -> setOf("www.lofter.com", "lofter.com", "reg.163.com", "passport.163.com")
            else -> pixivHosts
        }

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

    private fun galleryIdentity(header: String): List<String>? {
        val member = galleryCookie(header, MEMBER)
        val hash = galleryCookie(header, HASH)
        if (!member.matches(Regex("[0-9]+")) || !hash.matches(Regex("[A-Za-z0-9_.~%+-]+"))) return null
        return listOf(member, hash)
    }

    private fun verifyPublic(automatic: Boolean) {
        if (verifying || awaitingRestricted || isFinishing || isDestroyed) return
        val header = sequenceOf(PUBLIC, FORUM_LOGIN)
            .map { cookies.getCookie(it).orEmpty() }
            .firstOrNull { galleryIdentity(it) != null }
        if (header == null) {
            if (!automatic) status.setText(R.string.gallery_login_needed)
            return
        }
        val identity = galleryIdentity(header)
        if (automatic && identity == lastGalleryIdentity) return
        lastGalleryIdentity = identity
        verifying = true
        verify.isEnabled = false
        status.setText(R.string.gallery_check_public)
        cookies.flush()
        lifecycleScope.launch {
            try {
                galleryPublic = withContext(Dispatchers.IO) {
                    WatchRuntime.savePublicGallery(applicationContext, header)
                }
                setResult(RESULT_OK)
                WatchJobs.run(applicationContext)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                status.text = watchError(error)
                return@launch
            } finally {
                verifying = false
                verify.isEnabled = true
            }
            openRestricted()
        }
    }

    private fun openRestricted() {
        if (verifying || awaitingRestricted) return
        val identity = galleryIdentity(galleryPublic)
        if (identity == null) {
            verifyPublic(automatic = false)
            return
        }
        if (galleryIdentity(cookies.getCookie(RESTRICTED).orEmpty()) != identity) {
            cookies.setCookie(RESTRICTED, "igneous=; Max-Age=0; Path=/; Secure")
            cookies.setCookie(RESTRICTED, "igneous=; Max-Age=0; Domain=exhentai.org; Path=/; Secure")
        }
        verify.isEnabled = false
        awaitingRestricted = true
        status.setText(R.string.gallery_opening_restricted)
        restrictedTimeout = lifecycleScope.launch {
            delay(20_000)
            verifyRestricted()
        }
        cookies.setCookie(RESTRICTED, "$MEMBER=${identity[0]}; Path=/; Secure; HttpOnly") {
            cookies.setCookie(RESTRICTED, "$HASH=${identity[1]}; Path=/; Secure; HttpOnly") {
                if (!isFinishing && !isDestroyed && awaitingRestricted) web.loadUrl("$RESTRICTED/")
            }
        }
    }

    private fun verifyRestricted() {
        if (verifying || galleryPublic.isEmpty() || isFinishing || isDestroyed) return
        awaitingRestricted = false
        restrictedTimeout?.cancel()
        restrictedTimeout = null
        val header = cookies.getCookie(RESTRICTED).orEmpty()
        verifying = true
        verify.isEnabled = false
        status.setText(R.string.gallery_check_restricted)
        lifecycleScope.launch {
            try {
                val result = withContext(Dispatchers.IO) {
                    WatchRuntime.saveRestrictedGallery(applicationContext, galleryPublic, header)
                }
                if (result == "已验证") {
                    WatchJobs.run(applicationContext)
                    setResult(RESULT_OK)
                    finish()
                } else {
                    status.text = getString(R.string.gallery_login_result, result)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                status.text = getString(R.string.gallery_login_result, watchError(error))
            } finally {
                verifying = false
                verify.isEnabled = true
            }
        }
    }

    private fun verifyWebsite() {
        when (mode) {
            WatchRuntime.PIXIV -> verifyPixiv(automatic = false)
            WatchRuntime.AO3 -> {
                cookies.flush()
                val browser = SiteWebSession(applicationContext)
                validate(mode, after = { browser.close() }) {
                    WatchRuntime.verifySource(applicationContext, WatchRuntime.AO3, "", browser)
                }
            }
            WatchRuntime.LOFTER -> {
                cookies.flush()
                val header = cookies.getCookie(LOFTER_TAG_SERVICE).orEmpty()
                validate(mode) { WatchRuntime.verifySource(applicationContext, WatchRuntime.LOFTER, header) }
            }
            else -> if (galleryPublic.isEmpty()) verifyPublic(automatic = false) else verifyRestricted()
        }
    }

    private fun verifyPixiv(automatic: Boolean) {
        if (verifying || isFinishing || isDestroyed) return
        val session = pixivSessionToken()
        val uid = pixivAccountId(session)
        if (uid.isEmpty()) {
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
            val browser = SiteWebSession(applicationContext, uid)
            try {
                val account = browser.read(PIXIV_ACCOUNT_URL)
                val worksUrl = "$PIXIV_ORIGIN/ajax/user/$uid/profile/all"
                val works = if (account.optInt("status") == 200) browser.read(worksUrl) else account
                withContext(Dispatchers.IO) {
                    WatchRuntime.saveWebPixiv(applicationContext, uid, account.toString(), works.toString())
                }
                WatchJobs.run(applicationContext)
                setResult(RESULT_OK)
                finish()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                status.text = watchError(error)
            } finally {
                browser.close()
                verifying = false
                verify.isEnabled = true
            }
        }
    }

    private fun validate(site: String, after: suspend () -> Unit = {}, check: () -> String) {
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
                after()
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
        const val FORUM_LOGIN = "https://forums.e-hentai.org/index.php?act=Login"
        const val MEMBER = "ipb_member_id"
        const val HASH = "ipb_pass_hash"
        const val PIXIV_HOME = "$PIXIV_ORIGIN/"
        const val b64Flags = Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP
        val pixivHosts = setOf("pixiv.net", "www.pixiv.net", "accounts.pixiv.net", "app-api.pixiv.net")
        val galleryHosts = setOf("e-hentai.org", "forums.e-hentai.org", "exhentai.org")
    }
}
