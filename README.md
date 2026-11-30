# ArtWatch 桌面版

Windows 上的个人作品更新提醒。打开 ArtWatch.exe，选择「添加订阅」，填入 Pixiv 画师 ID、画师主页、标签组合，或 E-Hentai 的画师标签名、站内搜索条件。点「测试提醒」可试播系统提示音并显示右下角弹窗。更新记录支持双击打开作品。

首次成功检查会记住已有作品。从下一次检查开始，首次发现的作品会触发提示音和弹窗。同一作品匹配多条订阅时只提醒一次。最小化后继续运行，关闭程序或电脑休眠期间暂停检查。

自动检查按轮次运行。所有启用的订阅共用一个计划，本轮完成后默认等待 15 分钟再开始下一轮。窗口底部显示本轮剩余分类数或下轮开始时间。同一轮内，同站请求至少间隔 30 秒。手动检查、新增或恢复订阅可提前发起检查。网络错误会延长重试间隔，遇到限流或访问限制会暂停整站检查。在「设置」可调整间隔和 HTTP 代理。订阅、检查状态和历史保存在当前 Windows 用户的 %LOCALAPPDATA%\ArtWatch 目录。

E-Hentai 和 ExHentai 都支持作者、标签组合和「全部新作」。平台选择「E-Hentai + ExHentai」可一次添加两边的订阅。相同画廊编号只提醒一次。Pixiv 的作者和标签订阅包含插画、漫画和小说。范围取决于账号权限、站内显示设置，以及站点实际返回的结果。

Pixiv 登录入口在「设置 → 默认浏览器登录 Pixiv」。完成官网登录后，在浏览器询问是否打开 pixiv 时确认。回到 ArtWatch 显示「已验证」后即可关闭浏览器。应用附带 pixiv-cli v1.5.0，使用它接收本次授权回调、管理本机账号并查询作品。系统将使用当前用户的 pixiv: 链接处理程序。若已使用独立 pixiv-cli，两者共用本机账号，新登录的账号会成为其默认账号。ArtWatch 的「清除」解除本应用的连接。本机账号由 pixiv-cli 管理。

E-Hentai 和 ExHentai 共用「登录画廊账号」入口。在默认浏览器的专用窗口登录一次，回到 ArtWatch 点「我已登录，立即验证」。程序会验证表站个人页，再用同一账号检查里站能否读取画廊列表，两站分别显示状态。已有表站登录时可直接点「重试里站验证」。设置页分别显示里站返回空白页、登录页、站点验证页或 HTTP 错误。空白响应本身无法区分账号权限、网络和站点会话问题。清除画廊账号会同时解除两站连接。验证后可关闭所有浏览器窗口，只让 ArtWatch 运行。

首次检查从当时的最新结果开始。后续搜索跨页时，程序逐页检查，直到遇到上次检查的作品或到达搜索末页。翻页位置随结果一起保存，重启可继续。Pixiv 限制可访问的搜索页数，若翻到上限仍没找到上次的位置，订阅状态会提示可能缺失。已删除、未公开以及同一编号的旧作编辑均不属于新作提醒。

## 分发 Windows 版

「更新记录」显示作品作者和页数。选中一行，可查看并复制全部标签。旧记录和列表缺少的字段会在选中时补取并保存在本机。画廊作者取自 artist 标签，小说页数取自作品详情。

完整解压 ArtWatch-Windows-x64.zip 后打开 ArtWatch.exe，保留同目录的 tools 文件夹。压缩包包含 Pixiv 登录组件及其 MIT 许可证。

## 从源码运行

在 Windows 安装 Python 3.13 后，在项目目录运行：

```powershell
python -m pip install -r requirements.txt
python -m pip install pyinstaller
.\package_windows.ps1
python app.py
```

## 构建 Windows 程序

```powershell
python -m pip install pyinstaller
.\package_windows.ps1
```

生成的可执行文件位于 dist 目录。

## 安卓版

安卓试用版用系统通知提醒新作品，支持公开订阅、登录后检查、暂停、手动检查和历史详情。首次检查只记录已有作品。后台通过 WorkManager 检查，间隔可设为 15–1440 分钟，系统休眠时可能延后。Windows 和安卓各自保存订阅、历史和登录状态。

安卓 7.0（API 24）及以上可用，调试包包含 ARM64 和 x86-64。构建需要 JDK 17、Android SDK Platform 35 和 Python 3.13。在仓库根目录运行：

```powershell
Set-Location android
.\gradlew.bat :app:assembleDebug
```

APK 生成于 `android/app/build/outputs/apk/debug/app-debug.apk`，可以通过 USB 安装到测试设备：

```powershell
adb install -r .\app\build\outputs\apk\debug\app-debug.apk
```

「设置 → 登录 Pixiv」在应用内打开 Pixiv 登录页。验证成功后，后台使用保存的会话查询。构建时提供有权使用且与该 Pixiv 移动授权流程兼容的 `PIXIV_CLIENT_ID`、`PIXIV_CLIENT_SECRET` 环境变量，设置页会同时显示 PKCE 应用授权入口。构建配置会打入 APK，请仅提供可用于公开客户端的配置。

画廊登录后点「验证并保存」。如果表站通过而里站未确认，可点「打开里站」，确认页面可以访问后再次验证。两站分别检查，账号的站点访问权限和后台 HTTP 请求的实际结果决定可读范围。

登录流程参考了 [PixEz](https://github.com/Notsfsssf/pixez-flutter) 的 Pixiv PKCE 授权与 [EhViewer](https://github.com/EhViewer-NekoInverter/EhViewer) 的画廊 WebView 登录。

