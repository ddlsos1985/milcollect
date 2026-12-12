"""SQLite 存取层。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .config import DB_PATH, SCHEMA_PATH, org_units
from .utils import now_iso


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn = connect()
    conn.executescript(sql)
    # 轻量迁移：老库补列，保证增量升级不需要重建
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(post)")}
    for col in ("title_zh", "text_zh"):
        if col not in cols:
            conn.execute(f"ALTER TABLE post ADD COLUMN {col} TEXT")
    conn.commit()
    conn.close()
    seed_orgs()


def seed_orgs() -> None:
    units = org_units()
    conn = connect()
    by_code: dict[str, int] = {}
    # 先按层级排序，保证父节点先插入
    for u in sorted(units, key=lambda x: x["level"]):
        parent_id = by_code.get(u["parent"]) if u.get("parent") else None
        cur = conn.execute("SELECT id FROM org_unit WHERE code = ?", (u["code"],))
        row = cur.fetchone()
        if row:
            org_id = row["id"]
            conn.execute(
                "UPDATE org_unit SET parent_id=?, name_en=?, name_zh=?, level=?, category=?, service=? WHERE id=?",
                (parent_id, u["name_en"], u.get("name_zh"), u["level"], u["category"], u.get("service"), org_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO org_unit(parent_id, code, name_en, name_zh, level, category, service) VALUES (?,?,?,?,?,?,?)",
                (parent_id, u["code"], u["name_en"], u.get("name_zh"), u["level"], u["category"], u.get("service")),
            )
            org_id = cur.lastrowid
        by_code[u["code"]] = org_id
    conn.commit()
    conn.close()


def org_id_by_code(code: str | None) -> int | None:
    if not code:
        return None
    conn = connect()
    row = conn.execute("SELECT id FROM org_unit WHERE code = ?", (code,)).fetchone()
    conn.close()
    return row["id"] if row else None


def upsert_account(conn: sqlite3.Connection, acc: dict) -> int:
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO account(platform, platform_uid, handle, display_name, bio, account_class,
                            verification, first_seen, last_seen, status, raw_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(platform, platform_uid) DO UPDATE SET
            handle = excluded.handle,
            display_name = excluded.display_name,
            bio = COALESCE(excluded.bio, account.bio),
            account_class = excluded.account_class,
            verification = excluded.verification,
            last_seen = excluded.last_seen
        """,
        (
            acc["platform"], acc["platform_uid"], acc.get("handle"), acc.get("display_name"),
            acc.get("bio"), acc.get("account_class", "unknown"), acc.get("verification"),
            ts, ts, "active", json.dumps(acc.get("raw", {}), ensure_ascii=False),
        ),
    )
    row = conn.execute(
        "SELECT id FROM account WHERE platform = ? AND platform_uid = ?",
        (acc["platform"], acc["platform_uid"]),
    ).fetchone()
    account_id = row["id"]
    if acc.get("org"):
        org_id = org_id_by_code(acc["org"])
        if org_id:
            conn.execute(
                "INSERT OR IGNORE INTO account_org(account_id, org_id, role, valid_from) VALUES (?,?,?,?)",
                (account_id, org_id, "owner", ts),
            )
    return account_id


def upsert_media(conn: sqlite3.Connection, post_id: int, m: dict, local_path: str) -> None:
    conn.execute(
        """
        INSERT INTO media(post_id, ordinal, media_type, role, remote_url, local_path, sha256,
                          filesize, alt_text, download_status, first_seen)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(post_id, ordinal) DO UPDATE SET
            media_type = excluded.media_type,
            role = excluded.role,
            remote_url = excluded.remote_url,
            local_path = excluded.local_path,
            sha256 = excluded.sha256,
            filesize = excluded.filesize,
            alt_text = excluded.alt_text,
            download_status = excluded.download_status
        """,
        (
            post_id, m.get("ordinal", 1), m.get("media_type"), m.get("role", "primary"),
            m.get("remote_url"), local_path, m.get("sha256"), m.get("filesize"),
            m.get("alt_text"), m.get("download_status", "ok"), now_iso(),
        ),
    )


def get_account_id(conn: sqlite3.Connection, platform: str, uid: str) -> int:
    row = conn.execute(
        "SELECT id FROM account WHERE platform = ? AND platform_uid = ?", (platform, uid)
    ).fetchone()
    if not row:
        raise RuntimeError(f"账号不存在: {platform}/{uid}")
    return row["id"]
