package com.artwatch.android

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.lifecycleScope
import androidx.work.WorkManager
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date

class MainActivity : ComponentActivity() {
    private var snapshot by mutableStateOf<WatchState?>(null)
    private var labels by mutableStateOf(emptyMap<String, String>())
    private var error by mutableStateOf("")
    private var notificationsAllowed by mutableStateOf(false)
    private var selectedWork by mutableStateOf<Work?>(null)
    private var details by mutableStateOf<JSONObject?>(null)
    private var detailsError by mutableStateOf("")
    private val login = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { refresh() }
    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        refresh()
        runAction { WatchJobs.deliver(applicationContext) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        WatchJobs.schedule(this)
        val manager = WorkManager.getInstance(this)
        for (name in listOf("periodic-check", "requested-check")) {
            manager.getWorkInfosForUniqueWorkLiveData(name).observe(this) { refresh() }
        }
        setContent {
            val colors = if (isSystemInDarkTheme()) darkColorScheme(primary = Color(0xFF9BD5B7))
                         else lightColorScheme(primary = Color(0xFF31664F), background = Color(0xFFF9FAF7))
            MaterialTheme(colorScheme = colors) { Screen() }
        }
        openNotification(intent)
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openNotification(intent)
    }

    private fun openNotification(intent: Intent) {
        if (intent.action == "com.artwatch.android.OPEN_WORK") intent.data?.let { open(it.toString()) }
    }

    private fun open(url: String) {
        val uri = Uri.parse(url)
        val host = uri.host.orEmpty()
        val lofterPost = host.endsWith(".lofter.com") && uri.path.orEmpty().startsWith("/post/")
        if (uri.scheme != "https" || (!lofterPost && host !in setOf("www.pixiv.net", "e-hentai.org", "exhentai.org", "archiveofourown.org"))) return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, "没有可打开链接的浏览器", Toast.LENGTH_SHORT).show()
        }
    }

    private fun refresh() {
        lifecycleScope.launch {
            try {
                val (state, accounts) = withContext(Dispatchers.IO) {
                    WatchRuntime.state(applicationContext) to WatchRuntime.connectionLabels(applicationContext)
                }
                snapshot = state
                labels = accounts
                notificationsAllowed = WatchJobs.notificationsAllowed(this@MainActivity)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                error = watchError(failure)
            }
        }
    }

    private fun runAction(check: Boolean = false, complete: () -> Unit = {}, action: () -> Unit) {
        lifecycleScope.launch {
            try {
                withContext(Dispatchers.IO) { action() }
                if (check) WatchJobs.run(applicationContext)
                complete()
                refresh()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                error = watchError(failure)
            }
        }
    }

    private fun showDetails(work: Work) {
        selectedWork = work
        details = null
        detailsError = ""
        lifecycleScope.launch {
            try {
                val uid = withContext(Dispatchers.IO) {
                    if (work.site == WatchRuntime.PIXIV) WatchRuntime.browserUid(applicationContext) else ""
                }
                val browser = if (uid.isEmpty()) null else SiteWebSession(applicationContext, uid)
                val result = try {
                    withContext(Dispatchers.IO) { WatchRuntime.detail(applicationContext, work, browser, uid) }
                } finally {
                    browser?.close()
                }
                if (selectedWork == work) details = result
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                if (selectedWork == work) detailsError = watchError(failure)
            }
        }
    }

    private fun startLogin(mode: String) = login.launch(Intent(this, LoginActivity::class.java).putExtra("mode", mode))

    @OptIn(ExperimentalMaterial3Api::class)
    @Composable
    private fun Screen() {
        var tab by rememberSaveable { mutableIntStateOf(0) }
        var adding by rememberSaveable { mutableStateOf(false) }
        var remove by remember { mutableStateOf<Rule?>(null) }
        Scaffold(
            topBar = {
                Column {
                    TopAppBar(title = { Text("ArtWatch") })
                    TabRow(selectedTabIndex = tab) {
                        listOf("订阅", "更新记录", "设置").forEachIndexed { index, title ->
                            Tab(selected = tab == index, onClick = { tab = index }, text = { Text(title) })
                        }
                    }
                }
            },
            floatingActionButton = {
                if (tab == 0) FloatingActionButton(onClick = { adding = true }) { Text("添加订阅", Modifier.padding(horizontal = 16.dp)) }
            },
        ) { padding ->
            val state = snapshot
            if (state == null) {
                Text("正在加载…", Modifier.padding(padding).padding(20.dp))
            } else when (tab) {
                0 -> LazyColumn(
                    modifier = Modifier.padding(padding).fillMaxSize(),
                    contentPadding = PaddingValues(start = 16.dp, top = 16.dp, end = 16.dp, bottom = 96.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    item {
                        val label = when {
                            state.rules.none { !it.paused } -> "没有启用的订阅"
                            state.next == 0L -> "本轮检查尚未完成"
                            state.next > 0 -> "下次检查最早可于 ${formatDate(state.next)} 开始"
                            else -> "等待首次检查"
                        }
                        Text(label, style = MaterialTheme.typography.bodySmall)
                    }
                    items(state.rules, key = { it.id }) { rule ->
                        Card(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(rule.query, style = MaterialTheme.typography.titleMedium)
                                Text("${rule.site} · ${rule.kind}", style = MaterialTheme.typography.bodySmall)
                                Text(rule.status, style = MaterialTheme.typography.bodyMedium)
                                Row {
                                    TextButton(enabled = !rule.paused, onClick = {
                                        runAction(check = true) { WatchRuntime.update(applicationContext, rule.id, "check") }
                                    }) { Text("立即检查") }
                                    TextButton(onClick = {
                                        runAction(check = rule.paused) {
                                            WatchRuntime.update(applicationContext, rule.id, if (rule.paused) "resume" else "pause")
                                        }
                                    }) { Text(if (rule.paused) "恢复" else "暂停") }
                                    TextButton(onClick = { remove = rule }) { Text("删除") }
                                }
                            }
                        }
                    }
                }
                1 -> LazyColumn(
                    modifier = Modifier.padding(padding).fillMaxSize(),
                    contentPadding = PaddingValues(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    if (state.history.isEmpty()) item { Text("还没有发现新作品") }
                    items(state.history, key = { "${it.site}:${it.id}" }) { work ->
                        Card(onClick = { showDetails(work) }, modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                Text(work.title, style = MaterialTheme.typography.titleMedium)
                                Text("${work.site} · ${formatDate(work.found)}", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
                else -> Settings(state, Modifier.padding(padding))
            }
        }
        if (adding) AddDialog { adding = false }
        remove?.let { rule ->
            AlertDialog(onDismissRequest = { remove = null }, title = { Text("删除订阅") },
                text = { Text(rule.query) }, dismissButton = { TextButton(onClick = { remove = null }) { Text("取消") } },
                confirmButton = { TextButton(onClick = {
                    remove = null
                    runAction { WatchRuntime.update(applicationContext, rule.id, "delete") }
                }) { Text("删除") } })
        }
        selectedWork?.let { WorkDialog(it) }
        if (error.isNotEmpty()) {
            AlertDialog(onDismissRequest = { error = "" }, text = { Text(error) },
                confirmButton = { TextButton(onClick = { error = "" }) { Text("确定") } })
        }
    }

    @Composable
    private fun Settings(state: WatchState, modifier: Modifier) {
        var minutes by remember(state.interval) { mutableStateOf(state.interval.toString()) }
        Column(modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("后台检查", style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(value = minutes, onValueChange = { minutes = it.filter(Char::isDigit).take(4) },
                label = { Text("检查间隔（分钟）") }, supportingText = { Text("15–1440 分钟 · 系统休眠时可能延后") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), singleLine = true)
            Button(enabled = (minutes.toIntOrNull() ?: 0) in 15..1440 && minutes != state.interval.toString(),
                onClick = { runAction(check = true) { WatchRuntime.interval(applicationContext, minutes.toInt()) } }) { Text("保存间隔") }
            Text(if (notificationsAllowed) "作品更新通知已开启" else "作品更新通知未开启")
            if (!notificationsAllowed) {
                Button(onClick = {
                    if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
                        android.content.pm.PackageManager.PERMISSION_GRANTED) {
                        notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                    } else if (Build.VERSION.SDK_INT >= 26) {
                        startActivity(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, packageName))
                    } else {
                        startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:$packageName")))
                    }
                }) { Text("开启通知") }
            }
            Text("站点账号", style = MaterialTheme.typography.titleMedium)
            for (site in listOf(WatchRuntime.PIXIV, WatchRuntime.PUBLIC, WatchRuntime.RESTRICTED)) {
                Text("$site · ${labels[site] ?: "正在读取"}")
            }
            Row {
                TextButton(onClick = { startLogin(WatchRuntime.PIXIV) }) { Text("登录 Pixiv") }
                TextButton(onClick = { runAction(check = true) { WatchRuntime.clear(applicationContext, WatchRuntime.PIXIV) } }) { Text("清除连接") }
            }
            if (WatchRuntime.oauthConfigured) {
                TextButton(onClick = { startLogin(WatchRuntime.OAUTH) }) { Text("Pixiv 应用授权") }
            }
            Row {
                TextButton(onClick = { startLogin(WatchRuntime.PUBLIC) }) { Text("登录画廊账号") }
                TextButton(onClick = { runAction(check = true) { WatchRuntime.clear(applicationContext, WatchRuntime.PUBLIC) } }) { Text("清除连接") }
            }
            for ((site, action) in listOf(WatchRuntime.AO3 to "连接 AO3", WatchRuntime.LOFTER to "登录 LOFTER")) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("$site · ${labels[site] ?: "正在读取"}")
                    TextButton(onClick = { startLogin(site) }) { Text(action) }
                    TextButton(onClick = { runAction(check = true) { WatchRuntime.clear(applicationContext, site) } }) { Text("清除") }
                }
            }
        }
    }

    @OptIn(ExperimentalLayoutApi::class)
    @Composable
    private fun AddDialog(dismiss: () -> Unit) {
        var site by remember { mutableStateOf("Pixiv") }
        var kind by remember { mutableStateOf("作者") }
        var query by remember(site, kind) { mutableStateOf("") }
        var tags by remember(site, kind) { mutableStateOf(emptyList<String>()) }
        var suggestions by remember { mutableStateOf(emptyList<String>()) }
        var saving by remember { mutableStateOf(false) }
        val sites = listOf("Pixiv", "E-Hentai", "ExHentai", "E-Hentai + ExHentai", "AO3", "LOFTER")
        LaunchedEffect(site, kind, query) {
            suggestions = emptyList()
            val word = query.trim()
            if (kind != "标签组合" || word.isEmpty()) return@LaunchedEffect
            delay(350)
            try {
                suggestions = withContext(Dispatchers.IO) {
                    WatchRuntime.suggestions(applicationContext, site, word)
                }.take(5)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                // The entered query can still be submitted.
            }
        }
        AlertDialog(onDismissRequest = dismiss, title = { Text("添加订阅") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    for (pair in sites.chunked(2)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            pair.forEach { value ->
                                FilterChip(selected = site == value, onClick = {
                                    site = value
                                    if (kind !in subscriptionKinds(value)) kind = "作者"
                                }, label = { Text(if (value == "E-Hentai + ExHentai") "两处画廊" else value) })
                            }
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        subscriptionKinds(site).forEach { value ->
                            FilterChip(selected = kind == value, onClick = { kind = value }, label = { Text(value) })
                        }
                    }
                    if (kind != "全部新作") {
                        val hint = when {
                            site == "AO3" && kind == "标签" -> "标签名、标签页或 Atom 链接"
                            site == "LOFTER" && kind == "标签" -> "标签名、标签页或 RSSHub 链接"
                            site == "AO3" -> "用户名或作者主页"
                            site == "LOFTER" -> "域名前缀或博主主页"
                            kind == "标签组合" -> "站内标签或查询"
                            site == "Pixiv" -> "画师 ID 或主页"
                            else -> "画师标签"
                        }
                        OutlinedTextField(value = query, onValueChange = { query = it }, label = { Text(hint) }, singleLine = true)
                    }
                    if (kind == "标签组合") {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            tags.forEach { tag ->
                                FilterChip(selected = true, onClick = { tags = tags - tag }, label = { Text("$tag ×") })
                            }
                        }
                        suggestions.forEach { value ->
                            TextButton(onClick = {
                                val selected = if (site == "Pixiv") value else {
                                    val namespace = value.substringBefore(':')
                                    val name = value.substringAfter(':')
                                    if (' ' in name) "$namespace:\"$name\$\"" else "$namespace:$name\$"
                                }
                                tags = (tags + selected).distinct()
                                query = ""
                            }) { Text(value) }
                        }
                    }
                }
            }, dismissButton = { TextButton(onClick = dismiss) { Text("取消") } },
            confirmButton = {
                Button(enabled = !saving && (query.isNotBlank() || tags.isNotEmpty() || kind == "全部新作"), onClick = {
                    saving = true
                    val subscription = (tags + query.trim()).filter(String::isNotEmpty).joinToString(" ")
                    lifecycleScope.launch {
                        try {
                            withContext(Dispatchers.IO) { WatchRuntime.add(applicationContext, site, kind, subscription) }
                            WatchJobs.run(applicationContext)
                            dismiss()
                            refresh()
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (failure: Exception) {
                            error = watchError(failure)
                        } finally {
                            saving = false
                        }
                    }
                }) { Text("添加") }
            })
    }

    @Composable
    private fun WorkDialog(work: Work) {
        val clipboard = LocalClipboardManager.current
        val data = details
        val tags = data?.optJSONArray("tags")?.let { rows ->
            List(rows.length()) { rows.getString(it) }.joinToString(" · ")
        }.orEmpty()
        AlertDialog(onDismissRequest = { selectedWork = null }, title = { Text(work.title) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("${work.site} · ${formatDate(work.found)}")
                    if (data != null) {
                        if (!data.isNull("author")) Text("作者：${data.getString("author")}")
                        if (!data.isNull("pages")) Text("页数：${data.getInt("pages")}")
                        if (tags.isNotEmpty()) {
                            Text(tags)
                            TextButton(onClick = { clipboard.setText(AnnotatedString(tags)) }) { Text("复制标签") }
                        }
                    } else if (detailsError.isNotEmpty()) {
                        Text(detailsError)
                        TextButton(onClick = { showDetails(work) }) { Text("重试详情") }
                    } else Text("正在读取详情…")
                }
            },
            dismissButton = { TextButton(onClick = { selectedWork = null }) { Text("关闭") } },
            confirmButton = { TextButton(onClick = { open(work.url) }) { Text("打开作品") } })
    }
}

private fun subscriptionKinds(site: String) = when (site) {
    "Pixiv" -> listOf("作者", "标签组合")
    "AO3", "LOFTER" -> listOf("作者", "标签")
    else -> listOf("作者", "标签组合", "全部新作")
}

private fun formatDate(seconds: Long) =
    DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(seconds * 1000))
