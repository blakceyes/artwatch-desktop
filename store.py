import sqlite3
import time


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
    """)
    return db


def accept(db, rule, items, now, interval):
    count = 0
    with db:
        for work, title, url in items:
            inserted = db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)", (rule["id"],work)).rowcount
            if inserted and rule["ready"]:
                count += db.execute("INSERT OR IGNORE INTO history(site,work,title,url,found) VALUES(?,?,?,?,?)",
                                    (rule["site"],work,title,url,now)).rowcount
        status = f"已建立基线 · {len(items)} 件" if not rule["ready"] else f"新增 {count} 件 · 本次读到 {len(items)} 件"
        db.execute("UPDATE rules SET ready=1,last_ok=?,due=?,status=?,failures=0 WHERE id=?",
                   (now,now+interval,status,rule["id"]))
    return count


def setting(db, key, default):
    result = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return result[0] if result else default

