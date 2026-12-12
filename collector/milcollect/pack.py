"""打包：把 outbox 变成可回传的 shard（zip + 清单 + 哈希）。

shard 结构：
  manifest.json
  accounts.jsonl
  posts.jsonl
  media/<sha256>.<ext>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from .config import DIRS, ensure_dirs
from .utils import read_jsonl, dump_jsonl, now_iso

SCHEMA_VERSION = "1.0"
COLLECTOR_VERSION = "0.1.0"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pack(outbox: Path, dist_dir: Path | None = None) -> Path:
    ensure_dirs()
    dist_dir = dist_dir or DIRS["dist"]
    dist_dir.mkdir(parents=True, exist_ok=True)

    accounts = read_jsonl(outbox / "accounts.jsonl")
    posts = read_jsonl(outbox / "posts.jsonl")
    if not posts:
        raise RuntimeError(f"outbox 中没有帖子：{outbox}")

    shard_id = "shard-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    staging = dist_dir / shard_id
    media_dir = staging / "media"
    staging.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(exist_ok=True)

    copied: dict[str, str] = {}
    for post in posts:
        for m in post.get("media", []):
            src = Path(m.get("local_file") or "")
            if not src.exists():
                m["download_status"] = "missing"
                m["local_file"] = None
                continue
            ext = src.suffix or ".bin"
            name = f"{m['sha256']}{ext}"
            if name not in copied:
                shutil.copy2(src, media_dir / name)
                copied[name] = str(media_dir / name)
            m["local_file"] = f"media/{name}"

    dump_jsonl(staging / "accounts.jsonl", accounts)
    dump_jsonl(staging / "posts.jsonl", posts)

    files = []
    for path in sorted(staging.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            files.append({
                "path": path.relative_to(staging).as_posix(),
                "sha256": _sha256_file(path),
                "size": path.stat().st_size,
            })

    sources: dict[str, int] = {}
    for p in posts:
        key = p.get("source_channel") or p.get("platform", "unknown")
        sources[key] = sources.get(key, 0) + 1

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "collector_version": COLLECTOR_VERSION,
        "shard_id": shard_id,
        "created_at": now_iso(),
        "counts": {
            "accounts": len(accounts),
            "posts": len(posts),
            "media": len(copied),
        },
        "sources": sources,
        "files": files,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    zip_path = dist_dir / f"{shard_id}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(staging).as_posix())

    digest = _sha256_file(zip_path)
    (dist_dir / f"{shard_id}.zip.sha256").write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")

    shutil.rmtree(staging, ignore_errors=True)
    print(f"[pack] {zip_path.name}  帖子 {len(posts)} / 账号 {len(accounts)} / 媒体 {len(copied)}  sha256={digest[:16]}…")
    return zip_path
