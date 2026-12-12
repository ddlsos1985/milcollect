"""入库：校验 shard → 规范化写入 SQLite → 媒体落内容寻址存储。

幂等：同一 shard 重复入库不会产生重复帖子；内容哈希变化才记修订。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from .config import DIRS, ROOT, ensure_dirs
from .store import connect, init_db, upsert_account, upsert_media
from .utils import now_iso, read_jsonl


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _open_shard(shard: Path, workdir: Path) -> Path:
    if shard.is_dir():
        return shard
    if shard.suffix.lower() == ".zip":
        with zipfile.ZipFile(shard) as zf:
            zf.extractall(workdir)
        return workdir
    raise RuntimeError(f"不支持的 shard 类型：{shard}")


def _verify(base: Path, manifest: dict) -> tuple[int, int]:
    ok = bad = 0
    for item in manifest.get("files", []):
        path = base / item["path"]
        if not path.exists() or _sha256_file(path) != item["sha256"]:
            bad += 1
            print(f"[ingest] 校验失败：{item['path']}")
        else:
            ok += 1
    return ok, bad


def _media_dest(sha: str, ext: str) -> Path:
    return DIRS["media"] / sha[:2] / sha[2:4] / f"{sha}{ext}"


def ingest(shard: Path) -> dict:
    ensure_dirs()
    init_db()

    workdir = Path(tempfile.mkdtemp(prefix="milshard-"))
    base = _open_shard(shard, workdir)
    try:
        manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        ok, bad = _verify(base, manifest)
        if bad:
            raise RuntimeError(f"shard 校验失败：{bad} 个文件哈希不匹配")

        accounts = read_jsonl(base / "accounts.jsonl")
        posts = read_jsonl(base / "posts.jsonl")

        conn = connect()
        stats = {"fetched": len(posts), "inserted": 0, "updated": 0, "skipped": 0,
                 "media_ok": 0, "media_fail": 0, "verified": ok}

        for acc in accounts:
            upsert_account(conn, acc)

        for post in posts:
            account_id = conn.execute(
                "SELECT id FROM account WHERE platform=? AND platform_uid=?",
                (post["platform"], post["account_uid"]),
            ).fetchone()
            if not account_id:
                print(f"[ingest] 跳过未知账号：{post['platform']}/{post['account_uid']}")
                stats["skipped"] += 1
                continue
            account_id = account_id["id"]

            existing = conn.execute(
                "SELECT id, content_hash, text_raw FROM post WHERE platform=? AND native_id=?",
                (post["platform"], post["native_id"]),
            ).fetchone()

            payload = (
                post["platform"], account_id, post["native_id"], post.get("url"), post.get("canonical_url"),
                post.get("post_type", "original"), post.get("parent_native_id"), post.get("thread_root_native_id"),
                post.get("quoted_native_id"), post.get("title"), post.get("published_at"), now_iso(),
                post.get("lang"), post.get("text_raw"), post.get("text_html"), post.get("content_hash"),
                json.dumps(post.get("metrics") or {}, ensure_ascii=False),
                json.dumps(post.get("card") or {}, ensure_ascii=False),
                json.dumps(post.get("poll") or {}, ensure_ascii=False),
                json.dumps(post.get("raw") or {}, ensure_ascii=False),
                post.get("source_channel"), post.get("author_name"), post.get("service_hint"),
                json.dumps(post.get("tags") or [], ensure_ascii=False),
            )

            if not existing:
                cur = conn.execute(
                    """INSERT INTO post(platform, account_id, native_id, url, canonical_url, post_type,
                        parent_native_id, thread_root_native_id, quoted_native_id, title, published_at, collected_at,
                        lang, text_raw, text_html, content_hash, metrics_json, card_json, poll_json, raw_json,
                        source_channel, author_name, service_hint, tags_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    payload,
                )
                post_id = cur.lastrowid
                stats["inserted"] += 1
            else:
                post_id = existing["id"]
                if existing["content_hash"] != post.get("content_hash"):
                    conn.execute(
                        """INSERT INTO post_revision(post_id, captured_at, text_raw, metrics_json, diff_json, capture_source)
                           VALUES (?,?,?,?,?,?)""",
                        (post_id, now_iso(), existing["text_raw"], None,
                         json.dumps({"old": existing["content_hash"], "new": post.get("content_hash")}, ensure_ascii=False),
                         post.get("source_channel")),
                    )
                    conn.execute(
                        """UPDATE post SET url=?, canonical_url=?, post_type=?, title=?, published_at=?, lang=?,
                           text_raw=?, text_html=?, content_hash=?, metrics_json=?, card_json=?, poll_json=?,
                           raw_json=?, source_channel=?, author_name=?, service_hint=?, tags_json=?
                           WHERE id=?""",
                        (post.get("url"), post.get("canonical_url"), post.get("post_type"), post.get("title"),
                         post.get("published_at"), post.get("lang"), post.get("text_raw"), post.get("text_html"),
                         post.get("content_hash"), payload[16], payload[17], payload[18], payload[19],
                         post.get("source_channel"), post.get("author_name"), post.get("service_hint"),
                         payload[23], post_id),
                    )
                    stats["updated"] += 1
                else:
                    stats["skipped"] += 1

            for m in post.get("media", []):
                rel = m.get("local_file")
                if not rel:
                    stats["media_fail"] += 1
                    continue
                src = base / rel
                if not src.exists():
                    stats["media_fail"] += 1
                    continue
                dst = _media_dest(m["sha256"], src.suffix or ".bin")
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                rel_path = dst.relative_to(ROOT).as_posix()
                upsert_media(conn, post_id, m, rel_path)
                stats["media_ok"] += 1

        conn.execute(
            """INSERT OR REPLACE INTO collect_run(run_id, source, started_at, finished_at, status,
                fetched, inserted, updated, skipped, media_ok, media_fail, shard, note)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (manifest.get("shard_id"), "shard", manifest.get("created_at"),
             now_iso(), "ok", stats["fetched"], stats["inserted"], stats["updated"], stats["skipped"],
             stats["media_ok"], stats["media_fail"], str(shard), f"files_ok={stats['verified']}"),
        )
        conn.commit()
        conn.close()
        print(f"[ingest] 新增 {stats['inserted']} / 更新 {stats['updated']} / 跳过 {stats['skipped']} / 媒体 {stats['media_ok']}")
        return stats
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
