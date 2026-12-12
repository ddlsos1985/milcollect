"""国防媒体 RSS 采集器（Task & Purpose / Defense One / Air & Space Forces）。

定位：L8 国防媒体。本机实测三个源均可直接访问，是闭环阶段最稳定的多账号来源。
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import (
    download_media,
    first_img_src,
    http_get,
    now_iso,
    parse_rfc822,
    sha256_text,
    strip_html,
)

MEDIA_NS = "{http://search.yahoo.com/mrss/}"
CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"


def _text(item: ET.Element, tag: str) -> str | None:
    el = item.find(tag)
    return (el.text or "").strip() if el is not None and el.text else None


def _image_url(item: ET.Element) -> str | None:
    for tag in (MEDIA_NS + "content", MEDIA_NS + "thumbnail"):
        el = item.find(tag)
        if el is not None and el.get("url"):
            return el.get("url")
    enc = item.find("enclosure")
    if enc is not None and enc.get("url"):
        return enc.get("url")
    return first_img_src(_text(item, CONTENT_NS + "encoded"))


def _collect_feeds(section: str, default_tag: str, limit: int, download: bool, media_dir: Path) -> dict:
    cfg = sources()[section]
    accounts: list[dict] = []
    posts: list[dict] = []

    for feed in cfg["feeds"]:
        account = {
            "platform": "rss",
            "platform_uid": feed["platform_uid"],
            "handle": feed["handle"],
            "display_name": feed["display_name"],
            "account_class": feed["account_class"],
            "verification": feed["verification"],
            "org": feed.get("org"),
            "raw": {"feed_url": feed["url"]},
        }
        accounts.append(account)

        try:
            root = ET.fromstring(http_get(feed["url"], timeout=35))
        except Exception as exc:
            print(f"[rss] 跳过 {feed['url']}：{exc}")
            continue

        picked = 0
        for item in root.findall("./channel/item"):
            title = (_text(item, "title") or "").strip()
            link = _text(item, "link") or ""
            guid = _text(item, "guid") or link
            pub = parse_rfc822(_text(item, "pubDate"))
            html_body = _text(item, CONTENT_NS + "encoded") or _text(item, "description") or ""
            text = strip_html(html_body)
            author = _text(item, DC_NS + "creator") or _text(item, "creator")
            categories = [c.text.strip() for c in item.findall("category") if c.text]

            blob = f"{title}\n{text}"
            services = taxonomy.detect_services(title) or taxonomy.detect_services(blob)
            tags = taxonomy.detect_tags(blob, defaults=[default_tag])

            media = []
            img = _image_url(item)
            if download and img:
                got = download_media(img, media_dir) if media_dir else None
                if got:
                    media.append({
                        "ordinal": 1,
                        "media_type": got["media_type"],
                        "role": "primary",
                        "remote_url": img,
                        "local_file": got["local_file"],
                        "sha256": got["sha256"],
                        "filesize": got["filesize"],
                        "alt_text": title,
                    })

            posts.append({
                "platform": "rss",
                "account_uid": account["platform_uid"],
                "native_id": guid,
                "url": link,
                "canonical_url": link,
                "post_type": "article",
                "title": title,
                "published_at": pub,
                "collected_at": now_iso(),
                "lang": feed.get("lang", "en"),
                "text_raw": text,
                "text_html": html_body,
                "content_hash": sha256_text(blob),
                "metrics": {},
                "card": {},
                "poll": {},
                "raw": {
                    "feed_url": feed["url"],
                    "categories": categories,
                    "guid": guid,
                    "author": author,
                },
                "source_channel": f"rss:{feed['platform_uid']}",
                "author_name": author,
                "service_hint": ",".join(services),
                "tags": tags,
                "media": media,
            })
            picked += 1
            if picked >= limit:
                break
        print(f"[{section}] {feed['handle']} 采集 {picked} 条")

    return {"accounts": accounts, "posts": posts}


def collect(limit: int = 10, download: bool = True, media_dir: Path | None = None) -> dict:
    """L8 国防媒体：本机可直连，作为闭环基线。"""
    return _collect_feeds("rss", "国防媒体", limit, download, media_dir)


def collect_gov(limit: int = 10, download: bool = True, media_dir: Path | None = None) -> dict:
    """L2 军种/国防部官方站点：本机不可达，只在云端节点执行。"""
    return _collect_feeds("gov_rss", "官方通稿", limit, download, media_dir)
