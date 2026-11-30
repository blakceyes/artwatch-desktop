"""Gallery sessions in browser profiles created exclusively for ArtWatch."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import uuid
from urllib.parse import urlsplit, urlencode

from bs4 import BeautifulSoup
import requests

from accounts import protect

PREFIX = "artwatch-profile:"
BROWSERS = {"msedge.exe", "chrome.exe", "brave.exe", "vivaldi.exe"}
CHECK = {"E-Hentai":"https://e-hentai.org/home.php", "ExHentai":"https://exhentai.org/"}
LOCK = threading.Lock()


def default_browser():
    buf = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buf))
    query = ctypes.windll.shlwapi.AssocQueryStringW
    if query(0, 2, "https", "open", buf, ctypes.byref(size)) != 0:
        raise ValueError("Windows 没有提供默认 HTTPS 浏览器的位置。")
    browser = Path(buf.value)
    if browser.name.lower() not in BROWSERS or not browser.is_file():
        raise ValueError("当前专用登录窗口支持 Edge、Chrome、Brave 和 Vivaldi。其他默认浏览器可使用手动登录设置。")
    return browser


def directory(key):
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("登录配置无效，请重新连接账号。")
    return Path(os.environ["LOCALAPPDATA"]) / "ArtWatch" / "gallery-profiles" / key


def discard(reference):
    if reference.startswith(PREFIX):
        with LOCK:
            shutil.rmtree(directory(reference[len(PREFIX):]), ignore_errors=True)


@contextmanager
def background(profile, proxy):
    from playwright.sync_api import sync_playwright, Error
    browser = (profile/'browser.txt').read_text(encoding='utf-8')
    if Path(browser).name.lower() not in BROWSERS or not Path(browser).is_file():
        raise ValueError("登录时使用的浏览器已移动，请重新连接账号。")
    with LOCK, sync_playwright() as engine:
        try:
            context=engine.chromium.launch_persistent_context(str(profile/'data'), executable_path=browser,
                    headless=True, proxy={"server":proxy} if proxy else None)
        except Error:
            raise ValueError("无法打开专用登录资料，请关闭 ArtWatch 登录窗口后再试。") from None
        try:
            yield context
        finally:
            context.close()


def read_page(reference, site, url, proxy, params=None):
    if site not in CHECK or urlsplit(url).scheme != "https" or urlsplit(url).netloc != urlsplit(CHECK[site]).netloc:
        raise ValueError("画廊地址无效")
    profile=directory(reference.removeprefix(PREFIX))
    if params:
        url=url+'?'+urlencode(params)
    with background(profile, proxy) as context:
        page=context.new_page()
        page.route('**/*',lambda route: route.abort() if route.request.resource_type in ('image','media','font') else route.continue_())
        response=page.goto(url, wait_until="domcontentloaded", timeout=25000)
        if response is None:
            raise ValueError("画廊没有返回页面")
        result=requests.Response()
        result.status_code=response.status
        result.headers.update(response.headers)
        result.url=page.url
        if urlsplit(page.url).netloc != urlsplit(url).netloc or 'bounce_login.php' in page.url:
            result.status_code=401
        result._content=page.content().encode()
        result.encoding='utf-8'
        return result


def verified(site,response):
    if response.status_code!=200:
        return False
    doc=BeautifulSoup(response.content,'html.parser')
    if site=='ExHentai':
        return bool(doc.select_one('.glink'))
    return 'Image Limits' in doc.get_text(' ',strip=True) and not doc.select_one('input[type=password]')


def login(site, proxy, cancel):
    browser=default_browser()
    key=uuid.uuid4().hex
    profile=directory(key)
    profile.mkdir(parents=True)
    reference=PREFIX+key
    saved=False
    try:
        (profile/'browser.txt').write_text(str(browser),encoding='utf-8')
        args=[str(browser),f"--user-data-dir={profile/'data'}","--no-first-run","--no-default-browser-check",
              "--disable-background-mode","--new-window"]
        if proxy:
            args.append("--proxy-server="+proxy)
        args.append("https://e-hentai.org/bounce_login.php")
        if site=='ExHentai':
            args.append(CHECK[site])
        proc=subprocess.Popen(args)
        while proc.poll() is None:
            if cancel.wait(.4):
                # Only the newly created dedicated browser receives the close request.
                import win32gui, win32process, win32con
                def close_window(hwnd, unused):
                    if win32process.GetWindowThreadProcessId(hwnd)[1]==proc.pid:
                        win32gui.PostMessage(hwnd,win32con.WM_CLOSE,0,0)
                    return True
                win32gui.EnumWindows(close_window,None)
                proc.wait(timeout=10)
                return None
        if cancel.is_set():
            return None
        if not verified(site,read_page(reference,site,CHECK[site],proxy)):
            raise ValueError(f"关闭窗口后未确认 {site} 登录。请开启保持登录，并在专用窗口确认能打开目标站点。")
        saved=True
        return protect(reference)
    finally:
        if not saved:
            discard(reference)
