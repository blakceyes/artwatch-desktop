# ArtWatch 桌面版

Windows 上的个人作品更新提醒。打开 ArtWatch.exe，选择「添加订阅」，填入 Pixiv 画师 ID、画师主页、标签组合，或 E-Hentai 的画师标签名、站内搜索条件。点「测试提醒」可试播系统提示音并显示右下角弹窗。更新记录支持双击打开作品。

首次成功检查会记住已有作品。从下一次检查开始，首次发现的作品会触发提示音和弹窗。同一作品匹配多条订阅时只提醒一次。最小化后继续运行，关闭程序或电脑休眠期间暂停检查。

自动检查按轮次运行。所有启用的订阅共用一个计划，本轮完成后默认等待 15 分钟再开始下一轮。窗口底部显示本轮剩余分类数或下轮开始时间。同一轮内，同站请求至少间隔 30 秒。手动检查、新增或恢复订阅可提前发起检查。网络错误会延长重试间隔，遇到限流或访问限制会暂停整站检查。在「设置」可调整间隔和 HTTP 代理。订阅、检查状态和历史保存在当前 Windows 用户的 %LOCALAPPDATA%\ArtWatch 目录。

E-Hentai 和 ExHentai 都支持作者、标签组合和「全部新作」。平台选择「E-Hentai + ExHentai」可一次添加两边的订阅。相同画廊编号只提醒一次。Pixiv 的作者和标签订阅包含插画、漫画和小说。范围取决于账号权限、站内显示设置，以及站点实际返回的结果。

Pixiv 登录入口在「设置 → 默认浏览器登录 Pixiv」。完成官网登录后，在浏览器询问是否打开 pixiv 时确认。回到 ArtWatch 显示「已验证」后即可关闭浏览器。应用附带 pixiv-cli v1.5.0，使用它接收本次授权回调、管理本机账号并查询作品。系统将使用当前用户的 pixiv: 链接处理程序。若已使用独立 pixiv-cli，两者共用本机账号，新登录的账号会成为其默认账号。ArtWatch 的「清除」解除本应用的连接。本机账号由 pixiv-cli 管理。

E-Hentai 与 ExHentai 各自提供「默认浏览器登录」。在 ArtWatch 专用窗口登录并保持登录；里站请刷新 ExHentai 标签页并确认能进入。回到 ArtWatch 点「我已登录，立即验证」，程序会关闭专用窗口并检查目标画廊。自行关闭专用窗口也会开始验证。如果网络或站点验证失败，下次登录会复用本次资料。验证成功后可关闭所有浏览器窗口，只让 ArtWatch 运行。专用资料保存在当前 Windows 用户的 ArtWatch 目录。支持 Edge、Chrome、Brave 和 Vivaldi，其他默认浏览器可使用手动 Cookie 设置。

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

