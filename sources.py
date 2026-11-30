import re
import time
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup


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


def galleries(html):
    soup = BeautifulSoup(html, "html.parser")
    words = soup.get_text(" ", strip=True)
    if re.search(r"temporarily banned|excessive pageloads|opening pages too fast", words, re.I):
        duration = sum(int(n) * {"day":86400, "hour":3600, "minute":60, "second":1}[unit.lower()]
                       for n, unit in re.findall(r"(\d+)\s*(day|hour|minute|second)s?\b", words, re.I))
        raise SitePause("站点提示访问过快", (duration + 60) if duration else 86400)
    items = {}
    for label in soup.select(".glink"):
        anchor = label.find_parent("a") or label.find("a")
        if anchor is None and label.name == "a":
            anchor = label
        href = anchor.get("href", "") if anchor else ""
        match = re.fullmatch(r"(?:https://e-hentai\.org)?/g/(\d+)/([0-9a-fA-F]+)/?", href)
        if match:
            i, token = match.groups()
            items[i] = (i, label.get_text(" ", strip=True), f"https://e-hentai.org/g/{i}/{token}/")
    if not items and not (soup.select_one('input[name="f_search"]') and "No hits found" in words):
        raise ValueError("无法识别搜索列表，请检查站点是否要求登录或验证")
    return list(items.values())


def fetch(site, kind, query, proxy):
    params = {}
    if site == "Pixiv":
        base = "https://www.pixiv.net"
        if kind == "作者":
            url = f"{base}/ajax/user/{query}/profile/all"
        else:
            url = f"{base}/ajax/search/artworks/{quote(query, safe='')}"
            params = dict(word=query, order="date_d", s_mode="s_tag_full", mode="all", p=1)
    else:
        base = "https://e-hentai.org"
        url = base + "/"
        term = 'artist:"' + query + '$"' if kind == "作者" else query
        params = {"f_search": term}
    response = requests.get(url, params=params, headers={"Referer": base + "/", "User-Agent": "ArtWatch/0.1 (personal update notifier)"},
                            proxies={"https": proxy} if proxy else None, timeout=(8, 16))
    if response.status_code in (403, 429, 503):
        raise SitePause(f"站点返回 HTTP {response.status_code}", retry_delay(response.headers.get("Retry-After")))
    response.raise_for_status()
    return pixiv_works(pixiv_body(response), kind) if site == "Pixiv" else galleries(response.content)

