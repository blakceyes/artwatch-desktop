package com.artwatch.android

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal data class Rule(val id: Int, val site: String, val kind: String, val query: String, val paused: Boolean, val status: String)
internal data class Work(val site: String, val id: String, val title: String, val url: String, val found: Long)
internal data class WatchState(val rules: List<Rule>, val history: List<Work>, val interval: Int, val next: Long)

internal fun watchError(error: Exception): String {
    val message = error.message.orEmpty()
    if (error is PyException) {
        val detail = message.substringAfter("ValueError: ", "")
        if (detail.firstOrNull()?.let { it in '\u4e00'..'\u9fff' } == true ||
            listOf("Pixiv ", "AO3 ", "LOFTER ").any(detail::startsWith)) {
            return detail.lineSequence().first()
        }
    }
    return "操作失败，请检查网络或重试"
}

private class CredentialVault(context: Context) {
    private val prefs = context.getSharedPreferences("account_sessions", Context.MODE_PRIVATE)
    private val alias = "artwatch-session-v1"

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build())
            generateKey()
        }
    }

    fun get(name: String): String {
        val sealed = prefs.getString(name, null) ?: return ""
        return try {
            val (iv, data) = sealed.split(':', limit = 2)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
            cipher.updateAAD(name.toByteArray())
            cipher.doFinal(Base64.decode(data, Base64.NO_WRAP)).decodeToString()
        } catch (_: GeneralSecurityException) {
            ""
        }
    }

    fun save(vararg values: Pair<String, String>) {
        val editor = prefs.edit()
        for ((name, value) in values) {
            if (value.isEmpty()) {
                editor.remove(name)
                continue
            }
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key())
            cipher.updateAAD(name.toByteArray())
            val iv = Base64.encodeToString(cipher.iv, Base64.NO_WRAP)
            val data = Base64.encodeToString(cipher.doFinal(value.toByteArray()), Base64.NO_WRAP)
            editor.putString(name, "$iv:$data")
        }
        if (!editor.commit()) throw IOException("Cannot save credentials")
    }
}

internal object WatchRuntime {
    const val PIXIV = "Pixiv"
    const val PUBLIC = "E-Hentai"
    const val RESTRICTED = "ExHentai"
    const val OAUTH = "PixivOAuth"
    const val AO3 = "AO3"
    const val LOFTER = "LOFTER"
    private const val PIXIV_UID = "PixivWebUid"
    private const val PIXIV_WEB_ONLY = "PixivWebOnly"
    private const val PIXIV_BROWSER_UID = "PixivBrowserUid"
    private const val RESTRICTED_STATUS = "restricted-status"
    val oauthConfigured get() = BuildConfig.PIXIV_CLIENT_ID.isNotBlank() && BuildConfig.PIXIV_CLIENT_SECRET.isNotBlank()

    @Synchronized private fun python(context: Context): Python {
        if (!Python.isStarted()) Python.start(AndroidPlatform(context.applicationContext))
        return Python.getInstance()
    }

    private fun mobile(context: Context, method: String, vararg args: Any?): PyObject? {
        val path = context.getDatabasePath("watch.sqlite3")
        path.parentFile?.mkdirs()
        // Chaquopy represents a successful Python None return as Java null.
        return python(context).getModule("mobile").callAttr(method, path.absolutePath, *args)
    }

    private fun mobileResult(context: Context, method: String, vararg args: Any?): PyObject =
        checkNotNull(mobile(context, method, *args)) { "Python did not return a value for $method" }

    private fun accounts(context: Context, method: String, vararg args: Any): PyObject =
        python(context).getModule("mobile_accounts").callAttr(method, *args)

    private fun syncSystemProxy(context: Context) {
        val proxy = context.getSystemService(ConnectivityManager::class.java).defaultProxy
        val host = proxy?.host.orEmpty()
        val port = proxy?.port ?: -1
        val address = if (':' in host && !host.startsWith("[")) "[$host]" else host
        val environment = checkNotNull(python(context).getModule("os")["environ"])
        for (name in listOf("http_proxy", "https_proxy")) {
            if (host.isNotBlank() && port in 1..65535) {
                environment.callAttr("__setitem__", name, "http://$address:$port")
            } else {
                environment.callAttr("pop", name, "")
            }
        }
    }

    @Synchronized fun state(context: Context): WatchState {
        val result = JSONObject(mobileResult(context, "state").toString())
        val rules = result.getJSONArray("rules").let { rows ->
            List(rows.length()) { index ->
                val row = rows.getJSONObject(index)
                Rule(row.getInt("id"), row.getString("site"), row.getString("kind"), row.getString("query"),
                    row.getInt("paused") != 0, row.getString("status"))
            }
        }
        return WatchState(rules, works(result.getJSONArray("history")), result.getInt("interval"), result.getLong("next"))
    }

    @Synchronized fun add(context: Context, site: String, kind: String, query: String) {
        mobile(context, "add", site, kind, query)
    }

    @Synchronized fun update(context: Context, id: Int, action: String) {
        mobile(context, "update", id, action, CredentialVault(context).get(OAUTH).isNotEmpty())
    }

    @Synchronized fun interval(context: Context, minutes: Int) {
        mobile(context, "set_interval", minutes)
    }

    @Synchronized fun suggestions(context: Context, site: String, word: String): List<String> {
        syncSystemProxy(context)
        return python(context).getModule("sources").callAttr("suggest", site, word).asList()
            .map { it.toString() }.distinct()
    }

    @Synchronized fun connectionLabels(context: Context): Map<String, String> {
        val vault = CredentialVault(context)
        return mapOf(
            PIXIV to when {
                vault.get(OAUTH).isNotEmpty() -> "已连接 · 应用授权"
                vault.get(PIXIV_BROWSER_UID).isNotEmpty() -> "已连接 · Pixiv 网页会话"
                vault.get(PIXIV_WEB_ONLY).isNotEmpty() -> "网页已登录 · 后台访问受限"
                vault.get(PIXIV).isNotEmpty() -> "已连接 · 网页登录"
                else -> "未连接"
            },
            PUBLIC to if (vault.get(PUBLIC).isNotEmpty()) "已连接" else "未连接",
            RESTRICTED to if (vault.get(RESTRICTED).isNotEmpty()) "已连接"
                          else vault.get(RESTRICTED_STATUS).ifBlank { "未验证" },
            AO3 to if (vault.get(AO3).isNotEmpty()) "已验证" else "未连接",
            LOFTER to if (vault.get(LOFTER).isNotEmpty()) "已验证" else "未连接",
        )
    }

    @Synchronized fun browserTarget(context: Context, site: String): String =
        mobileResult(context, "browser_target", site).toString()

    @Synchronized fun verifySource(context: Context, site: String, header: String, browser: SiteWebSession? = null): String {
        syncSystemProxy(context)
        val verified = mobileResult(context, "verify_source", site, header, browser).toString()
        CredentialVault(context).save(site to verified)
        mobile(context, "source_session_changed", site)
        return "已验证"
    }

    @Synchronized fun saveWebPixiv(context: Context, uid: String, accountResult: String, worksResult: String) {
        python(context).getModule("mobile_accounts").callAttr("verify_pixiv_browser", accountResult, worksResult, uid)
        val vault = CredentialVault(context)
        val oldUid = vault.get(PIXIV_BROWSER_UID).ifBlank { vault.get(PIXIV_UID) }
        val changed = uid != oldUid || vault.get(OAUTH).isNotEmpty()
        vault.save(PIXIV_BROWSER_UID to uid, PIXIV to "", PIXIV_UID to "", PIXIV_WEB_ONLY to "", OAUTH to "")
        mobile(context, "session_changed", PIXIV, changed)
    }

    @Synchronized fun browserUid(context: Context) = CredentialVault(context).get(PIXIV_BROWSER_UID)

    @Synchronized fun savePublicGallery(context: Context, header: String): String {
        syncSystemProxy(context)
        val vault = CredentialVault(context)
        val verified = accounts(context, "verify_gallery_public", header).toString()
        val previous = vault.get(PUBLIC)
        val accountChanged = galleryCookie(previous, "ipb_member_id") != galleryCookie(verified, "ipb_member_id")
        val identityChanged = accountChanged || galleryCookie(previous, "ipb_pass_hash") != galleryCookie(verified, "ipb_pass_hash")
        if (identityChanged) {
            vault.save(PUBLIC to verified, RESTRICTED to "", RESTRICTED_STATUS to "")
            if (accountChanged) mobile(context, "session_changed", RESTRICTED, true)
        } else {
            vault.save(PUBLIC to verified)
        }
        mobile(context, "session_changed", PUBLIC, accountChanged)
        return verified
    }

    @Synchronized fun saveRestrictedGallery(context: Context, public: String, header: String): String {
        syncSystemProxy(context)
        val vault = CredentialVault(context)
        if (vault.get(PUBLIC) != public) return "表站会话已变更，请重试"
        val result = JSONObject(accounts(context, "verify_gallery_restricted", public, header).toString())
        val status = result.getString("status")
        val verified = result.getString(RESTRICTED)
        vault.save(RESTRICTED to verified, RESTRICTED_STATUS to status)
        if (verified.isNotEmpty()) mobile(context, "session_changed", RESTRICTED, false)
        return status
    }

    @Synchronized fun clear(context: Context, site: String) {
        val vault = CredentialVault(context)
        if (site == PIXIV) {
            vault.save(PIXIV to "", PIXIV_UID to "", PIXIV_WEB_ONLY to "", PIXIV_BROWSER_UID to "", OAUTH to "")
            mobile(context, "session_changed", PIXIV, true)
        } else if (site == AO3 || site == LOFTER) {
            vault.save(site to "")
            mobile(context, "source_session_changed", site)
        } else {
            vault.save(PUBLIC to "", RESTRICTED to "", RESTRICTED_STATUS to "")
            mobile(context, "session_changed", PUBLIC, true)
            mobile(context, "session_changed", RESTRICTED, true)
        }
    }

    private fun tokenResponse(context: Context, value: String, verifier: String): JSONObject {
        val response = JSONObject(accounts(context, "exchange_token", BuildConfig.PIXIV_CLIENT_ID,
            BuildConfig.PIXIV_CLIENT_SECRET, value, verifier).toString())
        response.put("expires_at", System.currentTimeMillis() / 1000 + response.getLong("expires_in"))
        return response
    }

    @Synchronized fun exchange(context: Context, code: String, verifier: String) {
        syncSystemProxy(context)
        val response = tokenResponse(context, code, verifier)
        CredentialVault(context).save(OAUTH to response.toString(), PIXIV to "", PIXIV_UID to "",
            PIXIV_WEB_ONLY to "", PIXIV_BROWSER_UID to "")
        mobile(context, "session_changed", PIXIV, true)
    }

    private fun accessToken(context: Context, vault: CredentialVault): String {
        val session = vault.get(OAUTH)
        if (session.isEmpty()) return ""
        val value = JSONObject(session)
        if (value.getLong("expires_at") > System.currentTimeMillis() / 1000 + 60) {
            return value.getString("access_token")
        }
        val refreshed = tokenResponse(context, value.getString("refresh_token"), "")
        vault.save(OAUTH to refreshed.toString())
        return refreshed.getString("access_token")
    }

    @Synchronized fun step(context: Context, browser: SiteWebSession?, browserUid: String, ao3Browser: SiteWebSession): Long {
        syncSystemProxy(context)
        val vault = CredentialVault(context)
        var authError = ""
        val token = try {
            accessToken(context, vault)
        } catch (error: Exception) {
            authError = watchError(error)
            ""
        }
        if (browserUid != vault.get(PIXIV_BROWSER_UID)) return -1
        return mobileResult(context, "step", vault.get(PIXIV), vault.get(PUBLIC), vault.get(RESTRICTED), token,
            authError, browser, vault.get(LOFTER), ao3Browser.takeIf { vault.get(AO3).isNotEmpty() }).toLong()
    }

    @Synchronized fun detail(context: Context, work: Work, browser: SiteWebSession?, browserUid: String): JSONObject {
        syncSystemProxy(context)
        val vault = CredentialVault(context)
        val token = if (work.site == PIXIV) accessToken(context, vault) else ""
        if (work.site == PIXIV && browserUid != vault.get(PIXIV_BROWSER_UID)) throw IllegalStateException()
        return JSONObject(mobileResult(context, "detail", work.site, work.id, vault.get(work.site), token, browser).toString())
    }

    @Synchronized fun pending(context: Context): List<Work> = works(JSONArray(mobileResult(context, "pending").toString()))

    @Synchronized fun delivered(context: Context, work: Work) {
        mobile(context, "mark_delivered", work.site, work.id)
    }

    private fun works(rows: JSONArray) = List(rows.length()) { index ->
        val row = rows.getJSONObject(index)
        Work(row.getString("site"), row.getString("work"), row.getString("title"),
             row.getString("url"), row.getLong("found"))
    }
}

internal object WatchJobs {
    private val network = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
    private const val channel = "new_works"

    fun schedule(context: Context) {
        val request = PeriodicWorkRequestBuilder<WatchWorker>(15, TimeUnit.MINUTES)
            .setConstraints(network).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork("periodic-check", ExistingPeriodicWorkPolicy.KEEP, request)
    }

    fun run(context: Context) {
        val request = OneTimeWorkRequestBuilder<WatchWorker>()
            .setConstraints(network)
            .setBackoffCriteria(BackoffPolicy.LINEAR, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork("requested-check", ExistingWorkPolicy.APPEND_OR_REPLACE, request)
    }

    fun notificationsAllowed(context: Context): Boolean {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(channel, "作品更新", NotificationManager.IMPORTANCE_DEFAULT))
            if (manager.getNotificationChannel(channel).importance == NotificationManager.IMPORTANCE_NONE) return false
        }
        return (Build.VERSION.SDK_INT < 33 || ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED) && manager.areNotificationsEnabled()
    }

    @Synchronized fun deliver(context: Context) {
        if (!notificationsAllowed(context)) return
        val manager = NotificationManagerCompat.from(context)
        for (work in WatchRuntime.pending(context)) {
            val key = "${work.site}:${work.id}"
            val open = Intent(context, MainActivity::class.java)
                .setAction("com.artwatch.android.OPEN_WORK")
                .setData(android.net.Uri.parse(work.url))
            val tap = PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE)
            val notification = NotificationCompat.Builder(context, channel)
                .setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle(work.title)
                .setContentText("${work.site} · 新作品")
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(tap)
                .build()
            try {
                manager.notify(key, 1, notification)
            } catch (_: SecurityException) {
                return
            }
            WatchRuntime.delivered(context, work)
        }
    }
}

class WatchWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
        try {
            val stop = android.os.SystemClock.elapsedRealtime() + 100_000
            var next = -1L
            var uid = ""
            var browser: SiteWebSession? = null
            val ao3Browser = SiteWebSession(applicationContext)
            // Both workers share the same database and per-site cooldown.
            workerLock.lock()
            try {
                while (android.os.SystemClock.elapsedRealtime() < stop) {
                    val currentUid = WatchRuntime.browserUid(applicationContext)
                    if (currentUid != uid) {
                        browser?.close()
                        uid = currentUid
                        browser = if (uid.isEmpty()) null else SiteWebSession(applicationContext, uid)
                    }
                    next = WatchRuntime.step(applicationContext, browser, uid, ao3Browser)
                    WatchJobs.deliver(applicationContext)
                    val wait = (next - System.currentTimeMillis() / 1000).coerceAtLeast(1)
                    if (next > 0 && wait > 45) break
                    if (next > 0) delay(wait * 1000)
                }
            } finally {
                try {
                    browser?.close()
                    ao3Browser.close()
                } finally {
                    workerLock.unlock()
                }
            }
            val now = System.currentTimeMillis() / 1000
            if ((next == -1L || next in now..(now + 45)) && runAttemptCount < 8) Result.retry()
            else Result.success()
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            if (runAttemptCount < 3) Result.retry() else Result.failure()
        }
    }

    private companion object {
        val workerLock = kotlinx.coroutines.sync.Mutex()
    }
}
