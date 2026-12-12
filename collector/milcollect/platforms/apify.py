"""Apify 通道：用境外托管 actor 打通 Facebook / X。

为什么这么干：本机和 GitHub 机房都没有登录态，直连 FB/X 必定被登录墙拦住；
Apify 的 actor 在境外用住宅代理和自己的会话执行，我们只调 API 拿结构化结果。
不需要用户交出 cookie，账号风险留在平台侧。

token 读取顺序：环境变量 APIFY_TOKEN → .local/apify_token.txt → config/sources.json 的 apify.token
"""
from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

from .. import taxonomy
from ..config import ROOT, sources
from ..utils import download_media, http_get, now_iso, sha256_text

API = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
PROXY_X = "https://i0.wp.com/{path}"


def _token() -> str | None:
    env = os.environ.get("APIFY_TOKEN")
    if env and env.strip():
        return env.strip()
    f = ROOT / ".local" / "apify_token.txt"
    if f.exists():
        t = f.read_text(encoding="utf-8").strip()
        if t:
            return t
    cfg_t = ((sources().get("apify") or {}).get("token") or "").strip()
    return cfg_t or None


def _run_actor(actor: str, payload: dict, token: str, timeout: int = 240) -> list[dict]:
    url = f"{API.format(actor=actor)}?token={token}&timeout={timeout}"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout + 30) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    return data if isinstance(data, list) else (data.get("items") or [])


def _img_urls(item: dict) -> list[str]:
    urls: list[str] = []
    for key in ("image", "imageUrl", "displayUrl", "thumbnailUrl", "fullImage"):
        v = item.get(key)
        if isinstance(v, str) and v.startswith("http"):
            urls.append(v)
    for key in ("images", "photos", "media", "attachments"):
        v = item.get(key)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, str) and x.startswith("http"):
                    urls.append(x)
                elif isinstance(x, dict):
                    for kk in ("url", "image", "src", "thumbnail"):
                        s = x.get(kk)
                        if isinstance(s, str) and s.startswith("http"):
                            urls.append(s)
    return urls


def _grab_image(url: str, media_dir: Path | None, platform: str) -> dict | None:
    if not media_dir:
        return None
    got = None
    try:
        got = download_media(url, media_dir)
    except Exception:
        got = None
    if not got and platform == "x" and "pbs.twimg.com" in url:
        try:
            got = download_media(PROXY_X.format(path=url.split("://", 1)[1]), media_dir)
        except Exception:
            got = None
    return got


def collect(limit: int = 40, download: bool = True, media_dir: Path | None = None) -> dict:
    token = _token()
    if not token:
        raise RuntimeError(
            "缺少 Apify token。请注册 https://console.apify.com/sign-up ，"
            "在 Settings → Integrations 复制 token，存到 .local/apify_token.txt"
        )

    cfg = sources().get("apify") or {}
    actors = cfg.get("actors") or {}
    per = int(cfg.get("max_items_per_target", 25))
    accounts: dict[str, dict] = {}
    posts: list[dict] = []

    def add_media(title: str, urls: list[str], platform: str) -> list[dict]:
        media: list[dict] = []
        for i, u in enumerate(urls[:2], start=1):
            if not download:
                break
            got = _grab_image(u, media_dir, platform)
            if not got:
                continue
            media.append({
                "ordinal": len(media) + 1,
                "media_type": got["media_type"],
                "role": "primary",
                "remote_url": u,
                "local_file": got["local_file"],
                "sha256": got["sha256"],
                "filesize": got["filesize"],
                "alt_text": title,
            })
        return media

    # ---------- Facebook ----------
    fb_pages = cfg.get("facebook_pages") or []
    if fb_pages and actors.get("facebook"):
        print(f"[apify] Facebook {len(fb_pages)} 个主页，每页最多 {per} 条")
        try:
            items = _run_actor(actors["facebook"], {
                "startUrls": [{"url": u} for u in fb_pages],
                "resultsLimit": per,
                "onlyPostsNewerThan": cfg.get("since", "2022-01-01"),
            }, token)
        except Exception as exc:
            print(f"[apify] Facebook 失败：{exc}")
            items = []
        for it in items:
            text = (it.get("text") or it.get("message") or "").strip()
            page = (it.get("pageName") or it.get("pageInfo") or "facebook").strip()
            link = it.get("url") or it.get("postUrl") or ""
            if not text and not link:
                continue
            uid = f"fb:{page}"
            accounts.setdefault(uid, {
                "platform": "facebook", "platform_uid": uid, "handle": page,
                "display_name": page, "account_class": "official_unit",
                "verification": "apify_facebook", "org": None,
                "raw": {"discovered_via": "apify"},
            })
            title = text[:80].replace("\n", " ")
            posts.append({
                "platform": "facebook", "account_uid": uid,
                "native_id": link or sha256_text(text)[:24],
                "url": link, "canonical_url": link, "post_type": "post",
                "title": title, "published_at": it.get("time") or it.get("timestamp"),
                "collected_at": now_iso(), "lang": "en",
                "text_raw": text, "text_html": text,
                "content_hash": sha256_text(text),
                "metrics": {"likes": it.get("likesCount"), "comments": it.get("commentsCount"),
                            "shares": it.get("sharesCount")},
                "card": {}, "poll": {}, "raw": it,
                "source_channel": "apify:facebook",
                "author_name": page,
                "service_hint": ",".join(taxonomy.detect_services(title + "\n" + text)),
                "tags": taxonomy.detect_tags(title + "\n" + text, defaults=["社交媒体"]),
                "media": add_media(title, _img_urls(it), "facebook"),
            })

    # ---------- X ----------
    x_handles = cfg.get("x_accounts") or []
    if x_handles and actors.get("x"):
        print(f"[apify] X {len(x_handles)} 个账号，每号最多 {per} 条")
        try:
            items = _run_actor(actors["x"], {
                "twitterHandles": x_handles,
                "maxItems": per * max(1, len(x_handles)),
                "sort": "Latest",
            }, token)
        except Exception as exc:
            print(f"[apify] X 失败：{exc}")
            items = []
        for it in items:
            text = (it.get("text") or it.get("fullText") or "").strip()
            author = (it.get("author") or {}).get("userName") or it.get("username") or ""
            link = it.get("url") or it.get("twitterUrl") or ""
            if not text:
                continue
            uid = f"x:{author}"
            accounts.setdefault(uid, {
                "platform": "x", "platform_uid": uid, "handle": author,
                "display_name": (it.get("author") or {}).get("name") or author,
                "account_class": "official_unit", "verification": "apify_x",
                "org": None, "raw": {"discovered_via": "apify"},
            })
            title = text[:80].replace("\n", " ")
            posts.append({
                "platform": "x", "account_uid": uid,
                "native_id": str(it.get("id") or link),
                "url": link, "canonical_url": link, "post_type": "post",
                "title": title, "published_at": it.get("createdAt"),
                "collected_at": now_iso(), "lang": "en",
                "text_raw": text, "text_html": text,
                "content_hash": sha256_text(text),
                "metrics": {"likes": it.get("likeCount"), "reposts": it.get("retweetCount"),
                            "replies": it.get("replyCount")},
                "card": {}, "poll": {}, "raw": it,
                "source_channel": "apify:x",
                "author_name": author,
                "service_hint": ",".join(taxonomy.detect_services(title + "\n" + text)),
                "tags": taxonomy.detect_tags(title + "\n" + text, defaults=["社交媒体"]),
                "media": add_media(title, _img_urls(it), "x"),
            })

    print(f"[apify] 合计 {len(posts)} 条 / {len(accounts)} 个账号")
    return {"accounts": list(accounts.values()), "posts": posts}
