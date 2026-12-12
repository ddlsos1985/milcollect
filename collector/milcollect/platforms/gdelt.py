"""GDELT 历史新闻索引采集器。

为什么用它：DVIDS 的 RSS 只给最近几十条，社交平台全被挡；GDELT 的 DOC 2.0 接口
支持按时间窗全文检索，且免密钥、本机可直连，是目前唯一能覆盖「2022 年以来」的通道。

产出：标题 + 原文链接 + 发布时间 + 来源域名（不抓正文，正文由后续按可达性增量补）。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import http_get, now_iso, sha256_text

API = "https://api.gdeltproject.org/api/v2/doc/doc"

# 相关性硬过滤：标题必须命中防空反导语义，否则 GDELT 会带进大量无关新闻
RELEVANT = re.compile(
    r"(?i)(air\s+defen[cs]e|air\s+and\s+missile\s+defen[cs]e|\bADA\b|AAMDC|"
    r"Patriot|THAAD|SHORAD|M-SHORAD|\bIFPC\b|C-RAM|counter-?UAS|C-UAS|counter-?drone|"
    r"interceptor|missile\s+defen[cs]e|Iron\s+Dome|Avenger|Stinger)"
)


def _fetch(url: str, attempts: int = 2, wait: float = 5.0) -> bytes | None:
    """GDELT 对连续请求限流，遇到 429 退避重试。"""
    for i in range(attempts):
        try:
            return http_get(url, timeout=45, retries=0)
        except Exception as exc:
            msg = str(exc)
            if "429" in msg or "Too Many" in msg:
                time.sleep(wait * (i + 1))
                continue
            raise
    return None


def _clean_title(title: str) -> str:
    """GDELT 标题里标点两侧常带空格（如 "1 . 45 billion"），做一次规整。"""
    t = re.sub(r"\s+([.,;:!?])", r"\1", title or "")
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def _iso(seendate: str | None) -> str | None:
    """GDELT 的 20221129T230000Z -> 2022-11-29T23:00:00Z"""
    if not seendate or len(seendate) < 15:
        return None
    s = seendate.strip()
    try:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}T{s[9:11]}:{s[11:13]}:{s[13:15]}Z"
    except Exception:
        return None


def collect(limit: int = 150, download: bool = False, media_dir: Path | None = None) -> dict:
    cfg = sources().get("gdelt") or {}
    queries: list[str] = cfg.get("queries") or []
    years: list[int] = cfg.get("years") or [2022, 2023, 2024, 2025, 2026]
    maxrec = int(cfg.get("max_per_query", 100))

    # GDELT 对本出口限流很重，每年一次请求会被拖到几十分钟；
    # 默认改为每个查询只发一次覆盖全时段的请求（single_window）。
    if cfg.get("single_window", True):
        windows = [("20220101000000", "20261231235959")]
    else:
        windows = [(f"{y}0101000000", f"{y}1231235959") for y in years]

    accounts: dict[str, dict] = {}
    posts: list[dict] = []
    seen: set[str] = set()

    for query in queries:
        q_enc = urllib.parse.quote(query)
        for start, end in windows:
            if len(posts) >= limit:
                break
            url = (
                f"{API}?query={q_enc}&mode=artlist&maxrecords={maxrec}"
                f"&startdatetime={start}&enddatetime={end}"
                f"&format=json&sort=hybridrel"
            )
            try:
                raw = _fetch(url)
                if raw is None:
                    print(f"[gdelt] {query} / {start[:4]} 限流未恢复，跳过")
                    time.sleep(4)
                    continue
                data = json.loads(raw.decode("utf-8", "ignore"))
            except Exception as exc:
                print(f"[gdelt] {query} / {start[:4]} 失败：{exc}")
                continue
            time.sleep(6.0)

            arts = data.get("articles") or []
            got = 0
            for a in arts:
                link = (a.get("url") or "").strip()
                title = _clean_title((a.get("title") or "").strip())
                if not link or not title or link in seen:
                    continue
                if (a.get("language") or "English") != "English":
                    continue
                if not RELEVANT.search(title):
                    continue
                seen.add(link)

                domain = (a.get("domain") or "unknown").lower()
                uid = f"gdelt:{domain}"
                if uid not in accounts:
                    accounts[uid] = {
                        "platform": "news",
                        "platform_uid": uid,
                        "handle": domain,
                        "display_name": domain,
                        "account_class": "news_outlet",
                        "verification": "gdelt_index",
                        "org": None,
                        "raw": {"discovered_via": "gdelt"},
                    }

                pub = _iso(a.get("seendate"))
                services = taxonomy.detect_services(title)
                tags = taxonomy.detect_tags(title, defaults=["新闻索引"])
                posts.append({
                    "platform": "news",
                    "account_uid": uid,
                    "native_id": link,
                    "url": link,
                    "canonical_url": link,
                    "post_type": "article",
                    "title": title,
                    "published_at": pub,
                    "collected_at": now_iso(),
                    "lang": "en",
                    "text_raw": "",
                    "text_html": "",
                    "content_hash": sha256_text(title),
                    "metrics": {},
                    "card": {},
                    "poll": {},
                    "raw": {
                        "query": query,
                        "domain": domain,
                        "sourcecountry": a.get("sourcecountry"),
                        "socialimage": a.get("socialimage"),
                    },
                    "source_channel": f"gdelt:{query[:40]}",
                    "author_name": domain,
                    "service_hint": ",".join(services),
                    "tags": tags,
                    "media": [],
                })
                got += 1
                if len(posts) >= limit:
                    break
            print(f"[gdelt] {query[:32]:<34} {start[:4]}-{end[:4]} -> {got} 条")

    print(f"[gdelt] 合计 {len(posts)} 条 / {len(accounts)} 个来源域名")
    return {"accounts": list(accounts.values()), "posts": posts}
