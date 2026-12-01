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

from accounts import protect, reveal
from sources import AO3_BASE, LOFTER_TAG_API, GALLERY_PROFILE_PREFIX, lofter_session_cookie

PREFIX = GALLERY_PROFILE_PREFIX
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
        if site=='ExHentai':
            share_gallery_login(context)
        return navigate(context,url)


def read_ao3(reference, url, proxy, params=None):
    parts = urlsplit(url)
    if f"{parts.scheme}://{parts.netloc}" != AO3_BASE:
        raise ValueError("AO3 订阅地址无效")
    if params:
        url += "?" + urlencode(params)
    from playwright.sync_api import Error
    try:
        with background(directory(reference.removeprefix(PREFIX)), proxy) as context:
            page = context.new_page()
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if response is None or urlsplit(response.url).netloc != parts.netloc:
                raise ValueError("AO3 未返回订阅页面")
            result = requests.Response()
            result.status_code = response.status
            result.headers.update(response.headers)
            result.url = response.url
            result._content = response.body()
            return result
    except Error:
        raise ValueError("AO3 专用浏览器无法读取订阅，请检查网络并在设置中重新连接") from None


def read_lofter_cookie(reference, proxy):
    with background(directory(reference.removeprefix(PREFIX)), proxy) as context:
        return lofter_session_cookie("; ".join(f"{cookie['name']}={cookie['value']}"
                                               for cookie in context.cookies(LOFTER_TAG_API)))


def navigate(context,url):
    page=context.new_page()
    try:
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
    finally:
        page.close()


def share_gallery_login(context,target=None):
    identity={c['name']:c for c in context.cookies(CHECK['E-Hentai'])
              if c['name'] in ('ipb_member_id','ipb_pass_hash') and c['value']}
    if len(identity)==2:
        (target or context).add_cookies([dict(name=c['name'],value=c['value'],url=CHECK['ExHentai'],
                                  httpOnly=True,secure=True) for c in identity.values()])
        return True
    return False


def ex_status(response):
    if response.headers.get('cf-mitigated','').lower()=='challenge':
        return '站点要求浏览器验证'
    if response.status_code==401 or response.is_redirect:
        return '待验证（需确认登录）'
    if response.status_code!=200:
        return f'待验证（HTTP {response.status_code}）'
    if response.headers.get('Content-Type','').lower().startswith('image/'):
        return '里站仅返回图片'
    page=BeautifulSoup(response.content,'html.parser')
    if page.select_one('input[type=password]'):
        return '待验证（需确认登录）'
    if page.select_one('.glink') or (page.select_one('input[name=f_search]') and
            (page.select_one('.itg') or 'No hits found' in page.get_text(' ',strip=True))):
        return '已验证'
    if not page.get_text(strip=True) and not page.select_one('img,script,iframe,form,svg,canvas,video'):
        return '里站返回空白页'
    return '未识别里站页面'


def verify_profile_ex(context,proxy):
    url=CHECK['ExHentai']
    authenticated=share_gallery_login(context)
    status=ex_status(navigate(context,url))
    if status!='里站返回空白页' or not authenticated:
        return status
    # Ask the site to issue its own gallery session in an isolated context.
    # Keep the saved profile intact unless the new session can read a gallery list.
    fresh=context.browser.new_context(proxy={'server':proxy} if proxy else None)
    try:
        share_gallery_login(context,fresh)
        status=ex_status(navigate(fresh,url))
        if status!='已验证':
            return status
        issued=[cookie for cookie in fresh.cookies(url)
                if cookie['name']=='igneous' and cookie['domain'].lstrip('.')=='exhentai.org']
        if issued:
            context.add_cookies(issued)
        return ex_status(navigate(context,url))
    finally:
        fresh.close()


def check_ex(reference,proxy):
    try:
        with background(directory(reference.removeprefix(PREFIX)),proxy) as context:
            return verify_profile_ex(context,proxy)
    except TimeoutError:
        return '待验证（连接超时）'
    except Exception:
        return '待验证（网络或浏览器错误）'


def verify_ex_account(encrypted,proxy):
    reference=reveal(encrypted)
    if reference.startswith(PREFIX):
        status=check_ex(reference,proxy)
        return status, encrypted if status=='已验证' else None
    from web_login import verify
    try:
        return '已验证',verify('ExHentai',reference,proxy)
    except ValueError as error:
        return str(error),None
    except requests.RequestException:
        return '待验证（网络错误）',None


def verified(site,response):
    if response.status_code!=200:
        return False
    doc=BeautifulSoup(response.content,'html.parser')
    if site=='ExHentai':
        return ex_status(response)=='已验证'
    path=urlsplit(response.url or '')
    return (path.hostname=='e-hentai.org' and path.path=='/home.php'
            and not doc.select_one('input[type=password]')
            and bool(re.search(r'\b(image limits?|image points|reset (?:cost|limit))\b',doc.get_text(' ',strip=True),re.I)))


def pending_file(site):
    return directory('0'*32).parent / {'E-Hentai':'pending-eh','ExHentai':'pending-ex', 'AO3':'pending-ao3', 'LOFTER':'pending-lofter'}[site]


def pending_profile(site):
    marker=pending_file(site)
    if marker.exists():
        key=marker.read_text(encoding='ascii').strip()
        if re.fullmatch(r'[a-f0-9]{32}',key) and directory(key).is_dir():
            return key
    key=uuid.uuid4().hex
    directory(key).mkdir(parents=True)
    temp=marker.with_suffix('.tmp')
    temp.write_text(key,encoding='ascii')
    temp.replace(marker)
    return key


def mark_saved(site, reference):
    marker=pending_file(site)
    if marker.exists() and PREFIX+marker.read_text(encoding='ascii').strip()==reference:
        marker.unlink(missing_ok=True)


def visible_windows(pid):
    import win32gui, win32process
    windows=[]
    def collect(hwnd,_):
        if (win32process.GetWindowThreadProcessId(hwnd)[1]==pid and win32gui.IsWindowVisible(hwnd)
                and win32gui.GetClassName(hwnd)=='Chrome_WidgetWin_1'):
            windows.append(hwnd)
        return True
    win32gui.EnumWindows(collect,None)
    return windows


def close_login_windows(pid):
    import win32gui, win32con
    for hwnd in visible_windows(pid):
        win32gui.PostMessage(hwnd,win32con.WM_CLOSE,0,0)


def login(site, proxy, cancel, finish, progress, *, url=None, verify=None, saved=""):
    browser=default_browser()
    key=saved.removeprefix(PREFIX) if saved.startswith(PREFIX) else pending_profile(site)
    profile=directory(key)
    reference=PREFIX+key
    browser_file=profile/'browser.txt'
    if browser_file.exists() and Path(browser_file.read_text(encoding='utf-8')).is_file():
        browser=Path(browser_file.read_text(encoding='utf-8'))
        if browser.name.lower() not in BROWSERS:
            raise ValueError("无法识别登录资料的浏览器")
    browser_file.write_text(str(browser),encoding='utf-8')
    args=[str(browser),f"--user-data-dir={profile/'data'}","--no-first-run","--no-default-browser-check",
          "--disable-background-mode","--new-window"]
    if proxy:
        args.append("--proxy-server="+proxy)
    # The site's protected home page supplies the correct post-login return target.
    args.append(url or CHECK['E-Hentai'])
    if site=='ExHentai' and not url:
        args.append(CHECK[site])
    proc=subprocess.Popen(args)
    had_window=False
    while proc.poll() is None:
        windows=visible_windows(proc.pid)
        if cancel.is_set() or (finish.is_set() and windows):
            close_login_windows(proc.pid)
            break
        if had_window and not windows:
            break
        had_window=had_window or bool(windows)
        cancel.wait(.25)
    if cancel.is_set():
        return None
    progress("正在验证后台访问…" if verify else "正在验证画廊访问…")
    try:
        proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        raise ValueError("专用浏览器仍在使用登录资料。请关闭它的所有窗口，再点默认浏览器登录重试。资料已保留。") from None
    if verify:
        verify(reference)
        return protect(reference)
    response=read_page(reference,site,CHECK[site],proxy)
    if not verified(site,response):
        if response.status_code==401:
            raise ValueError(f"{site} 仍将验证请求转到登录页。已保留专用窗口资料，请重试并确认登录后能打开目标画廊。")
        raise ValueError(f"尚未确认 {site} 的账号访问权限（HTTP {response.status_code}）。专用窗口资料已保留，可重试验证。")
    return protect(reference)
