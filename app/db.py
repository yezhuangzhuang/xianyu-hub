"""SQLite 数据层：账号 / 会话 / 消息 / 设置。"""
import sqlite3
import threading
import time
from datetime import datetime

from .config import DB_PATH, MAX_ACCOUNTS, DEFAULT_POLL_INTERVAL

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def _now() -> int:
    return int(time.time())


def get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
    return _conn


def init_db():
    with _lock:
        c = get_conn()
        c.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            remark        TEXT DEFAULT '',
            enabled       INTEGER DEFAULT 1,
            status        TEXT DEFAULT 'new',      -- new / logging_in / online / offline / error
            last_login_at INTEGER,
            last_sync_at  INTEGER,
            last_error    TEXT DEFAULT '',
            created_at    INTEGER
        );
        CREATE TABLE IF NOT EXISTS conversations (
            account_id   INTEGER NOT NULL,
            conv_id      TEXT NOT NULL,
            peer_name    TEXT DEFAULT '',
            peer_avatar  TEXT DEFAULT '',
            item_title   TEXT DEFAULT '',
            last_preview TEXT DEFAULT '',
            last_time    TEXT DEFAULT '',
            last_ts      INTEGER,
            unread       INTEGER DEFAULT 0,
            updated_at   INTEGER,
            PRIMARY KEY (account_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            conv_id    TEXT NOT NULL,
            msg_key    TEXT NOT NULL,
            direction  TEXT DEFAULT 'peer',        -- me / peer / system
            sender     TEXT DEFAULT '',
            content    TEXT DEFAULT '',
            ts         INTEGER,
            created_at INTEGER,
            UNIQUE (account_id, msg_key)
        );
        CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(account_id, conv_id, ts);
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
        """)
        # 轻量迁移：v2 协议版新增字段
        cols = {r["name"] for r in c.execute("PRAGMA table_info(accounts)").fetchall()}
        for name, decl in (("cookie", "TEXT DEFAULT ''"), ("device_id", "TEXT DEFAULT ''"),
                           ("nick", "TEXT DEFAULT ''"), ("unb", "TEXT DEFAULT ''")):
            if name not in cols:
                c.execute(f"ALTER TABLE accounts ADD COLUMN {name} {decl}")
        c.commit()


# ─── 设置 ───

def get_setting(key: str, default=None):
    row = get_conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value):
    with _lock:
        get_conn().execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        get_conn().commit()


def get_poll_interval() -> int:
    try:
        return max(10, int(get_setting("poll_interval", DEFAULT_POLL_INTERVAL)))
    except (TypeError, ValueError):
        return DEFAULT_POLL_INTERVAL


# ─── 账号 ───

def count_accounts() -> int:
    return get_conn().execute("SELECT COUNT(*) n FROM accounts").fetchone()["n"]


def create_account(name: str) -> int | None:
    """返回新账号 id；已达上限返回 None。"""
    with _lock:
        if count_accounts() >= MAX_ACCOUNTS:
            return None
        c = get_conn()
        cur = c.execute("INSERT INTO accounts(name, created_at) VALUES(?, ?)", (name.strip(), _now()))
        c.commit()
        return cur.lastrowid


def list_accounts() -> list[dict]:
    """列表接口用：不返回 cookie 明文，只给 has_cookie 标记。"""
    rows = get_conn().execute("""
        SELECT a.id, a.name, a.remark, a.enabled, a.status, a.last_login_at, a.last_sync_at,
               a.last_error, a.created_at, a.nick, a.unb,
               CASE WHEN COALESCE(a.cookie,'')<>'' THEN 1 ELSE 0 END AS has_cookie,
          (SELECT COALESCE(SUM(unread),0) FROM conversations c WHERE c.account_id=a.id) AS unread_total,
          (SELECT COUNT(*) FROM conversations c WHERE c.account_id=a.id) AS conv_total
        FROM accounts a ORDER BY a.id
    """).fetchall()
    return [dict(r) for r in rows]


def get_account(aid: int) -> dict | None:
    r = get_conn().execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    return dict(r) if r else None


def update_account(aid: int, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock:
        get_conn().execute(f"UPDATE accounts SET {cols} WHERE id=?", (*fields.values(), aid))
        get_conn().commit()


def delete_account(aid: int):
    with _lock:
        c = get_conn()
        c.execute("DELETE FROM messages WHERE account_id=?", (aid,))
        c.execute("DELETE FROM conversations WHERE account_id=?", (aid,))
        c.execute("DELETE FROM accounts WHERE id=?", (aid,))
        c.commit()


# ─── 会话 ───

def upsert_conversation(aid: int, conv: dict):
    with _lock:
        get_conn().execute("""
        INSERT INTO conversations(account_id, conv_id, peer_name, peer_avatar, item_title,
                                  last_preview, last_time, last_ts, unread, updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(account_id, conv_id) DO UPDATE SET
            peer_name=COALESCE(NULLIF(excluded.peer_name,''), conversations.peer_name),
            peer_avatar=COALESCE(NULLIF(excluded.peer_avatar,''), conversations.peer_avatar),
            item_title=COALESCE(NULLIF(excluded.item_title,''), conversations.item_title),
            last_preview=COALESCE(NULLIF(excluded.last_preview,''), conversations.last_preview),
            last_time=COALESCE(NULLIF(excluded.last_time,''), conversations.last_time),
            last_ts=COALESCE(excluded.last_ts, conversations.last_ts),
            unread=excluded.unread,
            updated_at=excluded.updated_at
        """, (
            aid, conv["conv_id"], conv.get("peer_name", ""), conv.get("peer_avatar", ""),
            conv.get("item_title", ""), conv.get("last_preview", ""), conv.get("last_time", ""),
            conv.get("last_ts"), int(conv.get("unread") or 0), _now(),
        ))
        get_conn().commit()


def list_conversations(account_id: int | None = None, only_unread: bool = False) -> list[dict]:
    sql = """SELECT c.*, a.name AS account_name FROM conversations c
             JOIN accounts a ON a.id=c.account_id WHERE 1=1"""
    args: list = []
    if account_id:
        sql += " AND c.account_id=?"
        args.append(account_id)
    if only_unread:
        sql += " AND c.unread>0"
    sql += " ORDER BY COALESCE(c.last_ts,0) DESC, c.updated_at DESC"
    return [dict(r) for r in get_conn().execute(sql, args).fetchall()]


def get_conversation(aid: int, conv_id: str) -> dict | None:
    r = get_conn().execute(
        "SELECT * FROM conversations WHERE account_id=? AND conv_id=?", (aid, conv_id)).fetchone()
    return dict(r) if r else None


def clear_unread(aid: int, conv_id: str):
    with _lock:
        get_conn().execute(
            "UPDATE conversations SET unread=0 WHERE account_id=? AND conv_id=?", (aid, conv_id))
        get_conn().commit()


# ─── 消息 ───

def upsert_messages(aid: int, conv_id: str, msgs: list[dict]):
    """msgs: [{msg_key, direction, sender, content, ts}]"""
    if not msgs:
        return
    now = _now()
    with _lock:
        c = get_conn()
        c.executemany("""
        INSERT INTO messages(account_id, conv_id, msg_key, direction, sender, content, ts, created_at)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(account_id, msg_key) DO UPDATE SET
            content=excluded.content, ts=excluded.ts
        """, [
            (aid, conv_id, m["msg_key"], m.get("direction", "peer"), m.get("sender", ""),
             m.get("content", ""), m.get("ts"), now)
            for m in msgs if m.get("msg_key")
        ])
        c.commit()


def list_messages(aid: int, conv_id: str, limit: int = 200) -> list[dict]:
    rows = get_conn().execute("""
        SELECT * FROM (
            SELECT * FROM messages WHERE account_id=? AND conv_id=? ORDER BY COALESCE(ts,0) DESC, id DESC LIMIT ?
        ) ORDER BY COALESCE(ts,0) ASC, id ASC
    """, (aid, conv_id, limit)).fetchall()
    return [dict(r) for r in rows]


def fmt_ts(ts: int | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
