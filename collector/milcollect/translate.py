"""中英双语：调用 MyMemory 免费接口，把英文原文翻成中文并缓存进库。

策略：标题全文翻译；正文只翻前 400 字（摘要级），避免免费接口配额被长文吃光。
已翻过的记录不重复翻，按发布时间倒序补，适合每天增量跑。
"""
from __future__ import annotations

import json
import time
import urllib.parse

from .store import connect
from .utils import http_get

MAX_SRC = 450
API = "https://api.mymemory.translated.net/get?q={q}&langpair=en|zh-CN"
QUOTA = {"hit": False}


def _translate(text: str, retries: int = 2) -> str:
    src = (text or "").strip()
    if not src:
        return ""
    src = src[:MAX_SRC]
    url = API.format(q=urllib.parse.quote(src))
    for attempt in range(retries + 1):
        if QUOTA["hit"]:
            return ""
        try:
            raw = http_get(url, timeout=25, retries=0)
            data = json.loads(raw.decode("utf-8", "ignore"))
            out = ((data.get("responseData") or {}).get("translatedText") or "").strip()
            upper = out.upper()
            if "USED ALL AVAILABLE" in upper or "QUOTA" in upper:
                QUOTA["hit"] = True
                return ""
            if out and "MYMEMORY WARNING" not in upper and "QUERY LENGTH" not in upper:
                return out
        except Exception:
            pass
        time.sleep(1.5 * (attempt + 1))
    return ""


def translate_pending(limit: int = 40, refresh: bool = False, sleep: float = 0.6) -> dict:
    """补齐缺失的中文译文字段。返回统计。"""
    conn = connect()
    where = "" if refresh else "WHERE (title_zh IS NULL OR title_zh='') AND title IS NOT NULL AND title<>''"
    rows = conn.execute(
        f"SELECT id, title, text_raw FROM post {where} ORDER BY COALESCE(published_at, collected_at) DESC LIMIT ?",
        (limit,),
    ).fetchall()

    stats = {"total": len(rows), "title_ok": 0, "text_ok": 0, "failed": 0}
    for r in rows:
        if QUOTA["hit"]:
            print("[translate] 免费额度已用尽，停止本轮（额度按日重置，明天再跑即可续上）")
            break
        title_zh = _translate(r["title"])
        text_zh = _translate(r["text_raw"]) if (r["text_raw"] or "").strip() else ""
        if not title_zh and not text_zh:
            stats["failed"] += 1
            continue
        conn.execute(
            "UPDATE post SET title_zh=COALESCE(NULLIF(?, ''), title_zh), text_zh=COALESCE(NULLIF(?, ''), text_zh) WHERE id=?",
            (title_zh, text_zh, r["id"]),
        )
        conn.commit()
        if title_zh:
            stats["title_ok"] += 1
        if text_zh:
            stats["text_ok"] += 1
        time.sleep(sleep)

    conn.close()
    return stats
