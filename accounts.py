import base64
from http.cookies import SimpleCookie, CookieError

import win32crypt


FIELDS = {
    "Pixiv": {"PHPSESSID", "p_ab_id", "yuid_b"},
    "E-Hentai": {"ipb_member_id", "ipb_pass_hash", "uconfig"},
    "ExHentai": {"ipb_member_id", "ipb_pass_hash", "igneous", "uconfig"},
}


def cookie_header(site, value):
    jar = SimpleCookie()
    value = value.strip().removeprefix("Cookie:").strip()
    if not value.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("请输入单行 Cookie")
    try:
        jar.load(value)
    except CookieError:
        raise ValueError("登录信息格式无效，请粘贴 Cookie 请求头的值") from None
    required = {"PHPSESSID"} if site == "Pixiv" else {"ipb_member_id", "ipb_pass_hash"}
    if not required.issubset({name for name in jar if jar[name].value}):
        raise ValueError(f"{site} 登录信息不完整")
    return "; ".join(f"{name}={jar[name].coded_value}" for name in sorted(FIELDS[site] & jar.keys()))


def protect(value):
    blob = win32crypt.CryptProtectData(value.encode(), "ArtWatch", None, None, None, 1)
    return base64.b64encode(blob).decode("ascii")


def reveal(value):
    if not value:
        return ""
    try:
        return win32crypt.CryptUnprotectData(base64.b64decode(value), None, None, None, 1)[1].decode()
    except Exception:
        raise ValueError("无法读取本机登录信息，请在设置里重新保存") from None
