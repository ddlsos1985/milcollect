"""通用工具：HTTP、文本、时间、哈希。仅使用标准库，保证本机零依赖可跑。"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in ("p", "div", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    p = _TextExtractor()
    p.feed(raw)
    text = "".join(p.parts)
    text = html.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def first_img_src(raw: str | None) -> str | None:
    if not raw:
        return None
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw, re.I)
    return m.group(1) if m else None


def http_get(url: str, timeout: int = 30, retries: int = 2) -> bytes:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": "*/*",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"HTTP 获取失败: {url} -> {last}")


def guess_ext(url: str, content_type: str = "") -> str:
    ct = (content_type or "").lower()
    if "jpeg" in ct or "jpg" in ct:
        return ".jpg"
    if "png" in ct:
        return ".png"
    if "webp" in ct:
        return ".webp"
    if "gif" in ct:
        return ".gif"
    if "mp4" in ct:
        return ".mp4"
    path = urllib.parse.urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".bin"


def download_media(url: str, dest_dir: Path, timeout: int = 45) -> dict | None:
    """下载单个媒体，按内容哈希命名，返回媒体元数据。失败返回 None。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*,video/*,*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
    except Exception:
        return None
    if not data or len(data) < 256:
        return None
    if ctype and not (ctype.startswith("image/") or ctype.startswith("video/") or ctype == "application/octet-stream"):
        return None
    digest = hashlib.sha256(data).hexdigest()
    ext = guess_ext(url, ctype)
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / f"{digest[:20]}{ext}"
    if not path.exists():
        path.write_bytes(data)
    return {
        "sha256": digest,
        "local_file": str(path),
        "filesize": len(data),
        "media_type": "video" if ctype.startswith("video/") else "image",
        "ext": ext,
    }


def download_file(url: str, dest_dir: Path, timeout: int = 600,
                  max_bytes: int = 200 * 1024 * 1024, media_type: str = "video") -> dict | None:
    """流式下载大文件（视频），带大小上限，按内容哈希命名。失败返回 None。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / f".dl-{os.getpid()}-{abs(hash(url)) % 10 ** 8}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            if total and total > max_bytes:
                print(f"[media] 跳过 {total / 1048576:.0f}MB，超过上限 {max_bytes / 1048576:.0f}MB")
                return None
            with tmp.open("wb") as f:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        f.close()
                        tmp.unlink(missing_ok=True)
                        return None
                    digest.update(chunk)
                    f.write(chunk)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        print(f"[media] 下载失败 {url}：{exc}")
        return None

    if size < 1024:
        tmp.unlink(missing_ok=True)
        return None

    sha = digest.hexdigest()
    ext = guess_ext(url, "")
    path = dest_dir / f"{sha[:20]}{ext}"
    if path.exists():
        tmp.unlink(missing_ok=True)
    else:
        tmp.replace(path)
    return {
        "sha256": sha,
        "local_file": str(path),
        "filesize": size,
        "media_type": media_type,
        "ext": ext,
    }


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def parse_rfc822(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return to_utc_iso(dt)
    except Exception:
        return None


def parse_iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        v = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return to_utc_iso(dt)
    except Exception:
        return None


def to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return to_utc_iso(datetime.now(timezone.utc))


def today_str() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def dump_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def excerpt(text: str, limit: int = 220) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    return t[:limit] + ("…" if len(t) > limit else "")
