"""Use the bundled pixiv-cli for interactive OAuth and authenticated subscriptions."""
import json
import subprocess
import sys
from pathlib import Path

from sources import Page, SitePause, required_rating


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


def result(proc, stdout, stderr):
    if proc.returncode:
        error = stderr.lower()
        if b"429" in error or b"rate limit" in error:
            raise SitePause("Pixiv 暂停请求", 900)
        if b"not logged in" in error or b"invalid_grant" in error or b"401" in error:
            raise ValueError("Pixiv 登录已失效，请在设置中重新连接账号")
        if b"timeout" in error or b"deadline" in error:
            raise ValueError("Pixiv 连接超时，请检查网络或代理后重试")
        raise ValueError("Pixiv 操作失败，请检查代理和浏览器授权结果后重试")
    return json.loads(stdout)


def run(args, proxy="", cancel=None):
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
    number = int(cursor or 1)
    args = ["--page", str(number), "--limit", "30"]
    rating = required_rating(query) if kind != "作者" else None
    if kind == "作者":
        if not novels:
            args.extend(["--type", "manga" if stream == "manga" else "illust"])
        args = ["user", "novels" if novels else "artworks", query, *args]
    else:
        args = ["search", "--search-by", "tag-exact", "--sort", "date_desc", "--type",
                "novel" if novels else "artwork", *args]
        if rating:
            args.extend(["--rating", "r18g" if rating == 2 else "r18"])
        args.extend(["--", query])
    data = run(args, proxy)
    items = []
    for row in data["records"]:
        if rating and str(row.get("x_restrict")) != str(rating):
            continue
        ident = str(int(row["id"]))
        prefix = "novel/show.php?id=" if novels else "artworks/"
        items.append((("n:" if novels else "") + ident, row.get("title") or "#" + ident,
                      "https://www.pixiv.net/" + prefix + ident))
    pagination = data["pagination"]
    following = ""
    if pagination["has_more"]:
        next_page = int(pagination["next_page"])
        if next_page <= number:
            raise ValueError("Pixiv 返回了重复的分页位置")
        following = str(next_page)
    return Page(items, following)
