"""Use the bundled pixiv-cli for interactive OAuth and authenticated subscriptions."""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from requests.utils import get_environ_proxies, select_proxy

from sources import Page, SitePause, required_rating, work_details


SESSION_KEY = "oauth:Pixiv"


def executable():
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent / "dist"
    path = base / "tools" / "pixiv.exe"
    if not path.is_file():
        raise ValueError("缺少 Pixiv 登录组件。请完整解压 Windows 发布包。")
    return str(path)


def network_proxy(explicit, args):
    if args[0] == "whoami":
        return ""
    target = "https://oauth.secure.pixiv.net/auth/token" if args[:2] == ["auth", "login"] else "https://app-api.pixiv.net/"
    return explicit or select_proxy(target, get_environ_proxies(target)) or ""


def result(proc, stdout, stderr):
    if proc.returncode:
        lines = stderr.decode("utf-8", errors="replace").strip().splitlines()
        error = lines[-1].casefold() if lines else ""
        if "429" in error or "rate limit" in error or "限流" in error:
            raise SitePause("Pixiv 暂停请求", 900)
        if "invalid_grant" in error:
            raise ValueError("Pixiv 拒绝了本次授权码，请关闭旧页并从 ArtWatch 发起新登录。")
        if any(word in error for word in ("not logged in", "401", "未登录")):
            raise ValueError("Pixiv 登录已失效，请在设置中重新连接账号")
        if any(word in error for word in ("timeout", "timed out", "deadline", "超时", "actively refused", "connectex", "connection refused", "连接失败")):
            raise ValueError("Pixiv 连接超时或连接被拒绝，请检查系统代理或设置里的代理地址。")
        if any(word in error for word in ("x509", "certificate", "证书")):
            raise ValueError("无法验证 Pixiv 的 HTTPS 证书，请检查网络。")
        status = re.search(r"(?:http(?:/[\d.]+)?|status(?: code)?|状态码)[^\d]{0,12}([45]\d\d)\b", error)
        if status:
            raise ValueError(f"Pixiv 请求返回 HTTP {status[1]}，请检查账号授权。")
        raise ValueError(f"Pixiv 组件未完成操作（退出码 {proc.returncode}），未能确认具体原因。")
    return json.loads(stdout)


def run(args, proxy="", cancel=None):
    proxy = network_proxy(proxy, args)
    options = ["--json"]
    if proxy:
        options.extend(["--proxy", proxy])
    index = args.index("--") if "--" in args else len(args)
    command = [executable(), *args[:index], *options, *args[index:]]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            if cancel is None:
                stdout, stderr = proc.communicate(timeout=90)
            else:
                while not cancel.is_set():
                    try:
                        stdout, stderr = proc.communicate(timeout=0.4)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                else:
                    return None
            return result(proc, stdout, stderr)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


def authorize(proxy, cancel):
    account = run(["auth", "login", "--use", "--timeout", "10m"], proxy, cancel)
    if account is None:
        return None
    uid = str(account.get("user_id", ""))
    if not uid.isdecimal() or int(uid) <= 0:
        raise ValueError("Pixiv 未确认登录账号")
    return uid


def app_page(kind, query, stream, cursor, proxy, uid):
    account = run(["whoami"])
    if str(account.get("user_id")) != uid:
        raise ValueError("当前 Pixiv 账号与订阅连接不一致，请重新连接")
    novels = stream == "novels"
    # Numeric cursors from older releases index 30-item pages. A new cycle
    # carries its batch size so offsets stay consistent across upgrades.
    if "/" in cursor:
        size, number = map(int, cursor.split("/"))
    else:
        size, number = (30, int(cursor)) if cursor else (120, 1)
    args = ["--page", str(number), "--limit", str(size)]
    rating = required_rating(query) if kind != "作者" else None
    if kind == "作者":
        if not novels:
            args.extend(["--type", "manga" if stream == "manga" else "illust"])
        args = ["user", "novels" if novels else "artworks", query, *args]
    else:
        args = ["search", "--search-by", "tag-exact", "--sort", "date_desc", "--type",
                "novel" if novels else "artwork", *args]
        if rating and not novels:
            args.extend(["--rating", "r18g" if rating == 2 else "r18"])
        args.extend(["--", query])
    data = run(args, proxy)
    items = []
    published = {}
    details = {}
    for row in data["records"]:
        if rating and str(row.get("x_restrict")) != str(rating):
            continue
        ident = str(int(row["id"]))
        prefix = "novel/show.php?id=" if novels else "artworks/"
        key = ("n:" if novels else "") + ident
        details[key]=work_details(row)
        items.append((key, row.get("title") or "#" + ident, "https://www.pixiv.net/" + prefix + ident))
        if row.get("published_at"):
            try:
                dt = datetime.fromisoformat(row["published_at"])
                if dt.tzinfo:
                    published[key] = dt.timestamp()
            except ValueError:
                pass
    pagination = data["pagination"]
    following = ""
    if pagination["has_more"]:
        next_page = int(pagination["next_page"])
        if next_page <= number:
            raise ValueError("Pixiv 返回了重复的分页位置")
        following = f"{size}/{next_page}"
    return Page(items, following, published=published,details=details)
