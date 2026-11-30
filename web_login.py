"""Interactive sign-in using a new, temporary browser owned by ArtWatch."""
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from accounts import FIELDS, cookie_header, protect


LOGIN = {
    "Pixiv": "https://accounts.pixiv.net/login?return_to=https%3A%2F%2Fwww.pixiv.net%2F",
    "E-Hentai": "https://e-hentai.org/bounce_login.php",
    "ExHentai": "https://e-hentai.org/bounce_login.php",
}
CHECK = {
    "Pixiv": "https://www.pixiv.net/ajax/user/extra",
    "E-Hentai": "https://e-hentai.org/home.php",
    "ExHentai": "https://exhentai.org/",
}


def verify(site, header, proxy):
    # Verify with the same HTTP client and login fields as the subscription worker.
    response = requests.get(CHECK[site], headers={"Cookie":header,"Referer":CHECK[site]},
                            proxies={"https":proxy} if proxy else None, allow_redirects=False, timeout=(8,16))
    if site=="ExHentai":
        from gallery_session import ex_status
        status = ex_status(response)
        if status != "已验证":
            raise ValueError(status)
    elif response.status_code != 200:
        raise ValueError(f"{site} 未确认登录（HTTP {response.status_code}）。请检查账号访问权限或稍后重试。")
    if site == "Pixiv":
        data = response.json()
        if data.get("error") is not False or not isinstance(data.get("body"),dict):
            raise ValueError("Pixiv 未确认登录，请重新登录。")
    else:
        doc = BeautifulSoup(response.content,"html.parser")
        if site=="E-Hentai" and not doc.find(string=lambda s:s and "Image Limits" in s):
            raise ValueError(f"账号已完成论坛登录，但未确认 {site} 访问权限。")
        # The gallery may issue an additional site-specific cookie on its first visit.
        fields = {piece.split("=",1)[0]:piece.split("=",1)[1] for piece in header.split("; ")}
        fields.update({c.name:c.value for c in response.cookies if c.name in FIELDS[site]})
        header = cookie_header(site,"; ".join(f"{k}={v}" for k,v in fields.items()))
    return protect(header)


def sign_in(site, proxy, cancel):
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as engine:
        options={"channel":"msedge","headless":False}
        if proxy:
            options["proxy"]={"server":proxy}
        try:
            browser=engine.chromium.launch(**options)
        except Error:
            raise ValueError("无法启动 Microsoft Edge，请确认本机已安装 Edge。") from None
        try:
            context=browser.new_context()
            page=context.new_page()
            page.goto(LOGIN[site], wait_until="commit", timeout=30000)
            scope="https://www.pixiv.net/" if site=="Pixiv" else "https://e-hentai.org/"
            while not cancel.wait(0.8):
                # Calling the browser also processes close/navigation events.
                cookies=context.cookies(scope)
                if not context.pages:
                    return None
                fields={c["name"]:c["value"] for c in cookies if c["name"] in FIELDS[site]}
                if site=="Pixiv":
                    uid=fields.get("PHPSESSID","").split("_",1)[0]
                    if not uid.isdecimal() or int(uid)==0:
                        continue
                else:
                    if not fields.get("ipb_member_id","").isdigit() or not fields.get("ipb_pass_hash"):
                        continue
                header=cookie_header(site,"; ".join(f"{k}={v}" for k,v in fields.items()))
                return verify(site,header,proxy)
        except Error:
            if cancel.is_set() or not browser.is_connected():
                return None
            raise ValueError("登录页面无法加载，请检查网络和代理后重试。") from None
        finally:
            browser.close()
