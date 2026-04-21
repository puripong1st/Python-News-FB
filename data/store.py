"""
data/store.py — SQLite-backed storage for seen posts, stats, and logs
"""
import sqlite3
import json
import time
from pathlib import Path
from datetime import datetime
from loguru import logger

DB_PATH = Path(__file__).parent / "news.db"


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS posts (
        id          TEXT PRIMARY KEY,
        page_url    TEXT NOT NULL,
        post_url    TEXT,
        text        TEXT NOT NULL,
        matched_keywords TEXT,
        found_at    REAL,
        shared      INTEGER DEFAULT 0,
        sent        INTEGER DEFAULT 0
    );

    CREATE INDEX IF NOT EXISTS idx_post_url ON posts(post_url);
    CREATE INDEX IF NOT EXISTS idx_page_url ON posts(page_url);
    CREATE INDEX IF NOT EXISTS idx_sent ON posts(sent);

    CREATE TABLE IF NOT EXISTS stats (
        keyword     TEXT,
        count       INTEGER DEFAULT 0,
        last_seen   REAL,
        PRIMARY KEY (keyword)
    );

    CREATE TABLE IF NOT EXISTS health (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        ts          REAL,
        status      TEXT,
        message     TEXT
    );
    """)
    conn.commit()
    conn.close()
    logger.info("Database initialised at {}", DB_PATH)


def is_duplicate(post_id: str, page_url: str = None, post_url: str = None) -> bool:
    """ตรวจสอบว่าเป็นโพสต์ซ้ำหรือไม่

    Logic (backwards compatible):
    - If `post_id` exists in DB => duplicate
    - Else if `post_url` provided and matching row exists:
        - If `page_url` provided: match both `post_url` and `page_url`
        - Else: match `post_url` globally

    This keeps the original behaviour when callers only pass `post_id`.
    """
    conn = get_conn()
    try:
        if post_id:
            row = conn.execute("SELECT id FROM posts WHERE id=?", (post_id,)).fetchone()
            if row:
                return True

        if post_url:
            if page_url:
                row = conn.execute("SELECT id FROM posts WHERE post_url=? AND page_url=?", (post_url, page_url)).fetchone()
            else:
                row = conn.execute("SELECT id FROM posts WHERE post_url=?", (post_url,)).fetchone()
            return row is not None

        return False
    finally:
        conn.close()


def is_duplicate_by_url(post_url: str, page_url: str = None) -> bool:
    """ตรวจสอบซ้ำจาก post_url โดยตรง

    If `page_url` is provided, only consider it a duplicate when both
    `post_url` and `page_url` match an existing row. Otherwise check
    globally by `post_url`.
    """
    if not post_url:
        return False

    conn = get_conn()
    try:
        if page_url:
            row = conn.execute("SELECT id FROM posts WHERE post_url=? AND page_url=?", (post_url, page_url)).fetchone()
        else:
            row = conn.execute("SELECT id FROM posts WHERE post_url=?", (post_url,)).fetchone()
        return row is not None
    finally:
        conn.close()


def save_post(post_id: str, page_url: str, post_url: str, text: str, matched: list):
    conn = get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO posts (id,page_url,post_url,text,matched_keywords,found_at) VALUES (?,?,?,?,?,?)",
        (post_id, page_url, post_url, text, json.dumps(matched, ensure_ascii=False), time.time())
    )
    # Update stats per keyword
    for kw in matched:
        conn.execute("""
            INSERT INTO stats (keyword, count, last_seen) VALUES (?,1,?)
            ON CONFLICT(keyword) DO UPDATE SET count=count+1, last_seen=excluded.last_seen
        """, (kw, time.time()))
    conn.commit()
    conn.close()


def mark_sent(post_id: str):
    conn = get_conn()
    conn.execute("UPDATE posts SET sent=1 WHERE id=?", (post_id,))
    conn.commit()
    conn.close()


def get_unsent_posts() -> list:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM posts WHERE sent=0 ORDER BY found_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_recent_posts(limit=50) -> list:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM posts ORDER BY found_at DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_stats() -> dict:
    conn = get_conn()
    total = conn.execute("SELECT COUNT(*) as n FROM posts").fetchone()["n"]
    sent  = conn.execute("SELECT COUNT(*) as n FROM posts WHERE sent=1").fetchone()["n"]
    kw_rows = conn.execute("SELECT keyword, count FROM stats ORDER BY count DESC").fetchall()
    conn.close()
    return {
        "total": total,
        "sent": sent,
        "keywords": [{"keyword": r["keyword"], "count": r["count"]} for r in kw_rows]
    }


def log_health(status: str, message: str):
    conn = get_conn()
    conn.execute("INSERT INTO health (ts,status,message) VALUES (?,?,?)",
                 (time.time(), status, message))
    conn.commit()
    conn.close()


def get_last_health() -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM health ORDER BY ts DESC LIMIT 1").fetchone()
    conn.close()
    return dict(row) if row else {"status": "unknown", "message": "No data yet", "ts": 0}
