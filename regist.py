import sqlite3
from datetime import datetime
import os
import json
from typing import Optional, Tuple

DB_FILE = "users.db"

ROLE_SUPER_ADMIN = "super_admin"
ROLE_MODERATOR = "moderator"
ROLE_USER = "user"

def init_db():
    """Database yaratish va migratsiya"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            tg_id INTEGER UNIQUE,
            first_name TEXT,
            username TEXT,
            phone_number TEXT,
            registered_at TIMESTAMP
        )
        """
    )
    conn.commit()

    cursor.execute("PRAGMA table_info(users)")
    cols = {row[1] for row in cursor.fetchall()}

    # Approval flow columns (backwards-compatible migration)
    if "approval_status" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN approval_status TEXT")
        cursor.execute("UPDATE users SET approval_status = 'approved' WHERE approval_status IS NULL")

    if "requested_at" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN requested_at TIMESTAMP")

    if "decided_at" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN decided_at TIMESTAMP")

    if "decided_by" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN decided_by INTEGER")

    if "last_seen" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN last_seen TIMESTAMP")

    if "is_banned" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0")

    if "ban_reason" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN ban_reason TEXT")

    if "banned_at" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN banned_at TIMESTAMP")

    if "banned_by" not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN banned_by INTEGER")

    # Admin system tables
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS roles (
            tg_id INTEGER PRIMARY KEY,
            role TEXT NOT NULL,
            granted_by INTEGER,
            granted_at TIMESTAMP
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            tg_id INTEGER PRIMARY KEY,
            is_subscribed INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMP
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_by INTEGER,
            created_at TIMESTAMP,
            run_at TIMESTAMP,
            segment TEXT,
            payload_json TEXT,
            status TEXT
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders_sent (
            match_id INTEGER,
            offset_hours INTEGER,
            sent_at TIMESTAMP,
            PRIMARY KEY (match_id, offset_hours)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS api_cache (
            key TEXT PRIMARY KEY,
            value TEXT,
            cached_at TIMESTAMP
        )
        """
    )

    # Per-user cached next match snapshot (captured when user opens dashboard)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_next_match_cache (
            tg_id INTEGER PRIMARY KEY,
            match_id INTEGER,
            start_ts TEXT,
            payload_json TEXT,
            cached_at TIMESTAMP
        )
        """
    )

    # Per-user reminders tracking to ensure each user gets each offset once
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_reminders_sent (
            tg_id INTEGER,
            match_id INTEGER,
            offset_minutes INTEGER,
            sent_at TIMESTAMP,
            PRIMARY KEY (tg_id, match_id, offset_minutes)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS broadcast_clicks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broadcast_id INTEGER,
            tg_id INTEGER,
            button_id TEXT,
            clicked_at TIMESTAMP
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS command_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER,
            kind TEXT,
            name TEXT,
            ts TIMESTAMP
        )
        """
    )

    conn.commit()
    conn.close()

def user_exists(tg_id):
    """Foydalanuvchi mavjudligini tekshirish"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM users WHERE tg_id = ?", (tg_id,))
    result = cursor.fetchone()
    conn.close()
    return result is not None

def save_user(tg_id, first_name, username, phone_number):
    """Foydalanuvchini bazaga saqlash"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
            INSERT INTO users (
                tg_id, first_name, username, phone_number, registered_at,
                approval_status, requested_at, last_seen, is_banned
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, 0)
        """, (tg_id, first_name, username, phone_number, now_str, now_str, now_str))
        conn.commit()
        conn.close()
        return True
    except sqlite3.IntegrityError:
        return False

def get_approval_status(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT approval_status FROM users WHERE tg_id = ?", (tg_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row and row[0] else None

def set_approval_status(tg_id, status, decided_by=None):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    decided_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        UPDATE users
        SET approval_status = ?, decided_at = ?, decided_by = ?
        WHERE tg_id = ?
        """,
        (status, decided_at, decided_by, tg_id),
    )
    conn.commit()
    conn.close()

def set_pending_request(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    requested_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        UPDATE users
        SET approval_status = 'pending', requested_at = ?, decided_at = NULL, decided_by = NULL
        WHERE tg_id = ?
        """,
        (requested_at, tg_id),
    )
    conn.commit()
    conn.close()


def get_requested_at(tg_id) -> Optional[datetime]:
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT requested_at FROM users WHERE tg_id = ?", (tg_id,))
    row = cursor.fetchone()
    conn.close()
    if not row or not row[0]:
        return None
    try:
        return datetime.strptime(str(row[0]), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def touch_last_seen(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("UPDATE users SET last_seen = ? WHERE tg_id = ?", (now_str, tg_id))
    conn.commit()
    conn.close()

def is_banned(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT is_banned FROM users WHERE tg_id = ?", (tg_id,))
    row = cursor.fetchone()
    conn.close()
    return bool(row and row[0])

def set_ban(tg_id, banned, reason=None, banned_by=None):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        UPDATE users
        SET is_banned = ?, ban_reason = ?, banned_at = ?, banned_by = ?
        WHERE tg_id = ?
        """,
        (1 if banned else 0, reason if banned else None, now_str if banned else None, banned_by if banned else None, tg_id),
    )
    conn.commit()
    conn.close()

def set_role(tg_id, role, granted_by=None):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT INTO roles (tg_id, role, granted_by, granted_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(tg_id) DO UPDATE SET role=excluded.role, granted_by=excluded.granted_by, granted_at=excluded.granted_at
        """,
        (tg_id, role, granted_by, now_str),
    )
    conn.commit()
    conn.close()

def get_role(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT role FROM roles WHERE tg_id = ?", (tg_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else ROLE_USER

def set_subscription(tg_id, is_subscribed):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT INTO subscriptions (tg_id, is_subscribed, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(tg_id) DO UPDATE SET is_subscribed=excluded.is_subscribed, updated_at=excluded.updated_at
        """,
        (tg_id, 1 if is_subscribed else 0, now_str),
    )
    conn.commit()
    conn.close()

def get_subscribed_ids():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT tg_id FROM subscriptions WHERE is_subscribed = 1")
    rows = cursor.fetchall()
    conn.close()
    return {r[0] for r in rows}

def delete_user(tg_id):
    tg_id = int(tg_id)
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN")
        cursor.execute("DELETE FROM subscriptions WHERE tg_id = ?", (tg_id,))
        cursor.execute("DELETE FROM roles WHERE tg_id = ?", (tg_id,))
        cursor.execute("DELETE FROM command_logs WHERE tg_id = ?", (tg_id,))
        cursor.execute("DELETE FROM broadcast_clicks WHERE tg_id = ?", (tg_id,))
        cursor.execute("DELETE FROM users WHERE tg_id = ?", (tg_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def set_setting(key, value):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """,
        (key, value),
    )
    conn.commit()
    conn.close()

def get_setting(key, default=None):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row and row[0] is not None else default

def log_event(tg_id, kind, name):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO command_logs (tg_id, kind, name, ts) VALUES (?, ?, ?, ?)",
        (tg_id, kind, name, now_str),
    )
    conn.commit()
    conn.close()

def create_broadcast(created_by, run_at, segment, payload, status="draft"):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload_json = json.dumps(payload, ensure_ascii=False)
    cursor.execute(
        """
        INSERT INTO broadcasts (created_by, created_at, run_at, segment, payload_json, status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (created_by, created_at, run_at, segment, payload_json, status),
    )
    broadcast_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return broadcast_id

def list_due_broadcasts(now_str):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id, segment, payload_json
        FROM broadcasts
        WHERE status = 'scheduled' AND run_at <= ?
        ORDER BY run_at ASC
        """,
        (now_str,),
    )
    rows = cursor.fetchall()
    conn.close()
    return rows

def mark_broadcast_done(broadcast_id, status):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("UPDATE broadcasts SET status = ? WHERE id = ?", (status, broadcast_id))
    conn.commit()
    conn.close()

def log_broadcast_click(broadcast_id, tg_id, button_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO broadcast_clicks (broadcast_id, tg_id, button_id, clicked_at) VALUES (?, ?, ?, ?)",
        (broadcast_id, tg_id, str(button_id), now_str),
    )
    conn.commit()
    conn.close()

def update_broadcast(broadcast_id, **fields):
    if not fields:
        return
    allowed = {"run_at", "segment", "payload_json", "status"}
    to_set = {k: v for k, v in fields.items() if k in allowed}
    if not to_set:
        return

    sets = ", ".join([f"{k} = ?" for k in to_set.keys()])
    values = list(to_set.values())
    values.append(broadcast_id)

    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(f"UPDATE broadcasts SET {sets} WHERE id = ?", values)
    conn.commit()
    conn.close()

def get_api_cache(key: str) -> Optional[Tuple[str, str]]:
    """Fetches a value and its timestamp from the API cache."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT value, cached_at FROM api_cache WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row if row else None

def set_api_cache(key: str, value: str):
    """Saves a value to the API cache."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT INTO api_cache (key, value, cached_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, cached_at=excluded.cached_at
        """,
        (key, value, now_str),
    )
    conn.commit()
    conn.close()


def get_broadcast(broadcast_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, run_at, segment, payload_json, status FROM broadcasts WHERE id = ?",
        (broadcast_id,),
    )
    row = cursor.fetchone()
    conn.close()
    return row

def reminder_was_sent(match_id, offset_hours):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM reminders_sent WHERE match_id = ? AND offset_hours = ?",
        (int(match_id), int(offset_hours)),
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None

def mark_reminder_sent(match_id, offset_hours):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT OR IGNORE INTO reminders_sent (match_id, offset_hours, sent_at)
        VALUES (?, ?, ?)
        """,
        (int(match_id), int(offset_hours), now_str),
    )
    conn.commit()
    conn.close()


def upsert_user_next_match_cache(tg_id, match_id, start_ts, payload_json):
    tg_id = int(tg_id)
    match_id = int(match_id) if match_id is not None else None
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT INTO user_next_match_cache (tg_id, match_id, start_ts, payload_json, cached_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(tg_id) DO UPDATE SET
            match_id=excluded.match_id,
            start_ts=excluded.start_ts,
            payload_json=excluded.payload_json,
            cached_at=excluded.cached_at
        """,
        (tg_id, match_id, str(start_ts or ""), str(payload_json or ""), now_str),
    )
    conn.commit()
    conn.close()


def get_user_next_match_cache(tg_id):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT match_id, start_ts, payload_json, cached_at FROM user_next_match_cache WHERE tg_id = ?",
        (int(tg_id),),
    )
    row = cursor.fetchone()
    conn.close()
    return row


def user_reminder_was_sent(tg_id, match_id, offset_minutes):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM user_reminders_sent WHERE tg_id = ? AND match_id = ? AND offset_minutes = ?",
        (int(tg_id), int(match_id), int(offset_minutes)),
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


def mark_user_reminder_sent(tg_id, match_id, offset_minutes):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        """
        INSERT OR IGNORE INTO user_reminders_sent (tg_id, match_id, offset_minutes, sent_at)
        VALUES (?, ?, ?, ?)
        """,
        (int(tg_id), int(match_id), int(offset_minutes), now_str),
    )
    conn.commit()
    conn.close()

def get_user(tg_id):
    """Foydalanuvchi ma'lumotlarini olish"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
    result = cursor.fetchone()
    conn.close()
    return result

def search_users(query, limit=10):
    q = (query or "").strip()
    if not q:
        return []

    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    if q.isdigit():
        cursor.execute(
            """
            SELECT tg_id, first_name, username, phone_number, registered_at, approval_status, is_banned, last_seen
            FROM users
            WHERE tg_id = ?
            LIMIT ?
            """,
            (int(q), limit),
        )
    else:
        if q.startswith("@"):
            q = q[1:]
        like = f"%{q}%"
        cursor.execute(
            """
            SELECT tg_id, first_name, username, phone_number, registered_at, approval_status, is_banned, last_seen
            FROM users
            WHERE username LIKE ? OR first_name LIKE ?
            ORDER BY registered_at DESC
            LIMIT ?
            """,
            (like, like, limit),
        )

    rows = cursor.fetchall()
    conn.close()
    return rows

def list_user_ids_by_segment(segment):
    """
    segment:
      - all
      - active
      - active_7d
      - mods
    """
    seg = (segment or "all").strip()
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    base_where = "COALESCE(approval_status, 'approved') = 'approved' AND COALESCE(is_banned, 0) = 0"

    if seg == "mods":
        cursor.execute(
            f"""
            SELECT u.tg_id
            FROM users u
            JOIN roles r ON r.tg_id = u.tg_id
            WHERE {base_where} AND r.role = ?
            """,
            (ROLE_MODERATOR,),
        )
    elif seg == "active_7d":
        cursor.execute(
            f"""
            SELECT tg_id
            FROM users
            WHERE {base_where} AND last_seen IS NOT NULL AND last_seen >= datetime('now', '-7 days')
            """,
        )
    elif seg == "active":
        cursor.execute(
            f"""
            SELECT tg_id
            FROM users
            WHERE {base_where} AND last_seen IS NOT NULL AND last_seen >= datetime('now', '-30 days')
            """,
        )
    else:
        cursor.execute(
            f"""
            SELECT tg_id
            FROM users
            WHERE {base_where}
            """,
        )

    rows = cursor.fetchall()
    conn.close()
    return [r[0] for r in rows]

def get_stats():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    total = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    approved = cursor.execute("SELECT COUNT(*) FROM users WHERE COALESCE(approval_status, 'approved') = 'approved'").fetchone()[0]
    pending = cursor.execute("SELECT COUNT(*) FROM users WHERE approval_status = 'pending'").fetchone()[0]
    rejected = cursor.execute("SELECT COUNT(*) FROM users WHERE approval_status = 'rejected'").fetchone()[0]
    banned = cursor.execute("SELECT COUNT(*) FROM users WHERE COALESCE(is_banned, 0) = 1").fetchone()[0]

    active_7d = cursor.execute(
        "SELECT COUNT(*) FROM users WHERE last_seen IS NOT NULL AND last_seen >= datetime('now', '-7 days')"
    ).fetchone()[0]

    last_24h_added = cursor.execute(
        "SELECT COUNT(*) FROM users WHERE registered_at >= datetime('now', '-1 day')"
    ).fetchone()[0]

    subscribed = cursor.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE is_subscribed = 1"
    ).fetchone()[0]

    conn.close()
    return {
        "total": total,
        "approved": approved,
        "pending": pending,
        "rejected": rejected,
        "banned": banned,
        "active_7d": active_7d,
        "last_24h_added": last_24h_added,
        "subscribed": subscribed,
    }

def list_users(page=0, per_page=4):
    page = max(int(page), 0)
    per_page = max(int(per_page), 1)
    offset = page * per_page

    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    total = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    rows = cursor.execute(
        """
        SELECT tg_id, first_name, username, approval_status, is_banned, last_seen
        FROM users
        ORDER BY registered_at DESC
        LIMIT ? OFFSET ?
        """,
        (per_page, offset),
    ).fetchall()

    conn.close()
    return total, rows

def get_analytics(limit=5):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    top_command_row = cursor.execute(
        """
        SELECT name, COUNT(*) as c
        FROM command_logs
        WHERE kind = 'command'
        GROUP BY name
        ORDER BY c DESC
        LIMIT 1
        """
    ).fetchone()

    top_buttons = cursor.execute(
        """
        SELECT name, COUNT(*) as c
        FROM command_logs
        WHERE kind = 'callback'
        GROUP BY name
        ORDER BY c DESC
        LIMIT 5
        """
    ).fetchall()

    peak_hour_row = cursor.execute(
        """
        SELECT substr(ts, 12, 2) as h, COUNT(*) as c
        FROM command_logs
        GROUP BY h
        ORDER BY c DESC
        LIMIT 1
        """
    ).fetchone()

    recent_broadcasts = cursor.execute(
        """
        SELECT id
        FROM broadcasts
        WHERE status IN ('sent','scheduled')
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    ctr = []
    for (bid,) in recent_broadcasts:
        delivered = cursor.execute(
            "SELECT COUNT(*) FROM broadcast_clicks WHERE broadcast_id = ?",
            (bid,),
        ).fetchone()[0]
        ctr.append((bid, delivered))

    conn.close()
    return {
        "top_command": top_command_row[0] if top_command_row else None,
        "peak_hour": peak_hour_row[0] if peak_hour_row else None,
        "broadcast_clicks": ctr,
        "top_buttons": top_buttons,
    }

def list_broadcasts(status="scheduled", limit=10):
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id, run_at, segment, status
        FROM broadcasts
        WHERE status = ?
        ORDER BY run_at ASC
        LIMIT ?
        """,
        (status, limit),
    )
    rows = cursor.fetchall()
    conn.close()
    return rows

# Database yaratish
init_db()
