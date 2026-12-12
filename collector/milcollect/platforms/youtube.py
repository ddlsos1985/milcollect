"""YouTube 采集器（依赖 yt-dlp，需在境外节点运行）。

命令：yt-dlp --flat-playlist --dump-json --playlist-end N <channel_url>
元数据 + 封面 + 视频本体（按 --video 配额、受 max_height/max_mb 限制）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .. import taxonomy
from ..config import sources
from ..utils import download_media, now_iso, sha256_text


def _download_video(vid: str, page_url: str, dest_dir: Path, max_height: int = 720, max_mb: int = 120) -> dict | None:
    """下载视频本体，返回与 download_media 同构的字典。"""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    fmt = (
        f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/"
        f"b[height<={max_height}]/b"
    )
    cmd = [
        "yt-dlp", "--no-warnings", "--no-playlist", "--no-progress",
        "-f", fmt, "--merge-output-format", "mp4",
        "--max-filesize", f"{max_mb}M",
        "-o", str(dest_dir / f"{vid}.%(ext)s"),
        page_url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=900)
    except Exception as exc:
        print(f"[youtube] 视频 {vid} 下载异常：{exc}")
        return None

    cands = [p for p in dest_dir.glob(f"{vid}.*") if p.suffix.lower() not in (".part", ".ytdl")]
    if not cands:
        reason = (proc.stderr or "").strip().splitlines()
        print(f"[youtube] 视频 {vid} 未落盘：{reason[-1][:140] if reason else proc.returncode}")
        return None

    path = max(cands, key=lambda p: p.stat().st_size)
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    ext = path.suffix.lower() or ".mp4"
    return {
        "sha256": h.hexdigest(),
        "local_file": str(path),
        "filesize": path.stat().st_size,
        "media_type": "video",
        "ext": ext,
    }


def _channel_title(url: str) -> str:
    """flat-playlist 的条目里没有 channel 字段，回退到一次 playlist 级查询。"""
    try:
        proc = subprocess.run(
            ["yt-dlp", "--flat-playlist", "--playlist-end", "1", "--dump-single-json", "--no-warnings", url],
            capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=180,
        )
        data = json.loads(proc.stdout or "{}")
    except Exception:
        return ""
    return data.get("title") or data.get("channel") or data.get("uploader") or ""


def _load_archive(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    return {ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()}


def _append_archive(path: Path | None, vid: str) -> None:
    if not path:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(vid + "\n")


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


def collect(
    limit: int = 15,
    download: bool = True,
    media_dir: Path | None = None,
    video_budget: int = 0,
    video_per_channel: int = 1,
    archive: Path | None = None,
) -> dict:
    if not shutil.which("yt-dlp"):
        raise RuntimeError("未找到 yt-dlp。请在境外采集节点执行：pip install yt-dlp")

    cfg = sources()["youtube"]
    accounts: list[dict] = []
    posts: list[dict] = []
    known_videos = _load_archive(archive)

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

        entries: list[dict] = []
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("id"):
                entries.append(e)

        # 频道名校验：handle 可能被抢注或改名，名字不符就整条丢弃
        expect = ch.get("expect")
        real_name = ""
        if entries:
            f0 = entries[0]
            real_name = (f0.get("channel") or f0.get("playlist_title")
                         or f0.get("uploader") or f0.get("playlist_uploader") or "")
        if not real_name:
            real_name = _channel_title(ch["url"])
        if expect and expect.lower() not in real_name.lower():
            print(f"[youtube] 跳过 {ch['handle']}：实际频道名「{real_name or '未知'}」与预期「{expect}」不符")
            continue

        count = 0
        for idx, e in enumerate(entries):
            vid = e.get("id")
            if not vid:
                continue
            page_url = e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={vid}"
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

            # 视频本体：受全局配额、单频道条目数、已下载归档三重限制
            if video_budget > 0 and media_dir and idx < video_per_channel and vid not in known_videos:
                gotv = _download_video(vid, page_url, media_dir)
                if gotv:
                    media.append({
                        "ordinal": 2,
                        "media_type": "video",
                        "role": "video",
                        "remote_url": page_url,
                        "local_file": gotv["local_file"],
                        "sha256": gotv["sha256"],
                        "filesize": gotv["filesize"],
                        "alt_text": title,
                    })
                    known_videos.add(vid)
                    _append_archive(archive, vid)
                    video_budget -= 1
                    print(f"[youtube] 视频落盘 {vid} {gotv['filesize'] / 1048576:.1f}MB 剩余配额 {video_budget}")

            posts.append({
                "platform": "youtube",
                "account_uid": account["platform_uid"],
                "native_id": vid,
                "url": page_url,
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
        print(f"[youtube] {ch['handle']} -> {real_name or account['display_name']} 采集 {count} 条")

    return {"accounts": accounts, "posts": posts}
