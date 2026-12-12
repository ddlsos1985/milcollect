"""Truth Social 采集器。

Truth Social 是 Mastodon 分支，公开端点免鉴权：
  /api/v1/accounts/lookup?acct=...
  /api/v1/accounts/{id}/statuses?limit=40
本机不可达，需在境外采集节点运行。
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import (
    download_media,
    http_get,
    now_iso,
    parse_iso,
    sha256_text,
    strip_html,
)

API = "https://truthsocial.com/api/v1"


def _json(url: str):
    return json.loads(http_get(url, timeout=35).decode("utf-8", "replace"))


def collect(limit: int = 20, download: bool = True, media_dir: Path | None = None) -> dict:
    cfg = sources()["truth"]
    accounts: list[dict] = []
    posts: list[dict] = []

    for entry in cfg.get("handles", []):
        acct = entry["acct"]
        account = {
            "platform": "truth",
            "platform_uid": acct,
            "handle": acct,
            "display_name": acct,
            "account_class": entry.get("account_class", "official_leader"),
            "verification": "platform_badge",
            "org": entry.get("org"),
            "raw": {},
        }
        try:
            profile = _json(f"{API}/accounts/lookup?acct={acct}")
            account["display_name"] = profile.get("display_name") or acct
            account["bio"] = strip_html(profile.get("note"))
            account["raw"] = {"id": profile.get("id"), "followers": profile.get("followers_count")}
            statuses = _json(f"{API}/accounts/{profile['id']}/statuses?limit={limit}&exclude_replies=false")
        except Exception as exc:
            print(f"[truth] 跳过 @{acct}：{exc}")
            continue

        accounts.append(account)
        for st in statuses:
            text = strip_html(st.get("content"))
            tags = taxonomy.detect_tags(text, defaults=["高层表态"])
            services = taxonomy.detect_services(text)
            ptype = "repost" if st.get("reblog") else ("quote" if st.get("quote") else "original")

            media = []
            if download and media_dir:
                for i, att in enumerate(st.get("media_attachments", [])[:3], start=1):
                    if att.get("type") not in ("image", "video", "gifv"):
                        continue
                    url = att.get("url") or att.get("preview_url")
                    if not url:
                        continue
                    got = download_media(url, media_dir)
                    if got:
                        media.append({
                            "ordinal": i,
                            "media_type": got["media_type"],
                            "role": "primary" if i == 1 else "gallery",
                            "remote_url": url,
                            "local_file": got["local_file"],
                            "sha256": got["sha256"],
                            "filesize": got["filesize"],
                            "alt_text": att.get("description") or "",
                        })

            posts.append({
                "platform": "truth",
                "account_uid": acct,
                "native_id": str(st.get("id")),
                "url": st.get("url") or st.get("uri"),
                "canonical_url": st.get("uri"),
                "post_type": ptype,
                "parent_native_id": str(st["in_reply_to_id"]) if st.get("in_reply_to_id") else None,
                "thread_root_native_id": None,
                "quoted_native_id": str(st["quote"]["id"]) if st.get("quote") else None,
                "title": None,
                "published_at": parse_iso(st.get("created_at")),
                "collected_at": now_iso(),
                "lang": st.get("language"),
                "text_raw": text,
                "text_html": st.get("content"),
                "content_hash": sha256_text(text),
                "metrics": {
                    "replies": st.get("replies_count"),
                    "reblogs": st.get("reblogs_count"),
                    "favourites": st.get("favourites_count"),
                },
                "card": st.get("card") or {},
                "poll": st.get("poll") or {},
                "raw": {"id": st.get("id"), "account": acct, "visibility": st.get("visibility")},
                "source_channel": f"truth:{acct}",
                "author_name": account["display_name"],
                "service_hint": ",".join(services),
                "tags": tags,
                "media": media,
            })
        print(f"[truth] @{acct} 采集 {len(statuses)} 条")

    return {"accounts": accounts, "posts": posts}
