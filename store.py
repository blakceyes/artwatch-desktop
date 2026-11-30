import sqlite3
import json
from sources import required_rating


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS rules(
            id INTEGER PRIMARY KEY AUTOINCREMENT, site TEXT, kind TEXT, query TEXT,
            ready INTEGER DEFAULT 0, last_ok INTEGER DEFAULT 0, due INTEGER DEFAULT 0,
            status TEXT DEFAULT '等待首次检查', failures INTEGER DEFAULT 0, UNIQUE(site, kind, query));
        CREATE TABLE IF NOT EXISTS seen(rule INTEGER REFERENCES rules(id) ON DELETE CASCADE,
            work TEXT, PRIMARY KEY(rule,work));
        CREATE TABLE IF NOT EXISTS history(site TEXT, work TEXT, title TEXT, url TEXT, found INTEGER,
            pending INTEGER DEFAULT 1, PRIMARY KEY(site,work));
        CREATE TABLE IF NOT EXISTS sites(site TEXT PRIMARY KEY, due INTEGER, note TEXT);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS scans(
            rule INTEGER REFERENCES rules(id) ON DELETE CASCADE, stream TEXT, due INTEGER DEFAULT 0,
            anchor TEXT, head TEXT DEFAULT '[]', cursor TEXT DEFAULT '', warning TEXT DEFAULT '',
            PRIMARY KEY(rule,stream));
    """)
    if not setting(db,"pixiv_rating_fix",""):
        with db:
            candidates = db.execute("SELECT id,query FROM rules WHERE site='Pixiv' AND kind='标签组合'").fetchall()
            for rule in candidates:
                if required_rating(rule["query"]) is not None:
                    db.execute("DELETE FROM scans WHERE rule=?", (rule["id"],))
                    db.execute("UPDATE rules SET ready=0,last_ok=0,due=0,failures=0,status='等待验证作品分级' WHERE id=?", (rule["id"],))
            db.execute("INSERT INTO settings VALUES('pixiv_rating_fix','1')")
    return db


def scan_streams(rule, app_api=False):
    if app_api and rule["kind"]=="作者":
        return ("artworks","manga","novels")
    if rule["site"]=="Pixiv" and rule["kind"]=="标签组合":
        return ("artworks","novels")
    return ("main",)


def next_scan(db, rule, app_api=False, stream=None):
    with db:
        for name in scan_streams(rule,app_api):
            db.execute("INSERT OR IGNORE INTO scans(rule,stream) VALUES(?,?)",(rule["id"],name))
    if stream:
        return db.execute("SELECT * FROM scans WHERE rule=? AND stream=?",(rule["id"],stream)).fetchone()
    return db.execute("SELECT * FROM scans WHERE rule=? ORDER BY due,stream LIMIT 1",(rule["id"],)).fetchone()


def accept(db, rule, scan, page, now, interval):
    items = page.items
    keys = [item[0] for item in items]
    anchor = json.loads(scan["anchor"]) if scan["anchor"] is not None else None
    legacy = anchor is None and rule["ready"] and scan["stream"] != "novels"
    if legacy:
        anchor = [r[0] for r in db.execute("SELECT work FROM seen WHERE rule=?",(rule["id"],))]
    overlap = set(anchor or ()).intersection(keys)
    more = bool(anchor is not None and not overlap and page.cursor)
    if more and scan["cursor"] == page.cursor:
        raise ValueError("站点返回重复翻页位置")
    head = scan["head"] if scan["cursor"] else json.dumps(keys)
    warning = "达到站点翻页上限，部分更新可能缺失" if anchor is not None and not overlap and page.limited else ""
    boundary = max((i for i,k in enumerate(keys) if k in overlap), default=len(items))
    count = 0
    with db:
        for index,(work, title, url) in enumerate(items):
            inserted = db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)", (rule["id"],work)).rowcount
            announce = anchor is not None and (index <= boundary or rule["kind"]=="作者" and rule["site"]=="Pixiv")
            if legacy and work.startswith("n:"):
                announce = False
            if inserted and announce:
                if rule["site"] in ("E-Hentai","ExHentai") and db.execute(
                    "SELECT 1 FROM history WHERE site IN ('E-Hentai','ExHentai') AND work=?", (work,)
                ).fetchone():
                    continue
                count += db.execute("INSERT OR IGNORE INTO history(site,work,title,url,found) VALUES(?,?,?,?,?)",
                                    (rule["site"],work,title,url,now)).rowcount
        due = now if more else now + interval
        db.execute("""UPDATE scans SET anchor=?,head=?,cursor=?,due=?,warning=? WHERE rule=? AND stream=?""",
                   (json.dumps(anchor) if more else head,head,page.cursor if more else "",due,warning,rule["id"],scan["stream"]))
        earliest,ready = db.execute("SELECT MIN(due),MIN(anchor IS NOT NULL) FROM scans WHERE rule=?",(rule["id"],)).fetchone()
        label = {"novels":"小说", "artworks":"插画漫画"}.get(scan["stream"],"作品")
        if anchor is None:
            status = f"{label}首次检查 · 已记住 {len(items)} 件"
        else:
            status = "正在补查后续页面" if more else f"{label}本页新增 {count} 件 · 读到 {len(items)} 件"
        alerts = db.execute("SELECT warning FROM scans WHERE rule=? AND warning<>'' LIMIT 1",(rule["id"],)).fetchone()
        db.execute("UPDATE rules SET ready=?,last_ok=?,due=?,status=?,failures=0 WHERE id=?",
                   (ready,now if not more else rule["last_ok"],earliest,alerts[0] if alerts else status,rule["id"]))
    return count


def setting(db, key, default):
    result = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return result[0] if result else default

