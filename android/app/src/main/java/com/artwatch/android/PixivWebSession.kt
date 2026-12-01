package com.artwatch.android

import android.annotation.SuppressLint
import android.content.Context
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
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

internal fun pixivSessionToken(): String =
    CookieManager.getInstance().getCookie(PIXIV_ACCOUNT_URL).orEmpty()
        .split(';').asSequence().map(String::trim)
        .firstOrNull { it.startsWith("PHPSESSID=") }.orEmpty().substringAfter('=')

internal fun pixivAccountId(session: String): String = session.substringBefore('_')
    .takeIf { '_' in session && session.substringAfter('_').isNotEmpty() && it.matches(Regex("[0-9]*[1-9][0-9]*")) }
    .orEmpty()

private fun Uri.isPixivWebOrigin() =
    scheme == "https" && host == "www.pixiv.net" && port in listOf(-1, 443) && userInfo == null

// Chaquopy calls get from its worker thread. WebView stays on the Android main thread.
class PixivWebSession internal constructor(private val context: Context, private val uid: String) {
    private var browser: WebView? = null
    private var pageReady: CompletableDeferred<Boolean>? = null
    private var unusable = false

    fun get(url: String): String = runBlocking { read(url).toString() }

    internal suspend fun read(url: String): JSONObject = withContext(Dispatchers.Main.immediate) {
        val target = Uri.parse(url)
        require(target.isPixivWebOrigin() && target.path.orEmpty().startsWith("/ajax/") && target.fragment == null)
        if (pixivAccountId(pixivSessionToken()) != uid || uid.isEmpty()) return@withContext failure("session")
        if (unusable) return@withContext failure("network")
        try {
            val view = browser ?: open()
            val ready = pageReady ?: return@withContext failure("network")
            val result = withTimeoutOrNull(15_000) {
                if (ready.await()) request(view, url) else failure("network")
            }
            if (pixivAccountId(pixivSessionToken()) != uid) return@withContext failure("session")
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
                    val blocked = request.isForMainFrame && !request.url.isPixivWebOrigin()
                    if (blocked) ready.complete(false)
                    return blocked
                }
                override fun onPageFinished(view: WebView, url: String) {
                    ready.complete(view.url == url && Uri.parse(url).isPixivWebOrigin())
                }
                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (request.isForMainFrame) ready.complete(false)
                }
            }
            browser = this
            // Use a lightweight page on the same origin for requests using the normal cookie jar.
            loadUrl("$PIXIV_ORIGIN/robots.txt")
        }
    }

    private suspend fun request(view: WebView, url: String): JSONObject {
        if (view.url?.let(Uri::parse)?.isPixivWebOrigin() != true) return failure("session")
        val key = JSONObject.quote("artwatch_" + UUID.randomUUID())
        val target = JSONObject.quote(url)
        val started = evaluate(view, """
            (() => {
              if (location.origin !== '$PIXIV_ORIGIN') return false;
              fetch($target, {
                credentials: 'same-origin',
                redirect: 'manual',
                headers: {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
              }).then(async response => {
                const json = (response.headers.get('Content-Type') || '').includes('json');
                window[$key] = {
                  status: response.status,
                  retryAfter: response.headers.get('Retry-After'),
                  challenge: response.headers.get('cf-mitigated') === 'challenge',
                  body: json ? await response.text() : null
                };
              }).catch(() => { window[$key] = {failure: 'network'}; });
              return true;
            })()
        """.trimIndent())
        if (started != "true") return failure("network")
        while (true) {
            val result = evaluate(view, """
                (() => {
                  if (location.origin !== '$PIXIV_ORIGIN') return {failure: 'session'};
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
    }

    private fun failure(reason: String) = JSONObject().put("failure", reason)
}
