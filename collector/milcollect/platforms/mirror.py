"""镜像采集器：不依赖境外 VPS 的通路。

已验证可用：
  YouTube  → RSSHub 实例（/youtube/user/:handle）
  X 单帖   → FxTwitter（/status/:id 或 /:screen/status/:id）
  缩略图   → images.weserv.nl（YouTube）/ i0.wp.com（X 媒体）

X 的时间线没有稳定免费镜像，因此采用"发现式采集"：
从已入库的国防媒体报道正文里提取 x.com/.../status/ID，再用 FxTwitter 取回原帖。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from .. import taxonomy
from ..config import CONFIG_DIR, load_json
from ..store import connect
from ..utils import (
    download_media,
    http_get,
    now_iso,
    parse_rfc822,
    sha256_text,
    strip_html,
)

TWEET_RE = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]+)/status/(\d+)")
VIDEO_RE = re.compile(r"(?:v=|/embed/|youtu\.be/)([A-Za-z0-9_-]{11})")


def _cfg() -> dict:
    return load_json(CONFIG_DIR / "mirrors.json")


def _rsshub(path: str, timeout: int = 25) -> tuple[str | None, str | None]:
    """依次尝试实例，返回 (xml_text, base)。"""
    for base in _cfg().get("rsshub_instances", []):
        try:
            raw = http_get(base + path, timeout=timeout, retries=0)
            text = raw.decode("utf-8", "ignore")
            if "<rss" in text[:600].lower():
                return text, base
        except Exception:
            continue
    return None, None


def _download(url: str, media_dir: Path | None, timeout: int = 45, attempts: int = 1) -> dict | None:
    if not media_dir:
        return None
    for _ in range(attempts):
        got = download_media(url, media_dir, timeout=timeout)
        if got:
            return got
        time.sleep(1.0)
    return None


def _youtube_thumb(video_id: str) -> str:
    path = f"i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return _cfg()["image_proxy"]["youtube"].format(path=path)


def _x_thumb(url: str) -> str:
    path = url.split("://", 1)[-1]
    return _cfg()["image_proxy"]["x"].format(path=path)


def collect_youtube(limit: int = 5, download: bool = True, media_dir: Path | None = None) -> dict:
    cfg = _cfg()
    limit = max(1, min(limit, 8))  # 镜像通路限速，避免一次拉太多缩略图
    accounts: list[dict] = []
    posts: list[dict] = []

    for ch in cfg.get("youtube", []):
        xml, base = _rsshub(f"/youtube/user/{ch['handle']}", timeout=30)
        if not xml:
            print(f"[mirror:youtube] {ch['handle']} 全部实例不可用，跳过")
            continue
        try:
            root = ET.fromstring(xml)
        except Exception:
            print(f"[mirror:youtube] {ch['handle']} XML 解析失败")
            continue

        channel_title = (root.findtext("./channel/title") or "").strip()
        expect = ch.get("expect", "")
        if expect and expect.lower() not in channel_title.lower():
            print(f"[mirror:youtube] {ch['handle']} 标题不匹配（{channel_title}），疑似非官方，跳过")
            continue

        account = {
            "platform": "youtube",
            "platform_uid": ch["handle"],
            "handle": ch["handle"],
            "display_name": ch.get("display_name") or channel_title.replace(" - YouTube", ""),
            "account_class": ch.get("account_class", "official_unit"),
            "verification": "mirror_rsshub",
            "org": ch.get("org"),
            "raw": {"channel_title": channel_title, "mirror": base},
        }
        accounts.append(account)

        count = 0
        for item in root.findall("./channel/item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link).strip()
            pub = parse_rfc822(item.findtext("pubDate"))
            desc_html = item.findtext("description") or ""
            m = VIDEO_RE.search(link) or VIDEO_RE.search(desc_html)
            video_id = m.group(1) if m else guid
            if not video_id:
                continue

            media = []
            if download:
                got = _download(_youtube_thumb(video_id), media_dir, timeout=30, attempts=1)
                if got:
                    media.append({
                        "ordinal": 1,
                        "media_type": "image",
                        "role": "thumbnail",
                        "remote_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                        "local_file": got["local_file"],
                        "sha256": got["sha256"],
                        "filesize": got["filesize"],
                        "alt_text": title,
                    })

            posts.append({
                "platform": "youtube",
                "account_uid": ch["handle"],
                "native_id": video_id,
                "url": link or f"https://www.youtube.com/watch?v={video_id}",
                "canonical_url": f"https://www.youtube.com/watch?v={video_id}",
                "post_type": "video",
                "title": title,
                "published_at": pub,
                "collected_at": now_iso(),
                "lang": "en",
                "text_raw": strip_html(desc_html) or title,
                "text_html": desc_html,
                "content_hash": sha256_text(f"{title}\n{video_id}"),
                "metrics": {},
                "card": {},
                "poll": {},
                "raw": {"video_id": video_id, "channel_title": channel_title, "mirror": base, "path": "rsshub"},
                "source_channel": f"mirror:rsshub:youtube:{ch['handle']}",
                "author_name": channel_title,
                "service_hint": ",".join(taxonomy.detect_services(title) or taxonomy.detect_services(desc_html)),
                "tags": taxonomy.detect_tags(f"{title}\n{strip_html(desc_html)}", defaults=["视频"]),
                "media": media,
            })
            count += 1
            if count >= limit:
                break
        print(f"[mirror:youtube] {ch['handle']} -> {count} 条（{base}）")

    return {"accounts": accounts, "posts": posts}


def discover_tweet_ids(limit: int = 30) -> list[tuple[str, str]]:
    """从已入库文章中提取推文链接，作为 X 的发现源。"""
    cfg = _cfg().get("x", {})
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    for item in cfg.get("ids", []):
        if isinstance(item, dict) and item.get("id"):
            found.append((item.get("screen", ""), str(item["id"])))
            seen.add(str(item["id"]))
        elif isinstance(item, str) and item.isdigit():
            found.append(("", item))
            seen.add(item)

    try:
        conn = connect()
        rows = conn.execute("SELECT text_html, raw_json FROM post").fetchall()
        conn.close()
        for row in rows:
            blob = f"{row['text_html'] or ''}\n{row['raw_json'] or ''}"
            for m in TWEET_RE.finditer(blob):
                screen, tid = m.group(1), m.group(2)
                if tid not in seen:
                    seen.add(tid)
                    found.append((screen, tid))
    except Exception as exc:
        print(f"[mirror:x] 读取库内推文链接失败：{exc}")

    return found[:limit]


def _fx_date(tweet: dict) -> str | None:
    ts = tweet.get("created_timestamp")
    if ts:
        try:
            return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    s = tweet.get("created_at")
    if s:
        try:
            return datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    return None


def _classify_x(screen: str) -> tuple[str, str | None]:
    up = screen.lower()
    if any(k in up for k in ("navy", "army", "airforce", "marines", "spaceforce", "coastguard", "centcom", "pacom", "socom")):
        return "official_leader", None
    if up.startswith(("sen", "rep", "gov")):
        return "official_leader", None
    return "individual", None


def collect_x(limit: int = 20, download: bool = True, media_dir: Path | None = None) -> dict:
    cfg = _cfg().get("x", {})
    if not cfg.get("enabled", True):
        return {"accounts": [], "posts": []}

    accounts: list[dict] = []
    posts: list[dict] = []
    seen_acc: set[str] = set()
    targets = discover_tweet_ids(cfg.get("max_per_run", limit) if limit <= 0 else min(limit, cfg.get("max_per_run", 20)))
    print(f"[mirror:x] 发现 {len(targets)} 条候选推文")

    for screen, tid in targets:
        paths = [f"/{screen}/status/{tid}"] if screen else [f"/status/{tid}"]
        paths.append(f"/status/{tid}")
        data = None
        for p in paths:
            try:
                raw = http_get("https://api.fxtwitter.com" + p, timeout=20, retries=1)
                payload = json.loads(raw.decode("utf-8", "replace"))
                if payload.get("code") == 200 and payload.get("tweet"):
                    data = payload["tweet"]
                    break
            except Exception:
                continue
        if not data:
            print(f"[mirror:x] {tid} 取回失败")
            continue

        author = data.get("author") or {}
        handle = author.get("screen_name") or screen
        if not handle:
            continue
        text = data.get("text") or ""
        account_class, _ = _classify_x(handle)
        services = taxonomy.detect_services(f"{handle}\n{text}") or taxonomy.detect_services(author.get("description", ""))
        org = {"navy": "NAVY", "army": "ARMY", "airforce": "USAF", "marines": "USMC",
               "spaceforce": "USSF", "coastguard": "USCG"}.get(services[0]) if services else None

        if handle not in seen_acc:
            seen_acc.add(handle)
            accounts.append({
                "platform": "x",
                "platform_uid": handle,
                "handle": handle,
                "display_name": author.get("name") or handle,
                "bio": author.get("description"),
                "account_class": account_class,
                "verification": "mirror_fxtwitter",
                "org": org,
                "raw": {"followers": author.get("followers"), "id": author.get("id"), "mirror": "fxtwitter"},
            })

        media = []
        for i, m in enumerate((data.get("media") or {}).get("all", [])[:3], start=1):
            if m.get("type") not in ("photo", "image", "video", "gif"):
                continue
            src = m.get("thumbnail_url") or m.get("url")
            if not src:
                continue
            got = _download(_x_thumb(src), media_dir, timeout=25, attempts=2) if download else None
            if got:
                media.append({
                    "ordinal": i,
                    "media_type": "image",
                    "role": "thumbnail" if m.get("type") in ("video", "gif") else "primary",
                    "remote_url": src,
                    "local_file": got["local_file"],
                    "sha256": got["sha256"],
                    "filesize": got["filesize"],
                    "alt_text": m.get("altText") or "",
                })

        quote = data.get("quote") or {}
        posts.append({
            "platform": "x",
            "account_uid": handle,
            "native_id": str(data.get("id") or tid),
            "url": data.get("url") or f"https://x.com/{handle}/status/{tid}",
            "canonical_url": data.get("url"),
            "post_type": "quote" if quote else "original",
            "parent_native_id": str(data["replying_to"]["status"]) if data.get("replying_to") else None,
            "quoted_native_id": str(quote.get("id")) if quote else None,
            "title": None,
            "published_at": _fx_date(data),
            "collected_at": now_iso(),
            "lang": data.get("lang"),
            "text_raw": text,
            "text_html": "",
            "content_hash": sha256_text(text),
            "metrics": {
                "likes": data.get("likes"),
                "replies": data.get("replies"),
                "retweets": data.get("retweets"),
                "views": data.get("views"),
            },
            "card": {},
            "poll": {},
            "raw": {"author": handle, "mirror": "fxtwitter", "media_count": len((data.get("media") or {}).get("all", []))},
            "source_channel": "mirror:fxtwitter",
            "author_name": author.get("name") or handle,
            "service_hint": ",".join(services),
            "tags": taxonomy.detect_tags(text, defaults=["高层表态"] if account_class == "official_leader" else []),
            "media": media,
        })
        print(f"[mirror:x] @{handle} {tid} -> {text[:50]}")

    return {"accounts": accounts, "posts": posts}


def collect(limit: int = 5, download: bool = True, media_dir: Path | None = None) -> dict:
    yt = collect_youtube(limit=limit, download=download, media_dir=media_dir)
    x = collect_x(limit=limit * 3, download=download, media_dir=media_dir)
    return {
        "accounts": yt["accounts"] + x["accounts"],
        "posts": yt["posts"] + x["posts"],
    }
