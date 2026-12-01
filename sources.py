import re
import time
import unicodedata
from datetime import timezone
from email.utils import parsedate_to_datetime
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

import requests
from bs4 import BeautifulSoup


GALLERY_PROFILE_PREFIX = "artwatch-profile:"
PIXIV_BASE = "https://www.pixiv.net"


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


def fetch(site, kind, query, proxy, stream, cursor, cookie, *, pixiv_get=None):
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

