"""DVIDS 官方影像/新闻采集器。

通路：RSS（本机实测可达，无需 API key）
媒体：DVIDS 图片 CDN 支持可预测路径
      https://d1ldvf68ux039x.cloudfront.net/thumbs/photos/{YYMM}/{asset_id}/1000w_q95.jpg
      失败时回退 250w。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import (
    download_media,
    first_img_src,
    http_get,
    parse_rfc822,
    sha256_text,
    strip_html,
    now_iso,
)

MEDIA_NS = "{http://search.yahoo.com/mrss/}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
CDN = "https://d1ldvf68ux039x.cloudfront.net/thumbs/photos/{yymm}/{aid}/{size}.jpg"


def _text(item: ET.Element, tag: str) -> str | None:
    el = item.find(tag)
    return (el.text or "").strip() if el is not None and el.text else None


def _asset(link: str) -> tuple[str, str] | tuple[None, None]:
    m = re.search(r"/(image|video|news)/(\d+)", link or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def _thumb_candidates(item: ET.Element, kind: str, asset_id: str, pub: str | None) -> list[str]:
    urls: list[str] = []
    th = item.find(MEDIA_NS + "thumbnail")
    if th is not None and th.get("url"):
        urls.append(th.get("url"))
    img = first_img_src(_text(item, "description"))
    if img:
        urls.append(img)
    if kind == "image" and pub:
        try:
            dt = datetime.strptime(pub[:10], "%Y-%m-%d")
            yymm = dt.strftime("%y%m")
            for size in ("1000w_q95", "250w_q95"):
                urls.append(CDN.format(yymm=yymm, aid=asset_id, size=size))
        except Exception:
            pass
    seen, out = set(), []
    for u in urls:
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def collect(limit: int = 30, download: bool = True, media_dir: Path | None = None) -> dict:
    cfg = sources()["dvids"]
    account = dict(cfg["account"])
    posts: list[dict] = []

    for feed in cfg["feeds"]:
        try:
            raw = http_get(feed["url"], timeout=35)
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"[dvids] 跳过 {feed['url']}：{exc}")
            continue

        items = root.findall("./channel/item")
        picked = 0
        for item in items:
            link = _text(item, "link") or ""
            kind, asset_id = _asset(link)
            if not kind:
                continue
            if feed["kind"] == "image" and kind != "image":
                continue
            if feed["kind"] == "news" and kind != "news":
                continue

            title = (_text(item, "title") or "").strip()
            desc_html = _text(item, "description") or ""
            text = strip_html(desc_html)
            pub = parse_rfc822(_text(item, "pubDate"))
            author = _text(item, "author") or _text(item, DC_NS + "creator")
            guid = _text(item, "guid") or link

            blob = f"{title}\n{text}"
            services = taxonomy.detect_services(title) or taxonomy.detect_services(blob)
            default_tag = "官方影像" if kind == "image" else ("官方通稿" if kind == "news" else "官方视频")
            tags = taxonomy.detect_tags(blob, defaults=[default_tag])

            media = []
            if download:
                for ordinal, url in enumerate(_thumb_candidates(item, kind, asset_id, pub), start=1):
                    got = download_media(url, media_dir) if media_dir else None
                    if got:
                        media.append({
                            "ordinal": ordinal,
                            "media_type": got["media_type"],
                            "role": "primary" if ordinal == 1 else "gallery",
                            "remote_url": url,
                            "local_file": got["local_file"],
                            "sha256": got["sha256"],
                            "filesize": got["filesize"],
                            "alt_text": title,
                        })
                        break  # 一帖一张主图即可，避免重复下载
            posts.append({
                "platform": "dvids",
                "account_uid": account["platform_uid"],
                "native_id": guid,
                "url": link,
                "canonical_url": link,
                "post_type": "image" if kind == "image" else ("news" if kind == "news" else "video"),
                "title": title,
                "published_at": pub,
                "collected_at": now_iso(),
                "lang": "en",
                "text_raw": text,
                "text_html": desc_html,
                "content_hash": sha256_text(blob),
                "metrics": {},
                "card": {},
                "poll": {},
                "raw": {
                    "feed": feed["channel"],
                    "kind": kind,
                    "asset_id": asset_id,
                    "guid": guid,
                    "author": author,
                },
                "source_channel": feed["channel"],
                "author_name": author,
                "service_hint": ",".join(services),
                "tags": tags,
                "media": media,
            })
            picked += 1
            if picked >= limit:
                break
        print(f"[dvids] {feed['channel']} 采集 {picked} 条")

    return {"account": account, "posts": posts}
