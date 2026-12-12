"""路径与配置。所有目录以项目根目录为基准，境外节点与境内接收端共用。"""
from __future__ import annotations

import json
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent          # collector/milcollect
COLLECTOR_DIR = PKG_DIR.parent                     # collector
ROOT = COLLECTOR_DIR.parent                        # 项目根
CONFIG_DIR = COLLECTOR_DIR / "config"

DIRS = {
    "db": ROOT / "db",
    "outbox": ROOT / "outbox",
    "dist": ROOT / "dist",
    "inbox": ROOT / "inbox",
    "storage": ROOT / "storage",
    "media": ROOT / "storage" / "media",
    "thumb": ROOT / "storage" / "thumb",
    "wacz": ROOT / "storage" / "wacz",
    "web": ROOT / "web",
    "reports": ROOT / "reports",
    "logs": ROOT / "logs",
    "state": ROOT / "state",
}

DB_PATH = DIRS["db"] / "mil.db"
# DDL 放在 collector 内部，保证只上传 collector + .github 就能在云端独立运行
SCHEMA_PATH = COLLECTOR_DIR / "sql" / "schema.sql"


def ensure_dirs() -> None:
    for p in DIRS.values():
        p.mkdir(parents=True, exist_ok=True)


def load_json(path: Path | str):
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def sources() -> dict:
    return load_json(CONFIG_DIR / "sources.json")


def org_units() -> list[dict]:
    return load_json(CONFIG_DIR / "org_units.json")
