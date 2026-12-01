"""Bridge between the native app and ArtWatch's shared subscription store."""

import json
import re
import time
from contextlib import closing

import requests

from mobile_accounts import app_page, pixiv_browser_get
from sources import SitePause, detail_request, fetch
from store import accept, connect, next_scan, scan_streams, schedule_round, setting


SITES = ("Pixiv", "E-Hentai", "ExHentai")
KINDS = ("作者", "标签组合", "全部新作")


def open_db(path):
    db = connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS manual_work(
        rule INTEGER REFERENCES rules(id) ON DELETE CASCADE,
        stream TEXT, PRIMARY KEY(rule, stream))""")
    return db


def state(path):
    with closing(open_db(path)) as db:
        return json.dumps({
            "rules": [dict(row) for row in db.execute("SELECT * FROM rules ORDER BY id")],
            "history": [dict(row) for row in db.execute(
                "SELECT * FROM history ORDER BY found DESC,rowid DESC LIMIT 200")],
            "interval": int(setting(db, "interval", "15")),
            "next": int(setting(db, "auto_next", "-1")),
        })


def add(path, site, kind, query):
    targets = ("E-Hentai", "ExHentai") if site == "E-Hentai + ExHentai" else (site,)
    if any(target not in SITES for target in targets) or kind not in KINDS:
        raise ValueError("请选择订阅来源和类型")
    query = query.strip()
    if site == "Pixiv" and kind == "作者":
        match = re.fullmatch(r"(?:(?:https?://)?(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?users/)?([0-9]+)/?(?:[?#].*)?", query)
        if not match:
            raise ValueError("请输入 Pixiv 数字 ID 或画师主页")
        query = match[1]
    if kind == "全部新作":
        if site == "Pixiv":
            raise ValueError("请选择 Pixiv 作者或标签组合")
        query = kind
    if not query:
        raise ValueError("请输入订阅条件")
    with closing(open_db(path)) as db, db:
        result = db.executemany("INSERT OR IGNORE INTO rules(site,kind,query) VALUES(?,?,?)",
                                [(target, kind, query) for target in targets])
        if not result.rowcount:
            raise ValueError("这项订阅已经存在")


def update(path, rule_id, action, use_app_api=False):
    with closing(open_db(path)) as db, db:
        rule = db.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
        if not rule:
            return
        if action == "delete":
            db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        elif action == "pause":
            for table in ("manual_work", "auto_work"):
                db.execute(f"DELETE FROM {table} WHERE rule=?", (rule_id,))
            db.execute("UPDATE rules SET paused=1,status='已暂停' WHERE id=?", (rule_id,))
        elif action == "resume":
            db.execute("UPDATE rules SET paused=0,due=0,status='等待检查' WHERE id=?", (rule_id,))
        elif action == "check" and not rule["paused"]:
            streams = scan_streams(rule, use_app_api and rule["site"] == "Pixiv")
            db.executemany("INSERT OR IGNORE INTO manual_work VALUES (?,?)",
                           [(rule_id, stream) for stream in streams])
            db.execute("UPDATE rules SET status='等待手动检查' WHERE id=?", (rule_id,))


def set_interval(path, minutes):
    if not 15 <= minutes <= 1440:
        raise ValueError("检查间隔应为 15 到 1440 分钟")
    with closing(open_db(path)) as db, db:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('interval',?)", (str(minutes),))
        db.execute("UPDATE settings SET value=? WHERE key='auto_next' AND value<>'0'",
                   (str(int(time.time()) + minutes * 60),))


def session_changed(path, site, reset_scans=False):
    with closing(open_db(path)) as db, db:
        if reset_scans:
            for table in ("scans", "auto_work", "manual_work"):
                db.execute(f"DELETE FROM {table} WHERE rule IN (SELECT id FROM rules WHERE site=?)", (site,))
            # The new session may expose a different set of works. Rebuild its baseline.
            db.execute("UPDATE rules SET ready=0,last_ok=0 WHERE site=?", (site,))
        db.execute("DELETE FROM sites WHERE site=? AND note<>''", (site,))
        db.execute("UPDATE rules SET due=0,failures=0,status='等待检查' WHERE site=? AND paused=0", (site,))


def record_failure(db, rule, error, now, interval):
    delay = min(86400, max(900, interval) * 2 ** min(6, rule["failures"]))
    if isinstance(error, SitePause):
        delay = max(delay, error.seconds, 3600)
        message = str(error)
    elif isinstance(error, requests.RequestException):
        message = "网络请求失败"
    elif type(error) is ValueError:
        message = str(error)
    else:
        message = "无法读取站点结果"
    with db:
        db.execute("DELETE FROM manual_work WHERE rule=?", (rule["id"],))
        db.execute("DELETE FROM auto_work WHERE rule=?", (rule["id"],))
        if isinstance(error, SitePause):
            for table in ("auto_work", "manual_work"):
                db.execute(f"DELETE FROM {table} WHERE rule IN (SELECT id FROM rules WHERE site=?)", (rule["site"],))
            db.execute("INSERT OR REPLACE INTO sites VALUES (?,?,?)", (rule["site"], now + delay, message))
        db.execute("UPDATE rules SET due=?,failures=failures+1,status=? WHERE id=?",
                   (now + delay, message, rule["id"]))


def step(path, pixiv_cookie, public_cookie, restricted_cookie, pixiv_token="", oauth_error="", browser=None):
    """Run one request, or return the next time at which queued work can run."""
    use_app_api = bool(pixiv_token or oauth_error)
    cookies = dict(zip(SITES, (pixiv_cookie, public_cookie, restricted_cookie)))
    with closing(open_db(path)) as db:
        now = int(time.time())
        interval = int(setting(db, "interval", "15")) * 60
        manual = {row[0] for row in db.execute("SELECT DISTINCT rule FROM manual_work")}
        deadline, _ = schedule_round(db, now, interval, manual, use_app_api)
        candidate = db.execute("""
            SELECT r.*, q.stream, q.manual, COALESCE(s.due,0) AS site_due
            FROM (
                SELECT rule,stream,1 AS manual FROM manual_work
                UNION ALL
                SELECT rule,stream,0 FROM auto_work
                WHERE rule NOT IN (SELECT rule FROM manual_work)
            ) q
            JOIN rules r ON r.id=q.rule
            LEFT JOIN sites s ON s.site=r.site
            WHERE r.paused=0
            ORDER BY (COALESCE(s.due,0)>?),q.manual DESC,r.due,r.id,q.stream
            LIMIT 1""", (now,)).fetchone()
        if not candidate:
            return deadline or now + interval
        if candidate["site_due"] > now:
            return db.execute("""
                SELECT MIN(s.due) FROM sites s WHERE s.site IN (
                  SELECT site FROM rules WHERE id IN (SELECT rule FROM auto_work UNION SELECT rule FROM manual_work)
                )""").fetchone()[0]
        rule = candidate
        site, stream, is_manual = rule["site"], rule["stream"], bool(rule["manual"])
        scan = next_scan(db, rule, use_app_api and site == "Pixiv", stream=stream)
        with db:
            db.execute("INSERT OR REPLACE INTO sites VALUES (?,?,'')", (site, now + 30))
        try:
            if site == "Pixiv" and oauth_error:
                raise ValueError(oauth_error)
            if site == "Pixiv" and pixiv_token:
                page = app_page(rule["kind"], rule["query"], stream, scan["cursor"], pixiv_token)
            elif site == "Pixiv" and browser is not None:
                page = fetch(site, rule["kind"], rule["query"], "", stream, scan["cursor"], "",
                             pixiv_get=pixiv_browser_get(browser))
            else:
                page = fetch(site, rule["kind"], rule["query"], "", stream, scan["cursor"], cookies[site])
            finished = int(time.time())
            accept(db, rule, scan, page, finished, interval, manual=is_manual)
            if is_manual:
                current_scan = next_scan(db, rule, use_app_api and site == "Pixiv", stream=stream)
                if not current_scan["cursor"]:
                    with db:
                        for table in ("manual_work", "auto_work"):
                            db.execute(f"DELETE FROM {table} WHERE rule=? AND stream=?", (rule["id"], stream))
        except (ValueError, requests.RequestException, SitePause, KeyError, TypeError) as error:
            record_failure(db, rule, error, int(time.time()), interval)
        return -1


def pending(path):
    with closing(open_db(path)) as db:
        return json.dumps([dict(row) for row in db.execute(
            "SELECT site,work,title,url,found FROM history WHERE pending=1 ORDER BY found,rowid LIMIT 80")])


def mark_delivered(path, site, work):
    with closing(open_db(path)) as db, db:
        db.execute("UPDATE history SET pending=0 WHERE site=? AND work=?", (site, work))


def detail(path, site, work, cookie, pixiv_token="", browser=None):
    with closing(open_db(path)) as db:
        row = db.execute("SELECT * FROM history WHERE site=? AND work=?", (site, work)).fetchone()
        if row is None:
            return "{}"
        known = json.loads(row["detail"] or "{}")
        if any(known.get(key) is None for key in ("author", "pages", "tags")):
            try:
                if pixiv_token and site == "Pixiv":
                    from mobile_accounts import app_detail
                    additional = app_detail(work, pixiv_token)
                else:
                    additional = detail_request(site, work, row["url"], "", cookie,
                                                pixiv_get=pixiv_browser_get(browser) if browser is not None else None)
            except (ValueError, requests.RequestException, SitePause):
                if known:
                    return json.dumps(known)
                raise
            known.update({key: value for key, value in additional.items() if value is not None})
            with db:
                db.execute("UPDATE history SET detail=? WHERE site=? AND work=?",
                           (json.dumps(known), site, work))
        return json.dumps(known)
