package com.artwatch.android

import android.annotation.SuppressLint
import android.content.Context
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.util.UUID
import kotlin.coroutines.resume

internal const val PIXIV_ORIGIN = "https://www.pixiv.net"
internal const val PIXIV_ACCOUNT_URL = "$PIXIV_ORIGIN/ajax/user/extra"
internal const val AO3_ORIGIN = "https://archiveofourown.org"
internal const val LOFTER_TAG_SERVICE = "https://www.lofter.com/dwr/call/plaincall/TagBean.search.dwr"

internal fun pixivSessionToken(): String =
    CookieManager.getInstance().getCookie(PIXIV_ACCOUNT_URL).orEmpty()
        .split(';').asSequence().map(String::trim)
        .firstOrNull { it.startsWith("PHPSESSID=") }.orEmpty().substringAfter('=')

internal fun pixivAccountId(session: String): String = session.substringBefore('_')
    .takeIf { '_' in session && session.substringAfter('_').isNotEmpty() && it.matches(Regex("[0-9]*[1-9][0-9]*")) }
    .orEmpty()

private fun Uri.isWebOrigin(origin: String) =
    scheme == "https" && host == Uri.parse(origin).host && port in listOf(-1, 443) && userInfo == null

// Chaquopy calls get from its worker thread. WebView stays on the Android main thread.
class SiteWebSession internal constructor(private val context: Context, private val uid: String? = null) {
    private val origin = if (uid == null) AO3_ORIGIN else PIXIV_ORIGIN
    private var browser: WebView? = null
    private var pageReady: CompletableDeferred<Boolean>? = null
    private var pageError: JSONObject? = null
    private var unusable = false

    fun get(url: String): String = runBlocking { read(url).toString() }

    internal suspend fun read(url: String): JSONObject = withContext(Dispatchers.Main.immediate) {
        val target = Uri.parse(url)
        require(target.isWebOrigin(origin) && target.fragment == null)
        if (uid != null) {
            require(target.path.orEmpty().startsWith("/ajax/"))
            if (!pixivSessionValid()) return@withContext failure("session")
        }
        if (unusable) return@withContext failure("network")
        try {
            val view = browser ?: open()
            val ready = pageReady ?: return@withContext failure("network")
            val result = withTimeoutOrNull(15_000) {
                if (ready.await()) request(view, url) else pageError ?: failure("network")
            }
            if (uid != null && !pixivSessionValid()) return@withContext failure("session")
            if (result != null) return@withContext result
            unusable = true
            failure("network")
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            unusable = true
            failure("network")
        }
    }

    private fun pixivSessionValid() = !uid.isNullOrEmpty() && pixivAccountId(pixivSessionToken()) == uid

    @SuppressLint("SetJavaScriptEnabled")
    private fun open(): WebView {
        val ready = CompletableDeferred<Boolean>()
        pageReady = ready
        return WebView(context).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.loadsImagesAutomatically = false
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val blocked = request.isForMainFrame && !request.url.isWebOrigin(origin)
                    if (blocked) ready.complete(false)
                    return blocked
                }
                override fun onPageFinished(view: WebView, url: String) {
                    ready.complete(view.url == url && Uri.parse(url).isWebOrigin(origin))
                }
                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (request.isForMainFrame) ready.complete(false)
                }
                override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, error: WebResourceResponse) {
                    if (uid != null || !request.isForMainFrame) return
                    val headers = error.responseHeaders.orEmpty()
                    pageError = JSONObject().put("status", error.statusCode).put("url", request.url.toString())
                        .put("challenge", headers.entries.any { (name, value) ->
                            name.equals("cf-mitigated", ignoreCase = true) && value.equals("challenge", ignoreCase = true)
                        }).put("retryAfter", headers.entries.firstOrNull { it.key.equals("Retry-After", true) }?.value)
                    ready.complete(false)
                }
            }
            browser = this
            // Use a lightweight page on the same origin for requests using the normal cookie jar.
            loadUrl(if (uid == null) "$AO3_ORIGIN/" else "$PIXIV_ORIGIN/robots.txt")
        }
    }

    private suspend fun request(view: WebView, url: String): JSONObject {
        if (view.url?.let(Uri::parse)?.isWebOrigin(origin) != true) return failure("session")
        val key = JSONObject.quote("artwatch_" + UUID.randomUUID())
        val target = JSONObject.quote(url)
        val options = if (uid == null) "credentials: 'same-origin'" else """
            credentials: 'same-origin', redirect: 'manual',
            headers: {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
        """.trimIndent()
        val readBody = if (uid == null) "await response.text()" else "json ? await response.text() : null"
        val started = evaluate(view, """
            (() => {
              if (location.origin !== '$origin') return false;
              fetch($target, {$options}).then(async response => {
                const json = (response.headers.get('Content-Type') || '').includes('json');
                window[$key] = {
                  status: response.status,
                  url: response.url,
                  retryAfter: response.headers.get('Retry-After'),
                  challenge: response.headers.get('cf-mitigated') === 'challenge',
                  body: $readBody
                };
              }).catch(() => { window[$key] = {failure: 'network'}; });
              return true;
            })()
        """.trimIndent())
        if (started != "true") return failure("network")
        while (true) {
            val result = evaluate(view, """
                (() => {
                  if (location.origin !== '$origin') return {failure: 'session'};
                  const result = window[$key];
                  delete window[$key];
                  return result;
                })()
            """.trimIndent())
            if (result != "null") return JSONObject(result)
            delay(200)
        }
    }

    private suspend fun evaluate(view: WebView, script: String): String = suspendCancellableCoroutine { continuation ->
        view.evaluateJavascript(script) { result ->
            if (continuation.isActive) continuation.resume(result ?: "null")
        }
    }

    internal suspend fun close() = withContext(NonCancellable + Dispatchers.Main.immediate) {
        browser?.destroy()
        browser = null
        pageReady = null
        pageError = null
    }

    private fun failure(reason: String) = JSONObject().put("failure", reason)
}
