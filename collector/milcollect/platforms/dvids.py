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
    download_file,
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


MP4_RE = re.compile(r"https?://[^\"'\s>]+\.mp4[^\"'\s>]*")


def _find_mp4(page_url: str) -> str | None:
    """从 DVIDS 详情页取 CloudFront 上的 mp4 直链（无需鉴权）。"""
    try:
        page = http_get(page_url, timeout=45).decode("utf-8", "ignore")
    except Exception:
        return None
    m = MP4_RE.search(page)
    return m.group(0) if m else None


def collect_units(
    limit: int = 10,
    download: bool = True,
    media_dir: Path | None = None,
    video_budget: int = 0,
    max_video_mb: int = 120,
) -> dict:
    """按部队采集 DVIDS 内容：/rss/unit/{数字ID} 是真正按部队过滤的feed。

    重点单位在 config/sources.json 的 dvids_units 里配置（空军 + 陆军防空炮兵）。
    """
    cfg = sources().get("dvids_units") or {}
    accounts: list[dict] = []
    posts: list[dict] = []
    budget = video_budget

    for unit in cfg.get("units", []):
        uid = unit["id"]
        handle = unit["handle"]
        account = {
            "platform": "dvids",
            "platform_uid": f"dvids:{handle}",
            "handle": handle,
            "display_name": unit.get("display_name", handle),
            "account_class": "official_unit",
            "verification": "unit_page_confirmed",
            "org": unit.get("org"),
            "raw": {
                "dvids_unit_id": uid,
                "unit_url": f"https://www.dvidshub.net/unit/{uid}",
            },
        }
        try:
            root = ET.fromstring(http_get(f"https://www.dvidshub.net/rss/unit/{uid}", timeout=35))
        except Exception as exc:
            print(f"[dvids-unit] 跳过 {handle}：{exc}")
            continue

        accounts.append(account)
        picked = 0
        for item in root.findall("./channel/item"):
            link = _text(item, "link") or ""
            kind, asset_id = _asset(link)
            if not kind:
                continue

            title = (_text(item, "title") or "").strip()
            desc_html = _text(item, "description") or ""
            text = strip_html(desc_html)
            pub = parse_rfc822(_text(item, "pubDate"))
            author = _text(item, "author") or _text(item, DC_NS + "creator")
            guid = _text(item, "guid") or link

            blob = f"{title}\n{text}"
            services = taxonomy.detect_services(title) or taxonomy.detect_services(blob)
            default_tag = {"image": "官方影像", "news": "官方通稿", "video": "官方视频"}.get(kind, "官方发布")
            tags = taxonomy.detect_tags(blob, defaults=[default_tag])

            media: list[dict] = []
            if download and media_dir:
                thumbs = _thumb_candidates(item, kind, asset_id, pub)
                if thumbs:
                    got = download_media(thumbs[0], media_dir)
                    if got:
                        media.append({
                            "ordinal": 1,
                            "media_type": got["media_type"],
                            "role": "thumbnail" if kind == "video" else "primary",
                            "remote_url": thumbs[0],
                            "local_file": got["local_file"],
                            "sha256": got["sha256"],
                            "filesize": got["filesize"],
                            "alt_text": title,
                        })

                if kind == "video" and budget > 0:
                    mp4 = _find_mp4(link)
                    if mp4:
                        gotv = download_file(mp4, media_dir, max_bytes=max_video_mb * 1024 * 1024)
                        if gotv:
                            media.append({
                                "ordinal": len(media) + 1,
                                "media_type": "video",
                                "role": "video",
                                "remote_url": mp4,
                                "local_file": gotv["local_file"],
                                "sha256": gotv["sha256"],
                                "filesize": gotv["filesize"],
                                "alt_text": title,
                            })
                            budget -= 1
                            print(f"[dvids-unit] 视频落盘 {asset_id} "
                                  f"{gotv['filesize'] / 1048576:.0f}MB 剩余配额 {budget}")

            posts.append({
                "platform": "dvids",
                "account_uid": account["platform_uid"],
                "native_id": guid,
                "url": link,
                "canonical_url": link,
                "post_type": kind,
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
                    "dvids_unit_id": uid,
                    "kind": kind,
                    "asset_id": asset_id,
                    "guid": guid,
                    "author": author,
                },
                "source_channel": f"dvids:unit:{uid}",
                "author_name": author,
                "service_hint": ",".join(services),
                "tags": tags,
                "media": media,
            })
            picked += 1
            if picked >= limit:
                break
        print(f"[dvids-unit] {handle} 采集 {picked} 条")

    return {"accounts": accounts, "posts": posts}
