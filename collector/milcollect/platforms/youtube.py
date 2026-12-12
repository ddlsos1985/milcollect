"""YouTube 采集器（依赖 yt-dlp，需在境外节点运行）。

命令：yt-dlp --flat-playlist --dump-json --playlist-end N <channel_url>
仅采集元数据与封面，视频本体按分级策略另行下载。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import download_media, now_iso, sha256_text


def _best_thumb(entry: dict) -> str | None:
    thumbs = entry.get("thumbnails") or []
    best = None
    for t in thumbs:
        if t.get("url") and (best is None or (t.get("width") or 0) > (best.get("width") or 0)):
            best = t
    return (best or {}).get("url") or entry.get("thumbnail")


def _upload_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.strptime(value, "%Y%m%d").replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def collect(limit: int = 15, download: bool = True, media_dir: Path | None = None) -> dict:
    if not shutil.which("yt-dlp"):
        raise RuntimeError("未找到 yt-dlp。请在境外采集节点执行：pip install yt-dlp")

    cfg = sources()["youtube"]
    accounts: list[dict] = []
    posts: list[dict] = []

    for ch in cfg.get("channels", []):
        account = {
            "platform": "youtube",
            "platform_uid": ch["handle"],
            "handle": ch["handle"],
            "display_name": ch.get("display_name", ch["handle"]),
            "account_class": ch.get("account_class", "official_unit"),
            "verification": "platform_badge",
            "org": ch.get("org"),
            "raw": {"channel_url": ch["url"]},
        }
        cmd = [
            "yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings",
            "--playlist-end", str(limit), ch["url"],
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=180)
        except Exception as exc:
            print(f"[youtube] 跳过 {ch['handle']}：{exc}")
            continue

        if proc.returncode != 0 and not proc.stdout.strip():
            print(f"[youtube] 跳过 {ch['handle']}：{proc.stderr.strip()[:160]}")
            continue

        count = 0
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            vid = e.get("id")
            if not vid:
                continue
            title = e.get("title") or ""
            desc = e.get("description") or ""
            blob = f"{title}\n{desc}"
            tags = taxonomy.detect_tags(blob, defaults=["视频"])
            services = taxonomy.detect_services(blob)

            media = []
            thumb = _best_thumb(e)
            if download and thumb and media_dir:
                got = download_media(thumb, media_dir)
                if got:
                    media.append({
                        "ordinal": 1,
                        "media_type": "image",
                        "role": "thumbnail",
                        "remote_url": thumb,
                        "local_file": got["local_file"],
                        "sha256": got["sha256"],
                        "filesize": got["filesize"],
                        "alt_text": title,
                    })

            posts.append({
                "platform": "youtube",
                "account_uid": account["platform_uid"],
                "native_id": vid,
                "url": e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}",
                "canonical_url": f"https://www.youtube.com/watch?v={vid}",
                "post_type": "video",
                "title": title,
                "published_at": _upload_date(e.get("upload_date")),
                "collected_at": now_iso(),
                "lang": "en",
                "text_raw": desc,
                "text_html": "",
                "content_hash": sha256_text(blob),
                "metrics": {"views": e.get("view_count"), "duration": e.get("duration")},
                "card": {},
                "poll": {},
                "raw": {"channel_id": e.get("channel_id"), "channel": e.get("channel"), "duration": e.get("duration")},
                "source_channel": f"youtube:{ch['handle']}",
                "author_name": e.get("channel") or account["display_name"],
                "service_hint": ",".join(services),
                "tags": tags,
                "media": media,
            })
            count += 1

        accounts.append(account)
        print(f"[youtube] {ch['handle']} 采集 {count} 条")

    return {"accounts": accounts, "posts": posts}
