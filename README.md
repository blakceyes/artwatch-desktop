# ArtWatch

**Pixiv、E-Hentai、ExHentai、AO3 与 LOFTER 新作品订阅工具。**

ArtWatch 支持 Windows 桌面和 Android。订阅画师、作者、标签组合或全部新作后，应用会自动检查更新，通过桌面弹窗、提示音或系统通知提醒你，并保存可回看、可打开原作品的更新历史。

[![GitHub Release](https://img.shields.io/github/v/release/blakceyes/artwatch-desktop)](https://github.com/blakceyes/artwatch-desktop/releases)
[![Windows x64](https://img.shields.io/badge/Windows-x64-0078D6)](https://github.com/blakceyes/artwatch-desktop/releases/latest/download/ArtWatch-Windows-x64.zip)
[![Android 7.0+](https://img.shields.io/badge/Android-7.0%2B-3DDC84)](https://github.com/blakceyes/artwatch-desktop/releases/latest/download/ArtWatch-Android-debug.apk)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB)](https://www.python.org/)

[下载 Windows 版](https://github.com/blakceyes/artwatch-desktop/releases/latest/download/ArtWatch-Windows-x64.zip) · [下载 Android 预览版](https://github.com/blakceyes/artwatch-desktop/releases/latest/download/ArtWatch-Android-debug.apk) · [快速开始](#快速开始) · [常见问题](#常见问题) · [English Overview](#english-overview)

> **首次检查不会把已有作品当作更新。** ArtWatch 会先记录当前结果，从下一次检查开始，只对首次发现的新作品发送提醒。

## 为什么选择 ArtWatch

| 你的需求 | ArtWatch 的做法 |
| --- | --- |
| 不想反复刷新画师主页或搜索结果 | 按设定间隔自动检查作者与标签订阅 |
| 同时关注多个站点和多种内容 | 在一个应用中管理 Pixiv、E-Hentai、ExHentai、AO3 与 LOFTER 订阅 |
| 新作出现时及时知道 | Windows 弹窗与提示音、Android 系统通知 |
| 不想被同一作品重复打扰 | 同一作品匹配多条订阅时只提醒一次；相同画廊编号跨表站、里站去重 |
| 想回看之前发现的更新 | 本地更新历史支持打开原作品、查看作者与页数、复制完整标签 |
| 检查中断后想继续 | 保存搜索翻页位置，重启后可继续检查 |

## 核心功能

- **作者与标签订阅**：支持 Pixiv 画师与标签组合、E-Hentai / ExHentai 作者标签与站内搜索、AO3 作者与标签，以及 LOFTER 博主与标签源。
- **多种 Pixiv 内容**：作者和标签订阅覆盖插画、漫画与小说，具体范围取决于账号权限、站内显示设置和站点返回结果。
- **自动与手动检查**：订阅可暂停、恢复或立即检查；Windows 最小化后继续运行，Android 通过 WorkManager 执行后台任务。
- **更新提醒与去重**：Windows 右下角弹窗并播放提示音，Android 使用系统通知；重复命中的作品只提醒一次。
- **更新历史**：双击记录打开作品；查看作者、页数与完整标签，并复制标签。列表缺少的旧字段会在选中时补取并保存在本机。
- **账号登录**：支持 Pixiv 浏览器授权，以及 E-Hentai / ExHentai 共用账号登录和分站点验证。
- **分页续查**：跨页搜索时，持续检查到上次记录的位置或搜索末页；保存翻页位置，重启后继续。
- **网络与限流处理**：网络错误会延长重试间隔；遇到限流或访问限制时暂停对应站点检查。Windows 支持 HTTP 代理。
- **本地保存**：订阅、检查状态、更新历史和登录状态保存在各自设备上；Windows 与 Android 之间不同步。

## 支持范围

| 站点 | 订阅类型 | 内容范围 | Windows | Android |
| --- | --- | --- | :---: | :---: |
| Pixiv | 画师 ID、画师主页、标签组合 | 插画、漫画、小说 | ✓ | ✓ |
| E-Hentai | 作者标签、标签组合、站内搜索、全部新作 | 账号及站点设置可访问的画廊 | ✓ | ✓ |
| ExHentai | 作者标签、标签组合、站内搜索、全部新作 | 取决于账号里站权限与实际访问结果 | ✓ | ✓ |
| AO3 | 作者、标签名称、标签页、Atom 源 | 新作品，作者和标签列表可使用已验证的网页会话 | ✓ | ✓ |
| LOFTER | 博主、标签名称、标签页、RSSHub 标签源 | 公开博文及登录后可读的最新标签文章 | ✓ | ✓ |

选择「E-Hentai + ExHentai」可一次添加两边的订阅，相同画廊编号只提醒一次。公开订阅不一定需要登录；需要账号权限的内容必须先完成对应站点登录和验证。

## 快速开始

### Windows 桌面版

1. 从 [发布页](https://github.com/blakceyes/artwatch-desktop/releases/latest) 下载 `ArtWatch-Windows-x64.zip`。
2. **完整解压**压缩包，保留 `ArtWatch.exe` 同目录下的 `tools` 文件夹，然后双击 `ArtWatch.exe`。
3. 点击「添加订阅」，选择站点与订阅类型，填入画师 ID、主页、作者标签或标签组合。
4. 点击「测试提醒」，确认系统提示音和右下角弹窗正常。
5. 等待自动检查，或点击「手动检查」。发现新作后，在「更新记录」中双击即可打开原作品。

Windows 版默认在每轮检查完成后等待 15 分钟，可在「设置」中调整为 **5–1440 分钟**。所有启用的订阅共用一个检查计划；同一轮内，同站请求至少间隔 30 秒。

### Android 预览版

1. 从 [发布页](https://github.com/blakceyes/artwatch-desktop/releases/latest) 下载 `ArtWatch-Android-debug.apk`。
2. 在 **Android 7.0（API 24）及以上**设备安装。调试包支持 ARM64 与 x86-64。
3. 添加公开订阅，或先在「设置」中登录并验证账号，再启用自动检查。
4. 允许系统通知；后台检查间隔可设为 **15–1440 分钟**，系统休眠或省电策略可能延后任务。

Android 预览版支持作者和标签订阅、分页续查、后台检查、暂停、手动检查、系统通知与历史详情。各版本的具体验证状态见对应 Release 说明。

### 添加 AO3 或 LOFTER 订阅

使用包含 AO3 和 LOFTER 的构建，在「添加订阅」中选择对应平台。

- **AO3 作者**：输入用户名，或粘贴作者主页、作品列表、笔名页面链接。
- **AO3 标签**：输入一个标签的完整名称，例如 `Alternate Universe`，或粘贴标签页、作品列表、官方 Atom 链接。[AO3 订阅与 RSS 源 FAQ](https://archiveofourown.org/faq/subscriptions-and-feeds?language_id=zh-CN)
- **LOFTER 博主**：输入博主子域名前缀，例如 `i`，或粘贴 `https://i.lofter.com/` 这类主页链接。
- **LOFTER 标签**：输入标签名或粘贴 LOFTER 标签页链接。首次使用时在「设置 → 登录 LOFTER」完成官网登录，再点「验证并保存」。也可粘贴已配置的 RSSHub HTTPS 标签源 `https://你的RSSHub域名/lofter/tag/标签名/new`。[RSSHub LOFTER 标签路由](https://github.com/DIYgod/RSSHub/blob/master/lib/routes/lofter/tag.ts)

AO3 以作品编号识别新作。连载作品新增章节时沿用原作品编号，因此不会触发新作提醒。

如果 AO3 要求人机验证，在「设置 → 连接 AO3」打开官网，按页面提示完成验证，再点击验证并保存。需要读取仅对登录用户可见的作品时，也可在这个窗口登录。验证成功后，后台使用本机浏览器会话读取订阅；会话再次被要求验证时，AO3 会暂停检查并提示重新连接。

## 账号登录

<details>
<summary><strong>Pixiv 登录与 pixiv-cli</strong></summary>

1. 打开「设置 → 默认浏览器登录 Pixiv」并完成官网登录。
2. 浏览器询问是否打开 `pixiv:` 链接时确认，回到 ArtWatch 等待显示「已验证」。
3. 验证完成后即可关闭浏览器，只保留 ArtWatch 运行。

Windows 版附带 **pixiv-cli v1.5.0**，用于接收本次授权回调、管理本机账号并查询作品；压缩包同时包含其 MIT 许可证。系统使用当前用户的 `pixiv:` 链接处理程序。如果你已安装独立版 pixiv-cli，两者会共用本机账号，新登录的账号会成为其默认账号。ArtWatch 的「清除」只解除本应用连接，本机账号仍由 pixiv-cli 管理。

Android 版在「设置 → 登录 Pixiv」中打开登录页。网页返回 Pixiv 主站后，ArtWatch 会确认账号和作品列表可读，再使用同一 WebView 会话在后台检查。升级后如果设置仍显示「网页已登录 · 后台访问受限」，重新打开登录页，点「打开 Pixiv 主页」即可验证现有会话。

</details>

<details>
<summary><strong>E-Hentai / ExHentai 画廊账号</strong></summary>

- Windows 版在默认浏览器的专用窗口登录。回到 ArtWatch 后点击「我已登录，立即验证」。
- Android 版在「登录画廊账号」中打开 E-Hentai 论坛。登录后，ArtWatch 会先核对并保存表站连接，再打开里站等待站点跳转并检查后台能否读取画廊列表。若网页停在中途，可以点「验证并保存」或「打开里站」重试。

设置页会区分里站返回的空白页、登录页、站点验证页或 HTTP 错误。**空白响应本身无法区分账号权限、网络与站点会话问题。**「清除画廊账号」会同时解除两站连接。

</details>

## 更新检查规则

- **首次建立基线**：首次成功检查只记住当时已有的作品，不发送更新提醒。
- **只提醒新发现作品**：后续检查首次发现的作品才触发提醒；同一编号旧作的编辑不属于新作。
- **翻页与续查**：程序逐页检查，直到遇到上次记录的作品或到达搜索末页；翻页位置随结果保存。
- **可能缺失提示**：Pixiv 限制可访问的搜索页数。如果翻到上限仍未找到上次位置，订阅状态会提示可能缺失。
- **不纳入新作**：已删除、未公开以及同一编号的旧作编辑不会触发新作提醒。
- **运行状态**：Windows 最小化后继续检查，关闭程序或电脑休眠期间暂停；Android 后台任务可能被系统休眠延后。

## 设置与数据位置

- Windows 的订阅、检查状态和历史保存在当前用户的 `%LOCALAPPDATA%\ArtWatch` 目录。
- Windows「设置」可调整检查间隔和 HTTP 代理。
- Windows 与 Android 分别保存订阅、历史与登录状态，暂不互相同步。
- 可见内容始终取决于账号权限、站内显示设置、网络环境以及站点实际返回结果。

## 从源码运行与构建

### Windows

需要 **Python 3.13**。

安装依赖并运行：

```powershell
python -m pip install -r requirements.txt
python app.py
```

构建独立 Windows 程序：

```powershell
python -m pip install pyinstaller
.\package_windows.ps1
```

生成的可执行文件位于 `dist` 目录。

### Android

构建需要 **JDK 17、Android SDK Platform 35 和 Python 3.13**。在仓库根目录运行：

```powershell
Set-Location android
.\gradlew.bat :app:assembleDebug
```

APK 生成于 `android/app/build/outputs/apk/debug/app-debug.apk`。连接测试设备后可运行：

```powershell
adb install -r .\app\build\outputs\apk\debug\app-debug.apk
```

如需在构建时提供与 Pixiv 移动授权流程兼容的 PKCE 应用授权入口，可设置有权使用的 `PIXIV_CLIENT_ID`、`PIXIV_CLIENT_SECRET` 环境变量。**这些构建配置会打入 APK，请仅提供可用于公开客户端的配置。**

## 常见问题

### 为什么第一次检查没有收到通知？

这是正常行为。首次成功检查只记录已有作品作为基线，从下一次检查开始才提醒首次发现的新作品。可使用「测试提醒」单独验证弹窗、提示音或系统通知。

### 为什么修改旧作品后没有提醒？

同一编号的旧作编辑不会被当作新作；已删除和未公开内容也不属于新作提醒范围。

### ExHentai 显示空白页或验证失败怎么办？

空白响应可能来自账号权限、网络或站点会话，程序无法仅凭空白页区分原因。可确认表站登录状态后重试里站验证，并检查账号是否具有里站访问权限。

### 关闭窗口或电脑休眠后还会检查吗？

Windows 最小化后仍会继续检查；关闭程序或电脑休眠期间暂停。Android 使用系统后台任务，但休眠、省电策略可能推迟执行。

### Windows 和 Android 的订阅、历史会同步吗？

目前不会。两端分别在本地保存订阅、检查状态、历史与登录状态。

## English Overview

**ArtWatch tracks new works on Pixiv, E-Hentai, ExHentai, AO3, and LOFTER on Windows and Android.** Follow artists, authors, tag combinations, site searches, or all new galleries. ArtWatch checks for updates automatically, sends desktop or system notifications, deduplicates repeated matches, and keeps a local update history with direct links to the original works.

Key features include Pixiv illustrations, manga and novels; E-Hentai / ExHentai gallery tracking; scheduled and manual checks; paginated search resume; account login; local history; HTTP proxy support on Windows; and WorkManager background checks on Android 7.0+.

The first successful scan establishes a baseline and does not notify for existing items. Visible results depend on account permissions, site settings, network conditions, and the responses returned by each site. Windows and Android data are stored separately.

**Search keywords:** Pixiv update notifier, Pixiv artist tracker, new artwork alerts, E-Hentai monitor, ExHentai update checker, gallery subscription tracker, Windows desktop notifications, Android artwork notifications.

## 参考与致谢

登录流程参考了：

- [PixEz](https://github.com/Notsfsssf/pixez-flutter) 的 Pixiv PKCE 授权流程。
- [EhViewer](https://github.com/EhViewer-NekoInverter/EhViewer) 的画廊 WebView 登录流程。

LOFTER 博主订阅参考了 [RSSHub 的 LOFTER 用户路由](https://github.com/DIYgod/RSSHub/blob/master/lib/routes/lofter/user.ts)。

如果 ArtWatch 对你有帮助，欢迎 Star、提交 Issue 或分享使用反馈。
