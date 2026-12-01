import sqlite3
import json
from sources import required_rating


AUTO_BATCH_LIMIT = 3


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
        CREATE TABLE IF NOT EXISTS auto_work(rule INTEGER REFERENCES rules(id) ON DELETE CASCADE,
            stream TEXT, PRIMARY KEY(rule,stream));
        CREATE TABLE IF NOT EXISTS scans(
            rule INTEGER REFERENCES rules(id) ON DELETE CASCADE, stream TEXT, due INTEGER DEFAULT 0,
            anchor TEXT, head TEXT DEFAULT '[]', cursor TEXT DEFAULT '', warning TEXT DEFAULT '',
            PRIMARY KEY(rule,stream));
    """)
    columns = {row['name'] for row in db.execute('PRAGMA table_info(scans)')}
    with db:
        if 'detail' not in {row['name'] for row in db.execute('PRAGMA table_info(history)')}:
            db.execute('ALTER TABLE history ADD COLUMN detail TEXT')
        if 'paused' not in {row['name'] for row in db.execute('PRAGMA table_info(rules)')}:
            db.execute('ALTER TABLE rules ADD COLUMN paused INTEGER NOT NULL DEFAULT 0')
        if 'batch_count' not in columns:
            db.execute('ALTER TABLE scans ADD COLUMN batch_count INTEGER NOT NULL DEFAULT 0')
        if 'anchor_time' not in columns:
            db.execute('ALTER TABLE scans ADD COLUMN anchor_time REAL')
            db.execute('ALTER TABLE scans ADD COLUMN head_time REAL')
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


def schedule_round(db, now, interval, manual, token_active):
    """Persist the round roster and one clock shared by all subscriptions."""
    deadline = int(setting(db,"auto_next","-1"))
    running = deadline == 0
    with db:
        if deadline < 0:
            last = db.execute("SELECT MAX(last_ok) FROM rules WHERE paused=0").fetchone()[0]
            deadline = last + interval if last else now
        new_round = not running and now >= deadline
        candidates = db.execute("""SELECT * FROM rules WHERE paused=0 AND
            NOT EXISTS(SELECT 1 FROM auto_work WHERE rule=rules.id) AND
            NOT EXISTS(SELECT 1 FROM sites WHERE site=rules.site AND note<>'' AND due>?) AND
            (due=0 OR (? AND (failures=0 OR due<=?))) ORDER BY id""", (now,new_round,now)).fetchall()
        for rule in candidates:
            if rule["id"] in manual:
                continue
            streams=scan_streams(rule,rule["site"]=="Pixiv" and token_active)
            db.executemany("INSERT OR IGNORE INTO auto_work VALUES(?,?)",[(rule["id"],s) for s in streams])
            db.execute("UPDATE rules SET due=? WHERE id=? AND due=0",(now,rule["id"]))
        pending=db.execute("SELECT COUNT(*) FROM auto_work").fetchone()[0]
        if pending:
            deadline=0
        elif running or new_round:
            deadline=now+interval
        if str(deadline)!=setting(db,"auto_next",""):
            db.execute("INSERT OR REPLACE INTO settings VALUES('auto_next',?)",(str(deadline),))
    return deadline,pending


def accept(db, rule, scan, page, now, interval, *, manual=False):
    items = page.items
    keys = [item[0] for item in items]
    anchor = json.loads(scan["anchor"]) if scan["anchor"] is not None else None
    legacy = anchor is None and rule["ready"] and scan["stream"] != "novels"
    if legacy:
        anchor = [r[0] for r in db.execute("SELECT work FROM seen WHERE rule=?",(rule["id"],))]
    overlap = set(anchor or ()).intersection(keys)
    dates = page.published or {}
    ordered = bool(keys) and all(k in dates for k in keys) and all(dates[a]>=dates[b] for a,b in zip(keys,keys[1:]))
    # Older than every item on the previous head: the overlap may have been removed or retagged.
    cutoff = scan["anchor_time"]
    past = ordered and cutoff is not None and dates[keys[-1]] < cutoff
    more = bool(anchor is not None and not overlap and not past and page.cursor)
    if more and scan["cursor"] == page.cursor:
        raise ValueError("站点返回重复翻页位置")
    head = scan["head"] if scan["cursor"] else json.dumps(keys)
    head_time = scan["head_time"] if scan["cursor"] else (dates[keys[-1]] if ordered else None)
    warning = "达到站点翻页上限，部分更新可能缺失" if anchor is not None and not overlap and page.limited else ""
    boundary = max((i for i,k in enumerate(keys) if k in overlap), default=len(items))
    count = 0
    with db:
        for index,(work, title, url) in enumerate(items):
            inserted = db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)", (rule["id"],work)).rowcount
            announce = anchor is not None and (index <= boundary or rule["kind"]=="作者" and rule["site"]=="Pixiv")
            if cutoff is not None and work in dates and dates[work] < cutoff:
                announce = False
            if legacy and work.startswith("n:"):
                announce = False
            if inserted and announce:
                if rule["site"] in ("E-Hentai","ExHentai") and db.execute(
                    "SELECT 1 FROM history WHERE site IN ('E-Hentai','ExHentai') AND work=?", (work,)
                ).fetchone():
                    continue
                count += db.execute("INSERT OR IGNORE INTO history(site,work,title,url,found) VALUES(?,?,?,?,?)",
                                    (rule["site"],work,title,url,now)).rowcount
            if page.details and work in page.details:
                db.execute("UPDATE history SET detail=? WHERE site=? AND work=? AND detail IS NULL",
                           (json.dumps(page.details[work],ensure_ascii=False),rule["site"],work))
        batches = scan["batch_count"] + 1
        deferred = more and not manual and batches >= AUTO_BATCH_LIMIT
        due = now if more and not deferred else now + interval
        if not manual and due>now:
            db.execute("DELETE FROM auto_work WHERE rule=? AND stream=?",(rule["id"],scan["stream"]))
        label = {"novels":"小说", "artworks":"插画漫画", "manga":"漫画"}.get(scan["stream"],"作品")
        if deferred:
            warning = f"{label}补查进度已保存 · 下轮继续"
        db.execute("""UPDATE scans SET anchor=?,head=?,cursor=?,due=?,warning=?,batch_count=?,anchor_time=?,head_time=? WHERE rule=? AND stream=?""",
                   (json.dumps(anchor) if more else head,head,page.cursor if more else "",due,warning,
                    batches if more and not deferred else 0,cutoff if more else head_time,head_time,rule["id"],scan["stream"]))
        earliest,ready = db.execute("SELECT MIN(due),MIN(anchor IS NOT NULL) FROM scans WHERE rule=?",(rule["id"],)).fetchone()
        if anchor is None:
            status = f"{label}首次检查 · 已记住 {len(items)} 件"
        else:
            status = f"{label}已查 {batches} 批 · 本批新增 {count} 件" if more else f"{label}本页新增 {count} 件 · 读到 {len(items)} 件"
        alerts = db.execute("SELECT warning FROM scans WHERE rule=? AND warning<>'' LIMIT 1",(rule["id"],)).fetchone()
        db.execute("UPDATE rules SET ready=?,last_ok=?,due=?,status=?,failures=0 WHERE id=?",
                   (ready,now if not more else rule["last_ok"],earliest,alerts[0] if alerts else status,rule["id"]))
    return count


def setting(db, key, default):
    result = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return result[0] if result else default


def connection_query(db, site):
    if site == "AO3":
        row = db.execute("SELECT query FROM rules WHERE site=? AND paused=0 ORDER BY failures DESC,id LIMIT 1", (site,)).fetchone()
        return row[0] if row else "/works"
    if site == "LOFTER":
        row = db.execute("""SELECT query FROM rules WHERE site=? AND kind='标签' AND query NOT LIKE 'https://%'
                            AND paused=0 ORDER BY failures DESC,id LIMIT 1""", (site,)).fetchone()
        return row[0] if row else "摄影"
    raise ValueError("请选择 AO3 或 LOFTER")


def resume_connection(db, site):
    with db:
        if site == "AO3":
            db.execute("DELETE FROM sites WHERE site=? AND note LIKE 'AO3 要求浏览器验证%'", (site,))
            db.execute("UPDATE rules SET due=0,failures=0,status='等待检查' WHERE site=? AND paused=0", (site,))
        elif site == "LOFTER":
            db.execute("""UPDATE rules SET due=0,failures=0,status='等待检查'
                          WHERE site=? AND kind='标签' AND query NOT LIKE 'https://%' AND paused=0""", (site,))

