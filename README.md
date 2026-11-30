# ArtWatch 桌面版

Windows 上的个人作品更新提醒。打开 ArtWatch.exe，选择「添加订阅」，填入 Pixiv 画师 ID、画师主页、标签组合，或 E-Hentai 的画师标签名、站内搜索条件。点「测试提醒」可试播系统提示音并显示右下角弹窗。更新记录支持双击打开作品。

首次成功检查会记住已有作品。从下一次检查开始，首次发现的作品会触发提示音和弹窗。同一作品匹配多条订阅时只提醒一次。最小化后继续运行，关闭程序或电脑休眠期间暂停检查。

默认每项每 15 分钟检查一次，同站请求至少间隔 30 秒。网络错误会延长重试间隔，遇到限流或访问限制会暂停整站检查。可在「设置」调整间隔和 HTTP 代理。订阅、检查状态和历史保存在当前 Windows 用户的 %LOCALAPPDATA%\ArtWatch 目录。

E-Hentai 和 ExHentai 都支持作者、标签组合和「全部新作」。平台选择「E-Hentai + ExHentai」可一次添加两边的订阅。相同画廊编号只提醒一次。Pixiv 的作者和标签订阅包含插画、漫画和小说。范围取决于账号权限、站内显示设置，以及站点实际返回的结果。

在「设置」点击「默认浏览器打开官网」，Windows 会使用默认浏览器打开站点登录页。通过 Google 登录 Pixiv 可使用这个入口。后台订阅需要在「手动输入 Cookie」中导入站点登录信息并保存。也可选择「独立 Edge 登录」，在单独的临时窗口完成登录后由 ArtWatch 自动验证并保存。画廊使用 E-Hentai 论坛账号，ExHentai 单独验证访问权限。登录信息使用 Windows DPAPI 加密。

首次检查从当时的最新结果开始。后续搜索跨页时，程序逐页检查，直到遇到上次检查的作品或到达搜索末页。翻页位置随结果一起保存，重启可继续。Pixiv 限制可访问的搜索页数，若翻到上限仍没找到上次的位置，订阅状态会提示可能缺失。已删除、未公开以及同一编号的旧作编辑均不属于新作提醒。

## 从源码运行

在 Windows 安装 Python 3.13 后，在项目目录运行：

```powershell
python -m pip install -r requirements.txt
python app.py
```

## 构建 Windows 程序

```powershell
python -m pip install pyinstaller
python -m PyInstaller --onefile --windowed --name ArtWatch app.py
```

生成的可执行文件位于 dist 目录。

