"""Android website sessions and optional Pixiv App API authentication."""

import json
from datetime import datetime
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlsplit

import requests
from bs4 import BeautifulSoup

from sources import Page, SitePause, gallery_page, pixiv_body, required_rating, retry_delay, work_details


PIXIV = "https://www.pixiv.net"
APP_API = "https://app-api.pixiv.net"
TOKEN_URL = "https://oauth.secure.pixiv.net/auth/token"
PUBLIC = "https://e-hentai.org"
RESTRICTED = "https://exhentai.org"
IDENTITY = {"ipb_member_id", "ipb_pass_hash"}
PIXIV_COOKIES = {"PHPSESSID", "p_ab_id", "yuid_b"}
PUBLIC_COOKIES = IDENTITY | {"uconfig", "sk"}
RESTRICTED_COOKIES = PUBLIC_COOKIES | {"igneous"}


def cookie_fields(header, allowed):
    if not header or not header.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in header):
        return {}
    jar = SimpleCookie()
    try:
        jar.load(header)
    except CookieError:
        return {}
    fields = {key: jar[key].coded_value for key in allowed & jar.keys() if jar[key].value}
    return fields


def cookie_header(fields):
    return "; ".join(f"{key}={value}" for key, value in sorted(fields.items()))


def verify_pixiv(header):
    fields = cookie_fields(header, PIXIV_COOKIES)
    uid = fields.get("PHPSESSID", "").split("_", 1)[0]
    if not uid.isdecimal() or int(uid) == 0:
        raise ValueError("请先完成 Pixiv 登录")
    cookie = cookie_header(fields)
    response = website_get(PIXIV + "/ajax/user/extra", cookie)
    pixiv_body(response)
    return cookie


def website_get(url, cookie, user_agent=""):
    headers = {"Cookie": cookie, "Referer": url}
    if user_agent:
        headers["User-Agent"] = user_agent
    response = requests.get(url, headers=headers,
                            allow_redirects=False, timeout=(8, 16))
    if response.is_redirect or response.status_code in (401, 403) or response.headers.get("cf-mitigated") == "challenge":
        raise ValueError("站点要求重新登录或浏览器验证")
    if not response.ok:
        raise ValueError(f"站点返回 HTTP {response.status_code}")
    return response


def verify_gallery(public_header, restricted_header, check_restricted):
    public = cookie_fields(public_header, PUBLIC_COOKIES)
    if not IDENTITY.issubset(public):
        raise ValueError("请先完成画廊账号登录")
    response = website_get(PUBLIC + "/home.php", cookie_header(public))
    doc = BeautifulSoup(response.content, "html.parser")
    text = doc.get_text(" ", strip=True).casefold()
    if doc.select_one('input[type="password"]') or not any(
        marker in text for marker in ("image limit", "image points", "reset cost", "reset limit")
    ):
        raise ValueError("尚未确认 E-Hentai 个人页")
    result = {"E-Hentai": cookie_header(public), "ExHentai": "", "restricted_status": "未验证"}
    if not check_restricted:
        return json.dumps(result)
    restricted = cookie_fields(restricted_header, RESTRICTED_COOKIES)
    if any(restricted.get(name) != public[name] for name in IDENTITY):
        restricted = {name: public[name] for name in IDENTITY}
    try:
        response = website_get(RESTRICTED + "/", cookie_header(restricted))
        if not response.content.strip() or response.headers.get("Content-Type", "").startswith("image/"):
            raise ValueError("里站返回空白页或图片")
        gallery_page(response.content, RESTRICTED)
        restricted.update({cookie.name: cookie.value for cookie in response.cookies
                           if cookie.name in RESTRICTED_COOKIES and cookie.value})
    except (ValueError, SitePause, requests.RequestException) as error:
        result["restricted_status"] = str(error) if type(error) is ValueError else "里站网络请求失败或暂受限制"
    else:
        result["ExHentai"] = cookie_header(restricted)
        result["restricted_status"] = "已验证"
    return json.dumps(result)


def exchange_token(client_id, client_secret, value, verifier=""):
    form = {
        "client_id": client_id,
        "client_secret": client_secret,
        "include_policy": "true",
    }
    if verifier:
        form.update(grant_type="authorization_code", code=value, code_verifier=verifier,
                    redirect_uri=f"{APP_API}/web/v1/users/auth/pixiv/callback")
    else:
        form.update(grant_type="refresh_token", refresh_token=value)
    response = requests.post(TOKEN_URL, data=form,
                             headers={"User-Agent": "PixivAndroidApp/5.0.234 (Android)"},
                             allow_redirects=False, timeout=(8, 16))
    if response.status_code in (400, 401, 403):
        raise ValueError("Pixiv 拒绝授权，请重新登录")
    if response.status_code != 200:
        raise ValueError(f"Pixiv 授权服务返回 HTTP {response.status_code}")
    payload = response.json()
    payload = payload.get("response", payload)
    if not payload.get("access_token") or not payload.get("refresh_token"):
        raise ValueError("Pixiv 未返回完整授权")
    return json.dumps({
        key: payload[key] for key in ("access_token", "refresh_token", "expires_in")
    })


def app_get(path, token, params=None):
    response = requests.get(
        APP_API + path, params=params, allow_redirects=False, timeout=(8, 16),
        headers={"Authorization": f"Bearer {token}", "User-Agent": "PixivAndroidApp/5.0.234 (Android)",
                 "App-OS": "android", "App-OS-Version": "14", "App-Version": "5.0.234"},
    )
    if response.status_code == 401:
        raise ValueError("Pixiv 登录已失效，请重新登录")
    if response.status_code in (403, 429, 503):
        raise SitePause(f"Pixiv 返回 HTTP {response.status_code}", retry_delay(response.headers.get("Retry-After")))
    response.raise_for_status()
    body = response.json()
    if body.get("error"):
        raise ValueError("Pixiv 未返回作品结果")
    return body


def app_detail(work, token):
    novel = work.startswith("n:")
    media = "novel" if novel else "illust"
    result = app_get(f"/v{2 if novel else 1}/{media}/detail", token, {f"{media}_id": work.removeprefix("n:")})
    return work_details(result[media])


def app_page(kind, query, stream, cursor, token):
    novel = stream == "novels"
    media = "novel" if novel else "illust"
    params = {"filter": "for_android"}
    if kind == "作者":
        path = f"/v1/user/{media}s"
        params["user_id"] = query
        if not novel:
            params["type"] = "manga" if stream == "manga" else "illust"
    else:
        path = f"/v1/search/{media}"
        params.update(word=query, sort="date_desc", search_target="exact_match_for_tags")
        if novel:
            params["merge_plain_keyword_results"] = "true"
    if cursor:
        params["offset"] = int(cursor)
    body = app_get(path, token, params)
    rating = required_rating(query) if kind != "作者" else None
    items, published, details = [], {}, {}
    for row in body[f"{media}s"]:
        if rating is not None and str(row.get("x_restrict")) != str(rating):
            continue
        ident = str(int(row["id"]))
        work = ("n:" if novel else "") + ident
        prefix = "novel/show.php?id=" if novel else "artworks/"
        items.append((work, row.get("title") or f"#{ident}", f"{PIXIV}/{prefix}{ident}"))
        details[work] = work_details(row)
        if row.get("create_date"):
            try:
                date = datetime.fromisoformat(row["create_date"])
                if date.tzinfo is not None:
                    published[work] = date.timestamp()
            except ValueError:
                pass
    following = body.get("next_url")
    offset = ""
    if following:
        offset = parse_qs(urlsplit(following).query).get("offset", [""])[0]
        if not offset.isdecimal() or int(offset) <= int(cursor or 0):
            raise ValueError("Pixiv 返回了无法识别的翻页位置")
    return Page(items, offset, published=published, details=details)
