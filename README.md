# ArtWatch 桌面版

Windows 上的个人作品更新提醒。打开 ArtWatch.exe，选择「添加订阅」，填入 Pixiv 画师 ID、画师主页、标签组合，或 E-Hentai 的画师标签名、站内搜索条件。点「测试提醒」可试播系统提示音并显示右下角弹窗。更新记录支持双击打开作品。

首次成功检查会记住已有作品。从下一次检查开始，首次发现的作品会触发提示音和弹窗。同一作品匹配多条订阅时只提醒一次。最小化后继续运行，关闭程序或电脑休眠期间暂停检查。

默认每项每 15 分钟检查一次，同站请求至少间隔 30 秒。网络错误会延长重试间隔，遇到限流或访问限制会暂停整站检查。可在「设置」调整间隔和 HTTP 代理。订阅、检查状态和历史保存在当前 Windows 用户的 %LOCALAPPDATA%\ArtWatch 目录。

应用使用未登录访问能看到的内容。Pixiv 作者订阅追踪插画和漫画，按作品编号提醒。两站的标签搜索及 E-Hentai 作者订阅读取搜索结果首页。热门条件在两次检查之间可能翻过一页。更新指新出现的作品编号，同一编号的旧作编辑不会重复触发。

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

