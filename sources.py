import json
import re
import time
import unicodedata
from datetime import timezone
from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie, CookieError
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup


GALLERY_PROFILE_PREFIX = "artwatch-profile:"
PIXIV_BASE = "https://www.pixiv.net"
AO3_BASE = "https://archiveofourown.org"
AO3_HOSTS = {"archiveofourown.org", "www.archiveofourown.org", "archiveofourown.gay"}
LOFTER_API = "https://api.lofter.com/v2.0/blogHomePage.api"
LOFTER_BASE = "https://www.lofter.com"
LOFTER_TAG_API = LOFTER_BASE + "/dwr/call/plaincall/TagBean.search.dwr"
LOFTER_HOST = r"([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.lofter\.com"
LIST_DETAIL_SITES = ("AO3", "LOFTER")
GALLERY_KINDS = ("作者", "标签组合", "全部新作")
SUBSCRIPTION_KINDS = {
    "Pixiv": GALLERY_KINDS[:2],
    "E-Hentai": GALLERY_KINDS,
    "ExHentai": GALLERY_KINDS,
    "E-Hentai + ExHentai": GALLERY_KINDS,
    "AO3": ("作者", "标签"),
    "LOFTER": ("作者", "标签"),
}
AO3_TAG_ESCAPES = str.maketrans({"/": "*s*", "&": "*a*", ".": "*d*", "?": "*q*", "#": "*h*"})
AO3_USER_PATH = r"/users/([a-zA-Z0-9_]+)(?:/pseuds/([^/]+))?"
ATOM = "{http://www.w3.org/2005/Atom}"


def subscription_query(site, kind, query):
    if kind not in SUBSCRIPTION_KINDS.get(site, ()):
        raise ValueError("请选择订阅来源和类型")
    if kind == "全部新作":
        return kind
    query = query.strip()
    if not query or site in LIST_DETAIL_SITES and re.search(r"[\x00-\x1f\x7f]", query):
        raise ValueError("请输入订阅条件")
    if site == "Pixiv" and kind == "作者":
        match = re.fullmatch(r"(?:(?:https?://)?(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?users/)?([0-9]+)/?(?:[?#].*)?", query)
        if not match:
            raise ValueError("请输入 Pixiv 数字 ID 或画师主页链接")
        return match[1]
    if site == "AO3":
        return ao3_query(kind, query)
    if site == "LOFTER":
        return lofter_query(kind, query)
    return query


def ao3_query(kind, query):
    is_link = "://" in query or re.match(r"(?:www\.)?archiveofourown\.(?:org|gay)/", query, re.I)
    path = ""
    if is_link:
        parts = urlsplit(query if "://" in query else "https://" + query)
        if parts.scheme not in ("http", "https") or parts.netloc.lower() not in AO3_HOSTS:
            raise ValueError("请输入 AO3 官方站点链接")
        path = parts.path.rstrip("/")
    if kind == "作者":
        path = path.removesuffix("/profile").removesuffix("/works") if is_link else "/users/" + query
        match = re.fullmatch(AO3_USER_PATH, path)
        if match:
            user, pseud = match.groups()
            if pseud is None:
                return f"/users/{user}/works"
            name = unquote(pseud)
            if name not in (".", "..") and "/" not in name and not re.search(r"[\x00-\x1f\x7f]", name):
                return f"/users/{user}/pseuds/{quote(name, safe='')}/works"
        raise ValueError("请输入 AO3 用户名、作者主页或作品列表链接")
    if is_link:
        if re.fullmatch(r"/tags/[0-9]+/feed\.atom", path):
            return path
        match = re.fullmatch(r"/tags/([^/]+)(?:/works)?", path)
        if not match:
            raise ValueError("请输入 AO3 标签名称、标签页或 Atom 链接")
        query = unquote(match[1])
    return f"/tags/{quote(query.translate(AO3_TAG_ESCAPES), safe='*')}/works"


def lofter_query(kind, query):
    if kind == "作者":
        parts = urlsplit(query if "://" in query else "https://" + query)
        match = re.fullmatch(LOFTER_HOST, parts.netloc.lower())
        if parts.scheme in ("http", "https") and match and match[1] != "www" and parts.path.rstrip("/") in ("", "/view", "/archive"):
            return match[1]
        if re.fullmatch(LOFTER_HOST, query.lower() + ".lofter.com") and query.lower() != "www":
            return query.lower()
        raise ValueError("请输入 LOFTER 博主域名前缀或个人主页链接")
    if "://" not in query and not re.match(r"(?:www\.)?lofter\.com/", query, re.I):
        return query
    parts = urlsplit(query if "://" in query else "https://" + query)
    if parts.scheme in ("https", "http") and parts.netloc.lower() in ("www.lofter.com", "lofter.com"):
        tag = re.fullmatch(r"/tag/([^/]+)(?:/new)?/?", parts.path)
        if tag and unquote(tag[1]).strip():
            return unquote(tag[1]).strip()
    match = re.fullmatch(r"(.*?/lofter/tag/)([^/]+)(?:/new)?/?", parts.path)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or not match:
        raise ValueError("请输入 LOFTER 标签名、标签页或 RSSHub HTTPS 源")
    name = unquote(match[2])
    if not name.strip() or name in (".", ".."):
        raise ValueError("RSSHub 订阅链接中缺少 LOFTER 标签")
    name = quote(name, safe="")
    return urlunsplit(("https", parts.netloc.lower(), match[1] + name + "/new", parts.query, ""))


def pixiv_session_headers(cookie):
    return {"Cookie": cookie, "Referer": PIXIV_BASE + "/", "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest"}


class SitePause(Exception):
    def __init__(self, message, seconds):
        super().__init__(message)
        self.seconds = seconds


def retry_delay(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            date = parsedate_to_datetime(value)
            return max(0, int(date.replace(tzinfo=date.tzinfo or timezone.utc).timestamp() - time.time()))
        except (ValueError, TypeError, OverflowError):
            return 0


def lofter_session_cookie(header):
    if not header.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in header):
        raise ValueError("LOFTER 登录信息无效，请在设置中重新登录")
    jar = SimpleCookie()
    try:
        jar.load(header)
    except CookieError:
        pass
    selected = [f"{name}={item.coded_value}" for name, item in jar.items()
                if name.startswith("LOFTER_SESS") and item.value]
    if not selected:
        raise ValueError("请在设置中登录 LOFTER，再检查标签订阅")
    return "; ".join(selected)


def connection_url(site, query):
    if site == "AO3":
        return AO3_BASE + ("/works" if query.endswith("/feed.atom") else query)
    if site == "LOFTER":
        return LOFTER_BASE + "/tag/" + quote(query, safe="") + "/new"
    raise ValueError("请选择 AO3 或 LOFTER")


def pixiv_body(response):
    data = response.json()
    if data.get("error") or not isinstance(data.get("body"), dict):
        raise ValueError(data.get("message") or "Pixiv 返回了无法识别的结果")
    return data["body"]


def pixiv_works(body, kind):
    if kind == "作者":
        ids = set()
        for key in ("illusts", "manga"):
            values = body[key]
            if not isinstance(values, dict) and values != []:
                raise ValueError("画师目录格式已变化")
            ids.update(values)
        return [(i, f"作品 #{i}", f"https://www.pixiv.net/artworks/{i}") for i in sorted(ids, key=int, reverse=True)]
    data = body["illustManga"]["data"]
    if not isinstance(data, list):
        raise ValueError("标签搜索结果格式已变化")
    result = []
    for item in data:
        if item.get("isAdContainer"):
            continue
        i = str(item["id"])
        if not i.isdecimal():
            raise ValueError("作品编号异常")
        result.append((i, item.get("title") or f"作品 #{i}", f"https://www.pixiv.net/artworks/{i}"))
    return result


def gallery_page(html, base):
    soup = BeautifulSoup(html, "html.parser")
    words = soup.get_text(" ", strip=True)
    if re.search(r"temporarily banned|excessive pageloads|opening pages too fast", words, re.I):
        duration = sum(int(n) * {"day":86400, "hour":3600, "minute":60, "second":1}[unit.lower()]
                       for n, unit in re.findall(r"(\d+)\s*(day|hour|minute|second)s?\b", words, re.I))
        raise SitePause("站点提示访问过快", (duration + 60) if duration else 86400)
    items = {}
    details = {}
    for label in soup.select(".glink"):
        anchor = label.find_parent("a") or label.find("a")
        if anchor is None and label.name == "a":
            anchor = label
        href = anchor.get("href", "") if anchor else ""
        match = re.fullmatch(r"(?:" + re.escape(base) + r")?/g/(\d+)/([0-9a-fA-F]+)/?", href)
        if match:
            i, token = match.groups()
            items[i] = (i, label.get_text(" ", strip=True), f"{base}/g/{i}/{token}/")
            listing=label.find_parent('tr') or label.find_parent(class_='gl1t')
            if listing:
                count=re.search(r'([\d,]+)\s+pages?\b',listing.get_text(' ',strip=True),re.I)
                artists=[tag['title'][7:] for tag in listing.select('[title^="artist:"]')]
                details[i]=dict(author='、'.join(dict.fromkeys(artists)) or None,
                                pages=int(count[1].replace(',','')) if count else None)
    if not items and not (soup.select_one('input[name="f_search"]') and "No hits found" in words):
        raise ValueError("无法识别搜索列表，请检查站点是否要求登录或验证")
    link = soup.select_one("a#unext[href], a#dnext[href]")
    cursor = ""
    if link:
        cursor = parse_qs(urlsplit(link["href"]).query).get("next", [""])[0]
        if not cursor.isdecimal():
            raise ValueError("下一页地址已变化")
    return Page(list(items.values()), cursor, details=details)


@dataclass
class Page:
    items: list
    cursor: str = ""
    limited: bool = False
    published: dict | None = None
    details: dict | None = None


def work_details(row):
    tags=row.get("tags")
    if isinstance(tags,dict):
        tags=tags.get("tags")
    if isinstance(tags,list):
        tags=[tag.get("name") or tag.get("tag") if isinstance(tag,dict) else tag for tag in tags]
        tags=list(dict.fromkeys(tag for tag in tags if isinstance(tag,str) and tag))
    length=row.get("page_count",row.get("pageCount"))
    pages=int(length) if str(length).isdecimal() and int(length)>0 else None
    return dict(author=(row.get("user") or {}).get("name") or row.get("userName"), pages=pages, tags=tags)


def detail_request(site, work, url, proxy, cookie, *, pixiv_get=None):
    headers = pixiv_session_headers(cookie) if site == "Pixiv" and cookie else ({"Cookie": cookie} if cookie else {})
    opts=dict(headers=headers,proxies={"https":proxy} if proxy else None,timeout=(6,15),allow_redirects=False)
    if site=="Pixiv":
        ident=work.removeprefix("n:")
        if not ident.isdecimal():
            raise ValueError("作品编号无效")
        media="novel" if work.startswith("n:") else "illust"
        endpoint = f"{PIXIV_BASE}/ajax/{media}/{ident}"
        response = pixiv_get(endpoint) if pixiv_get else requests.get(endpoint, **opts)
        response.raise_for_status()
        body=pixiv_body(response)
        if str(body.get("id"))!=ident:
            raise ValueError("未取得该作品详情")
        return work_details(body)
    base={"E-Hentai":"https://e-hentai.org", "ExHentai":"https://exhentai.org"}[site]
    if not re.fullmatch(re.escape(base)+r"/g/"+re.escape(work)+r"/[0-9a-fA-F]+/?",url):
        raise ValueError("画廊地址无效")
    if cookie.startswith(GALLERY_PROFILE_PREFIX):
        import gallery_session
        response=gallery_session.read_page(cookie,site,url,proxy)
    else:
        response=requests.get(url,**opts)
    response.raise_for_status()
    soup=BeautifulSoup(response.content,"html.parser")
    if not soup.select_one("#gdd") or not soup.select_one("#taglist"):
        raise ValueError("无法读取画廊详情，请检查访问权限")
    tags=[]
    artists=[]
    for row in soup.select("#taglist tr"):
        namespace=row.select_one(".tc")
        if namespace:
            ns=namespace.get_text(strip=True).rstrip(":")
            for link in row.select("td a[id^='ta_']"):
                tag=link.get_text(strip=True)
                tags.append(f"{ns}:{tag}")
                if ns=="artist":
                    artists.append(tag)
    length=re.search(r"Length:\s*([\d,]+)\s+pages?",soup.select_one("#gdd").get_text(" ",strip=True),re.I)
    return dict(author="、".join(artists) or "未标注", pages=int(length[1].replace(",","")) if length else None,tags=tags)


def required_rating(query):
    terms = unicodedata.normalize("NFKC", query).upper().split()
    if "OR" in terms:
        return None
    if "R-18G" in terms:
        return 2
    if "R-18" in terms:
        return 1
    return None


def suggest(site, word, proxy=""):
    opts = {"timeout": (4, 6), "proxies": {"https": proxy} if proxy else None}
    if site == "Pixiv":
        response = requests.get("https://www.pixiv.net/rpc/cps.php", params={"keyword": word, "lang": "zh"},
                                headers={"Referer": "https://www.pixiv.net/"}, **opts)
        response.raise_for_status()
        return [row["tag_name"] for row in response.json()["candidates"]][:10]
    response = requests.post("https://api.e-hentai.org/api.php", json={"method":"tagsuggest","text":word},
                             headers={"Referer":"https://e-hentai.org/"}, **opts)
    response.raise_for_status()
    tags = response.json()["tags"]
    return [f'{row["ns"]}:{row["tn"]}' for row in tags.values()][:10] if tags else []


def fetch(site, kind, query, proxy, stream, cursor, cookie, *, pixiv_get=None, ao3_get=None):
    if site == "AO3":
        if cookie.startswith(GALLERY_PROFILE_PREFIX):
            from gallery_session import read_ao3
            ao3_get = lambda url, params: read_ao3(cookie, url, proxy, params)
        return ao3_fetch(query, cursor, proxy, ao3_get)
    if site == "LOFTER":
        return lofter_fetch(kind, query, cursor, proxy, cookie)
    params = {}
    rating = None
    if site == "Pixiv":
        base = PIXIV_BASE
        if kind == "作者":
            url = f"{base}/ajax/user/{query}/profile/all"
        else:
            rating = required_rating(query)
            if rating is not None and not (cookie or pixiv_get):
                raise ValueError("需要 Pixiv 登录 · 请在设置中连接账号")
            url = f"{base}/ajax/search/{stream}/{quote(query, safe='')}"
            params = dict(word=query, order="date_d", s_mode="s_tag_full", mode="r18" if rating else "all", p=int(cursor or 1))
    else:
        base = {"E-Hentai":"https://e-hentai.org", "ExHentai":"https://exhentai.org"}[site]
        if site == "ExHentai" and not cookie:
            raise ValueError("请在设置中添加 ExHentai 登录信息")
        url = base + "/"
        term = 'artist:"' + query + '$"' if kind == "作者" else query
        params = {} if kind == "全部新作" else {"f_search": term}
        if cursor:
            params["next"] = cursor
    headers = {"Referer": base + "/", "User-Agent": "ArtWatch/0.2 (personal update notifier)"}
    if cookie:
        if site == "Pixiv":
            headers = pixiv_session_headers(cookie)
        else:
            headers["Cookie"] = cookie
    if site == "Pixiv" and pixiv_get:
        response = pixiv_get(url, params)
    elif site!="Pixiv" and cookie.startswith(GALLERY_PROFILE_PREFIX):
        import gallery_session
        response=gallery_session.read_page(cookie,site,url,proxy,params)
    else:
        response = requests.get(url, params=params, headers=headers, allow_redirects=False,
                                proxies={"https": proxy} if proxy else None, timeout=(8, 16))
    if response.is_redirect or response.status_code == 401:
        raise ValueError("站点要求重新登录，请更新登录信息")
    if response.status_code in (403, 429, 503):
        raise SitePause(f"站点返回 HTTP {response.status_code}", retry_delay(response.headers.get("Retry-After")))
    response.raise_for_status()
    if site != "Pixiv":
        return gallery_page(response.content, base)
    body = pixiv_body(response)
    if kind == "作者":
        works = pixiv_works(body, kind)
        novels = body["novels"]
        if not isinstance(novels, dict) and novels != []:
            raise ValueError("小说目录格式已变化")
        works.extend(novel(str(i), "") for i in novels)
        return Page(works)
    group = body["novel" if stream == "novels" else "illustManga"]
    if rating is not None:
        records = [row for row in group["data"] if not row.get("isAdContainer")]
        visible = [row for row in records if str(row.get("xRestrict")) == str(rating) and not row.get("isMasked")]
        if records and not visible or not records and str(query).upper().strip() in ("R-18", "R-18G") and not cursor:
            raise ValueError("未读到目标分级 · 请检查 Pixiv 登录和账号的作品显示设置")
        group["data"] = visible
    if stream == "novels":
        works = [novel(str(i["id"]), i.get("title")) for i in group["data"] if not i.get("isAdContainer")]
    else:
        works = pixiv_works(body, kind)
    number = int(cursor or 1)
    last = int(group["lastPage"])
    again = str(number + 1) if number < last else ""
    page_size = 30 if stream == "novels" else 60
    limited = number == last and int(group["total"]) > last * page_size
    prefix="n:" if stream=="novels" else ""
    details={prefix+str(row["id"]):work_details(row) for row in group["data"] if row.get("id")}
    return Page(works, again, limited, details=details)


def novel(i, title):
    if not i.isdecimal():
        raise ValueError("小说编号异常")
    return f"n:{i}", title or f"小说 #{i}", f"https://www.pixiv.net/novel/show.php?id={i}"


def public_response(request, url, proxy, *, headers=None, **kwargs):
    headers = {"User-Agent": "ArtWatch/0.2 (personal update notifier)", **(headers or {})}
    return request(url, headers=headers,
                       allow_redirects=False, proxies={"https": proxy} if proxy else None,
                       timeout=(8, 16), **kwargs)


def check_public_response(response, *, ao3=False):
    if ao3 and response.headers.get("cf-mitigated", "").lower() == "challenge":
        raise SitePause("AO3 要求浏览器验证，请在设置中连接 AO3", retry_delay(response.headers.get("Retry-After")))
    if response.status_code in (429, 503):
        raise SitePause(f"站点返回 HTTP {response.status_code}", retry_delay(response.headers.get("Retry-After")))
    if response.status_code in (401, 403, 404):
        raise ValueError(f"无法访问订阅来源（HTTP {response.status_code}），请检查地址和访问权限")
    response.raise_for_status()
    return response


def ao3_fetch(path, cursor, proxy, browser_get=None):
    atom = path.endswith("/feed.atom")
    params = None if atom else {"work_search[sort_column]": "created_at", "work_search[sort_direction]": "desc", "page": cursor or "1"}
    url = AO3_BASE + path
    for _ in range(3):
        response = browser_get(url, params) if browser_get else public_response(requests.get, url, proxy, params=params)
        check_public_response(response, ao3=True)
        if not response.is_redirect:
            if urlsplit(response.url or url).path in ("/users/login", "/lost_cookie"):
                raise ValueError("请在设置中重新连接 AO3 并确认登录状态")
            if atom:
                return feed_page(response.content, "AO3")
            return ao3_page(response.content, int(params["page"]))
        target = urlsplit(urljoin(url, response.headers["Location"]))
        if target.scheme != "https" or target.netloc.lower() not in AO3_HOSTS or not re.fullmatch(r"/tags/[^/]+/works/?", target.path):
            break
        url = AO3_BASE + target.path
    raise ValueError("无法打开 AO3 作品列表，请检查作者或标签是否有公开作品列表")


def ao3_work(link):
    parts = urlsplit(link)
    match = re.fullmatch(r"/works/([0-9]+)/?", parts.path)
    if match and (not parts.netloc or parts.netloc.lower() in AO3_HOSTS):
        ident = match[1]
        return ident, f"{AO3_BASE}/works/{ident}"
    raise ValueError("AO3 返回了无法识别的作品链接")


def ao3_page(html, number):
    soup = BeautifulSoup(html, "html.parser")
    listing = soup.select_one("ol.work.index")
    if listing is None:
        raise ValueError("无法识别 AO3 作品列表，请检查站点是否可访问")
    items, details = {}, {}
    for row in listing.find_all("li", recursive=False):
        if "mystery" in row.get("class", ()):
            continue
        link = row.select_one("h4.heading a[href^='/works/']")
        if link is None:
            raise ValueError("AO3 作品列表格式已变化")
        ident, url = ao3_work(link["href"])
        items[ident] = (ident, link.get_text(" ", strip=True) or f"作品 #{ident}", url)
        authors = [a.get_text(" ", strip=True) for a in row.select('h4.heading a[rel~="author"]')]
        tags = [a.get_text(" ", strip=True) for a in row.select("h5.fandoms a.tag, ul.tags a.tag")]
        details[ident] = list_details(authors, tags)
    next_link = soup.select_one('.pagination a[rel~="next"][href], .pagination .next a[href]')
    cursor = ""
    if next_link:
        cursor = parse_qs(urlsplit(next_link.get("href", "")).query).get("page", [""])[0]
        if cursor != str(number + 1):
            raise ValueError("AO3 下一页地址已变化")
    return Page(list(items.values()), cursor, details=details)


def lofter_work(link):
    parts = urlsplit(link)
    match = re.fullmatch(r"/post/([0-9a-f]+)_([0-9a-f]+)/?", parts.path, re.I)
    if parts.scheme in ("http", "https") and re.fullmatch(LOFTER_HOST, parts.netloc.lower()) and match:
        token = "_".join(match.groups()).lower()
        return str(int(match[2], 16)), f"https://{parts.netloc.lower()}/post/{token}"
    raise ValueError("LOFTER 返回了无法识别的文章链接")


def lofter_fetch(kind, query, cursor, proxy, cookie=""):
    if kind == "标签":
        if query.startswith("https://"):
            response = check_public_response(public_response(requests.get, query, proxy))
            return feed_page(response.content, "LOFTER")
        if cookie.startswith(GALLERY_PROFILE_PREFIX):
            from gallery_session import read_lofter_cookie
            cookie = read_lofter_cookie(cookie, proxy)
        return lofter_tag_fetch(query, proxy, cookie)
    limit = 50
    offset = int(cursor or 0)
    response = check_public_response(public_response(requests.post, LOFTER_API, proxy, params={"product": "lofter-iphone-10.0.0"},
                               data={"blogdomain": f"{query}.lofter.com", "checkpwd": 1, "following": 0,
                                     "limit": limit, "method": "getPostLists", "needgetpoststat": 1,
                                     "offset": offset, "postdigestnew": 1, "supportposttypes": "1,2,3,4,5,6"}))
    body = response.json()
    if body["meta"]["status"] != 200:
        raise ValueError("无法读取 LOFTER 博主的公开文章，请检查域名和访问权限")
    result = body["response"]
    posts = result["posts"]
    if not isinstance(posts, list):
        raise ValueError("LOFTER 文章列表格式已变化")
    items, details, published = {}, {}, {}
    for row in posts:
        post = row["post"]
        item, detail = lofter_post(post, query)
        ident = item[0]
        items[ident], details[ident] = item, detail
        if post.get("publishTime"):
            published[ident] = int(post["publishTime"]) / 1000
    next_offset = ""
    if len(posts) >= limit:
        reported = result.get("offset")
        if not isinstance(reported, int) or reported <= offset:
            raise ValueError("LOFTER 下一页位置已变化")
        next_offset = str(reported)
    return Page(list(items.values()), next_offset, published=published, details=details)


def lofter_post(post, fallback):
    ident, url = lofter_work(post["blogPageUrl"])
    author = (post.get("blogInfo") or {}).get("blogNickName")
    title = (post.get("title") or post.get("noticeLinkTitle") or "").strip()
    if not title:
        title = BeautifulSoup(post.get("digest") or "", "html.parser").get_text(" ", strip=True)[:100]
    tags = post.get("tagList")
    if not isinstance(tags, list):
        tags = (post.get("tag") or "").split(",")
    return (ident, title or f"{author or fallback}的文章", url), list_details([author], tags)


def lofter_tag_fetch(tag, proxy, cookie):
    header = lofter_session_cookie(cookie)
    limit = 20
    name = quote(tag, safe="")
    params = ("string:" + name, "number:0", "string:", "string:new", "boolean:false",
              "number:0", f"number:{limit}", "number:0", "number:0")
    response = public_response(requests.post, LOFTER_TAG_API, proxy,
                               headers={"Cookie": header, "Referer": LOFTER_BASE + "/tag/" + name},
                               data={"callCount": "1", "scriptSessionId": "", "httpSessionId": "",
                                     "c0-scriptName": "TagBean", "c0-methodName": "search", "c0-id": "0", "batchId": "1",
                                     **{f"c0-param{index}": value for index, value in enumerate(params)}})
    if response.is_redirect or response.status_code in (401, 403):
        raise ValueError("LOFTER 标签会话不可用，请在设置中重新登录 LOFTER")
    check_public_response(response)
    page = lofter_tag_page(response.content.decode("utf-8-sig"), limit)
    if not page.items:
        # LOFTER also returns an empty callback when the Cookie has expired.
        tag_page = public_response(requests.get, connection_url("LOFTER", tag), proxy, headers={"Cookie": header})
        if tag_page.is_redirect or tag_page.status_code in (401, 403):
            raise ValueError("LOFTER 标签会话不可用，请在设置中重新登录 LOFTER")
        check_public_response(tag_page)
        if not tag_page.content.strip():
            raise ValueError("未能确认 LOFTER 标签页，请在设置中重新登录 LOFTER")
    return page


# DWR emits JavaScript assignments. Read the data fields as literals without running the response.
DWR_STRING = r'"(?:[^"\\]|\\[\s\S])*"'
DWR_STATEMENT = re.compile(
    r'''dwr\.engine\._remoteHandleCallback\(\s*['"]?\d+['"]?\s*,\s*['"]?0['"]?\s*,\s*(?P<result>s\d+|\[[^\]]*\])\s*\)\s*;'''
    rf'|(?P<object>s\d+)\.(?P<field>\w+)\s*=\s*(?P<value>{DWR_STRING}|s\d+|\d+|null)\s*;'
    r'|var\s+(?P<array>s\d+)\s*=\s*\[\s*\]\s*;'
    r'|(?P<indexed>s\d+)\[(?P<index>\d+)\]\s*=\s*(?P<ref>s\d+)\s*;'
    rf'|{DWR_STRING}'
)
DWR_ESCAPE = re.compile(r'''\\(?:x([0-9a-fA-F]{2})|(')|.)''', re.S)


def lofter_tag_page(script, limit):
    callback = None
    arrays, fields = {}, {}
    allowed = {"post", "blogPageUrl", "title", "noticeLinkTitle", "blogInfo", "blogNickName", "tag", "digest", "publishTime"}
    for statement in DWR_STATEMENT.finditer(script):
        if statement["result"] is not None:
            callback = statement["result"]
            break
        if statement["array"]:
            arrays[statement["array"]] = {}
        if statement["indexed"] in arrays:
            arrays[statement["indexed"]][int(statement["index"])] = statement["ref"]
        if statement["field"] in allowed:
            value = statement["value"]
            if value.startswith('"'):
                value = json.loads(DWR_ESCAPE.sub(lambda m: r"\u00" + m[1] if m[1] else m[2] or m[0], value))
            elif value == "null":
                value = None
            fields.setdefault(statement["object"], {})[statement["field"]] = value
    if callback is None:
        raise ValueError("LOFTER 未返回标签列表，请在设置中重新登录或稍后重试")
    if callback.startswith("["):
        refs = [ref.strip() for ref in callback[1:-1].split(",")] if callback[1:-1].strip() else []
    elif callback in arrays:
        refs = [ref for _, ref in sorted(arrays[callback].items())]
    else:
        raise ValueError("LOFTER 标签列表格式已变化")
    if not all(re.fullmatch(r"s\d+", ref) for ref in refs):
        raise ValueError("LOFTER 标签列表格式已变化")
    items, details, published = {}, {}, {}
    for ref in refs:
        row = fields.get(ref, {})
        post = dict(fields.get(row.get("post") or ref, {}))
        if not post.get("blogPageUrl"):
            raise ValueError("LOFTER 标签文章格式已变化")
        post["blogInfo"] = fields.get(post.get("blogInfo"), {})
        item, detail = lofter_post(post, "LOFTER")
        ident = item[0]
        items[ident], details[ident] = item, detail
        if str(post.get("publishTime", "")).isdigit():
            published[ident] = int(post["publishTime"]) / 1000
    return Page(list(items.values()), limited=len(refs) >= limit, published=published, details=details)


def list_details(authors, tags):
    return {"author": "、".join(dict.fromkeys(a for a in authors if a)) or None,
            "tags": list(dict.fromkeys(t.strip() for t in tags if isinstance(t, str) and t.strip()))}


def feed_page(xml, site):
    error = ("无法读取 LOFTER 标签源，请确认 RSSHub 已配置 LOFTER_COOKIE"
             if site == "LOFTER" else "无法读取 AO3 标签的 Atom 源")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError(error) from exc
    items, details = {}, {}
    if site == "AO3" and root.tag == ATOM + "feed":
        for row in root.findall(ATOM + "entry"):
            link = next((a.get("href", "") for a in row.findall(ATOM + "link")
                         if a.get("rel", "alternate") == "alternate"), "")
            ident, url = ao3_work(link)
            title = row.findtext(ATOM + "title", "").strip()
            items[ident] = (ident, title or f"作品 #{ident}", url)
            summary = BeautifulSoup(row.findtext(ATOM + "summary", ""), "html.parser")
            authors = [a.text or "" for a in row.findall(ATOM + "author/" + ATOM + "name")]
            tags = [a.get_text(" ", strip=True) for a in summary.select("ul:last-child li a[href*='/tags/']")]
            details[ident] = list_details(authors, tags)
        limit = 25
    elif site == "LOFTER" and root.tag == "rss" and root.find("channel") is not None:
        for row in root.findall("channel/item"):
            ident, url = lofter_work(row.findtext("link", "").strip())
            title = row.findtext("title", "").strip()
            items[ident] = (ident, title or f"文章 #{ident}", url)
            author = row.findtext("{http://purl.org/dc/elements/1.1/}creator") or row.findtext("author")
            details[ident] = list_details([author], [a.text for a in row.findall("category")])
        limit = 20
    else:
        raise ValueError(error)
    return Page(list(items.values()), limited=len(items) >= limit, details=details)

