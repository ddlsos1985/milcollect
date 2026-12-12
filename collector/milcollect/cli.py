"""命令行入口：init / collect / pack / ingest / render / loop / status。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import config
from .config import DIRS, ensure_dirs
from .ingest import ingest
from .pack import pack
from .render import render_all
from .store import connect, init_db
from .utils import dump_jsonl, now_iso


def cmd_init(_args) -> None:
    ensure_dirs()
    init_db()
    print(f"[init] 数据库：{config.DB_PATH}")
    print(f"[init] 目录：outbox / dist / inbox / storage / web / reports 已就绪")


def _run_source(name: str, limit: int, download: bool, media_dir: Path, video_budget: int = 0, archive: Path | None = None):
    if name == "dvids":
        from .platforms import dvids
        return dvids.collect(limit=limit, download=download, media_dir=media_dir)
    if name == "dvids_unit":
        from .platforms import dvids
        umax = (config.sources().get("dvids_units") or {}).get("video_max_mb", 120)
        return dvids.collect_units(
            limit=limit, download=download, media_dir=media_dir,
            video_budget=video_budget, max_video_mb=umax,
        )
    if name == "apify":
        from .platforms import apify
        return apify.collect(limit=limit, download=download, media_dir=media_dir)
    if name == "gdelt":
        from .platforms import gdelt
        return gdelt.collect(limit=max(limit, 120), download=download, media_dir=media_dir)
    if name == "rss":
        from .platforms import rss_media
        return rss_media.collect(limit=limit, download=download, media_dir=media_dir)
    if name == "gov_rss":
        from .platforms import rss_media
        return rss_media.collect_gov(limit=limit, download=download, media_dir=media_dir)
    if name == "truth":
        from .platforms import truth
        return truth.collect(limit=limit, download=download, media_dir=media_dir)
    if name == "youtube":
        from .platforms import youtube
        return youtube.collect(
            limit=limit, download=download, media_dir=media_dir,
            video_budget=video_budget, archive=archive,
        )
    if name == "mirror":
        from .platforms import mirror
        return mirror.collect(limit=limit, download=download, media_dir=media_dir)
    raise ValueError(f"未知来源：{name}")


def cmd_collect(args) -> Path:
    ensure_dirs()
    init_db()
    run_id = "run-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = DIRS["outbox"] / run_id
    media_dir = run_dir / "media"
    run_dir.mkdir(parents=True, exist_ok=True)

    if args.source == "all":
        names = ["dvids", "dvids_unit", "rss", "mirror"]
    elif args.source == "focus":
        # 重点方向：美空军 + 陆军防空炮兵（本机可直连，无需云端）
        names = ["dvids_unit", "gdelt", "rss"]
    elif args.source == "cloud":
        # 云端节点专用：本机不可达的信源在这里跑，跑完打包回推
        names = ["dvids", "rss", "gov_rss", "truth", "youtube"]
    else:
        names = [s.strip() for s in args.source.split(",") if s.strip()]

    accounts: list[dict] = []
    posts: list[dict] = []
    seen_acc: set[tuple[str, str]] = set()

    for name in names:
        try:
            result = _run_source(
                name, args.limit, not args.no_media, media_dir,
                video_budget=getattr(args, "video", 0),
                archive=DIRS["state"] / "yt_archive.txt",
            )
        except Exception as exc:
            print(f"[collect] {name} 失败：{exc}")
            continue

        for acc in (result.get("accounts") or ([result["account"]] if result.get("account") else [])):
            key = (acc["platform"], acc["platform_uid"])
            if key not in seen_acc:
                seen_acc.add(key)
                accounts.append(acc)
        got = result.get("posts") or []
        posts.extend(got)
        print(f"[collect] {name} -> {len(got)} 条")

    if not posts:
        raise SystemExit("没有采集到任何数据，终止。")

    dump_jsonl(run_dir / "accounts.jsonl", accounts)
    dump_jsonl(run_dir / "posts.jsonl", posts)
    print(f"[collect] 输出：{run_dir}  账号 {len(accounts)} / 帖子 {len(posts)}")
    return run_dir


def cmd_pack(args) -> Path:
    outbox = Path(args.inbox) if args.inbox else _latest_run()
    if not outbox or not outbox.exists():
        raise SystemExit("找不到可打包的 outbox，先执行 collect。")
    return pack(outbox)


def _latest_run() -> Path | None:
    runs = sorted([p for p in DIRS["outbox"].glob("run-*") if p.is_dir()])
    return runs[-1] if runs else None


def _latest_shard() -> Path | None:
    shards = sorted(DIRS["dist"].glob("shard-*.zip"))
    return shards[-1] if shards else None


def cmd_ingest(args) -> None:
    shard = Path(args.shard) if args.shard else _latest_shard()
    if not shard or not shard.exists():
        raise SystemExit("找不到 shard。")
    print(f"[ingest] shard：{shard}")
    ingest(shard)


def cmd_render(_args) -> None:
    render_all()


def cmd_loop(args) -> None:
    cmd_init(args)
    run_dir = cmd_collect(args)
    shard = pack(run_dir)
    ingest(shard)
    # 入库后补译，再渲染，保证看板出来就是双语
    from .translate import translate_pending

    stats = translate_pending(limit=40)
    print(f"[loop] 翻译：标题 {stats['title_ok']} / 正文 {stats['text_ok']} / 失败 {stats['failed']}")
    render_all()


def cmd_reclassify(_args) -> None:
    """规则更新后重算军种与标签，不改变原文与哈希。"""
    from .taxonomy import detect_services, detect_tags

    defaults = {"dvids": "官方影像", "rss": "国防媒体", "truth": "高层表态", "youtube": "视频"}
    conn = connect()
    rows = conn.execute("SELECT id, platform, post_type, title, text_raw FROM post").fetchall()
    for r in rows:
        title = r["title"] or ""
        blob = f"{title}\n{r['text_raw'] or ''}"
        services = detect_services(title) or detect_services(blob)
        default = defaults.get(r["platform"])
        if r["platform"] == "dvids" and r["post_type"] == "news":
            default = "官方通稿"
        tags = detect_tags(blob, defaults=[default] if default else [])
        conn.execute(
            "UPDATE post SET service_hint=?, tags_json=? WHERE id=?",
            (",".join(services), json.dumps(tags, ensure_ascii=False), r["id"]),
        )
    conn.commit()
    conn.close()
    print(f"[reclassify] 已重算 {len(rows)} 条")


def _discover_feeds() -> list[str]:
    """在各军种站点页面里找真实的 RSS 地址（只能在云端节点用）。"""
    import re

    from .utils import http_get

    hosts = [
        "www.navy.mil",
        "www.marines.mil",
        "www.spaceforce.mil",
        "www.army.mil",
        "www.news.uscg.mil",
    ]
    paths = ["/", "/RSS/", "/rss/", "/RSS", "/News/RSS/"]
    articlecs = re.compile(r"/DesktopModules/ArticleCS/RSS\.ashx\?[^\"'\s<]+")
    xml_link = re.compile(r"href=[\"']([^\"']+\.(?:xml|rss))[\"']", re.I)
    found: set[str] = set()

    for host in hosts:
        for path in paths:
            try:
                raw = http_get(f"https://{host}{path}", timeout=20, retries=0)
            except Exception as exc:
                print(f"[discover] {host}{path} -> {type(exc).__name__}")
                continue
            text = raw.decode("utf-8", "ignore")
            hits = set()
            for m in articlecs.finditer(text):
                hits.add(f"https://{host}{m.group(0).replace('&amp;', '&')}")
            for m in xml_link.finditer(text):
                u = m.group(1)
                if u.startswith("http"):
                    hits.add(u)
                elif u.startswith("/"):
                    hits.add(f"https://{host}{u}")
            print(f"[discover] {host}{path} -> {len(raw)} B, 命中 {len(hits)}")
            found |= hits

    return sorted(found)


def cmd_probe(args) -> None:
    """实测当前节点对各个信源的可达性，用于确认「本机不可达 / 云端可达」。"""
    from .config import sources
    from .utils import http_get

    if getattr(args, "discover", False):
        got = _discover_feeds()
        print(f"[discover] 找到 {len(got)} 个候选 RSS 地址")
        for u in got:
            print(f"[discover] {u}")
        return

    cfg = sources()
    targets: list[tuple[str, str]] = []
    for f in (cfg.get("dvids") or {}).get("feeds", []):
        targets.append((f"dvids:{f['kind']}", f["url"]))
    for f in (cfg.get("rss") or {}).get("feeds", []):
        targets.append((f"rss:{f['platform_uid']}", f["url"]))
    for f in (cfg.get("gov_rss") or {}).get("feeds", []):
        targets.append((f"gov:{f['platform_uid']}", f["url"]))
    targets.append(("truth:api", "https://truthsocial.com/api/v1/accounts/lookup?acct=realDonaldTrump"))
    targets.append(("x:fxtwitter", "https://api.fxtwitter.com/status/20"))

    ok = 0
    for name, url in targets:
        try:
            raw = http_get(url, timeout=25, retries=0)
            ok += 1
            print(f"[probe] OK   {name:<24} {len(raw):>8} B  {url}")
        except Exception as exc:
            print(f"[probe] FAIL {name:<24} {type(exc).__name__}: {exc}")
    print(f"[probe] 可达 {ok}/{len(targets)}")


def cmd_translate(args) -> None:
    """补齐中英双语：把英文标题/摘要翻成中文并缓存。"""
    from .translate import translate_pending

    init_db()
    stats = translate_pending(limit=args.limit, refresh=args.refresh, sleep=args.sleep)
    print(f"[translate] 处理 {stats['total']} 条：标题成功 {stats['title_ok']} / 正文成功 {stats['text_ok']} / 失败 {stats['failed']}")


SOCIAL_SKIP = {"facebook.com/2008/fbml", "facebook.com/dvids", "twitter.com/dvidshub"}


def cmd_social(args) -> None:
    """从 DVIDS 部队页抓取各部队的 Facebook / X 账号，落盘成台账。"""
    import re as _re

    from .config import CONFIG_DIR, sources
    from .utils import http_get

    units = (sources().get("dvids_units") or {}).get("units", [])
    pat = _re.compile(r"https?://(?:www\.)?(?:facebook\.com|fb\.com|x\.com|twitter\.com)/[A-Za-z0-9_.\-/]+")
    out = {"generated_at": now_iso(), "source": "dvidshub unit pages", "units": []}

    for u in units:
        try:
            html = http_get(f"https://www.dvidshub.net/unit/{u['handle']}", timeout=30).decode("utf-8", "ignore")
        except Exception as exc:
            print(f"[social] {u['handle']} 页面获取失败：{exc}")
            continue
        links = set()
        for m in pat.finditer(html):
            link = m.group(0).rstrip("/")
            key = link.replace("https://", "").replace("http://", "").replace("www.", "").lower()
            if key in SOCIAL_SKIP:
                continue
            links.add(link)
        fb = sorted(l for l in links if "facebook" in l or "fb.com" in l)
        xs = sorted(l for l in links if "twitter" in l or "x.com" in l)
        out["units"].append({
            "handle": u["handle"],
            "display_name": u.get("display_name"),
            "org": u.get("org"),
            "dvids_unit_id": u.get("id"),
            "facebook": fb,
            "x": xs,
            "fetch_status": "待接入：FB 需登录态 / X 无时间线接口",
        })
        print(f"[social] {u['handle']:<12} FB {len(fb)} / X {len(xs)}")

    path = CONFIG_DIR / "social_targets.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(len(u["facebook"]) + len(u["x"]) for u in out["units"])
    print(f"[social] 已写入 {path}，共 {total} 个社交账号线索")


def cmd_brief(args) -> None:
    """生成按作战序列组织的态势周报。"""
    from .brief import render_brief

    print(f"[brief] 周报 -> {render_brief(days=args.days)}")


def cmd_orbat(_args) -> None:
    """生成作战序列图谱。"""
    from .orbat import render_orbat

    print(f"[orbat] 图谱 -> {render_orbat()}")


def cmd_status(_args) -> None:
    conn = connect()
    rows = {
        "帖子": conn.execute("SELECT COUNT(*) c FROM post").fetchone()["c"],
        "账号": conn.execute("SELECT COUNT(*) c FROM account").fetchone()["c"],
        "媒体": conn.execute("SELECT COUNT(*) c FROM media").fetchone()["c"],
        "修订": conn.execute("SELECT COUNT(*) c FROM post_revision").fetchone()["c"],
        "采集批次": conn.execute("SELECT COUNT(*) c FROM collect_run").fetchone()["c"],
    }
    print("== 库存 ==")
    for k, v in rows.items():
        print(f"  {k}: {v}")
    print("== 最近批次 ==")
    for r in conn.execute("SELECT run_id, fetched, inserted, updated, media_ok, finished_at FROM collect_run ORDER BY id DESC LIMIT 5"):
        print(f"  {r['run_id']}  抓取{r['fetched']} 新增{r['inserted']} 更新{r['updated']} 媒体{r['media_ok']}  {r['finished_at']}")
    print("== 平台分布 ==")
    for r in conn.execute("SELECT platform, COUNT(*) c FROM post GROUP BY platform ORDER BY c DESC"):
        print(f"  {r['platform']}: {r['c']}")
    conn.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="milcollect", description="美军信息跟踪 · 采集与入库")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化目录与数据库").set_defaults(func=cmd_init)

    c = sub.add_parser("collect", help="采集")
    c.add_argument("--source", default="all", help="all | cloud | dvids | rss | gov_rss | truth | youtube | mirror，可逗号组合")
    c.add_argument("--limit", type=int, default=30, help="每个源/频道的条数上限")
    c.add_argument("--no-media", action="store_true", help="只取元数据，不下载媒体")
    c.add_argument("--video", type=int, default=0, help="本批次最多下载多少个视频本体（0=只取封面）")
    c.set_defaults(func=cmd_collect)

    pk = sub.add_parser("pack", help="打包 shard")
    pk.add_argument("--inbox", default=None, help="指定 outbox 目录；默认取最新 run")
    pk.set_defaults(func=cmd_pack)

    ing = sub.add_parser("ingest", help="校验并入库")
    ing.add_argument("--shard", default=None, help="zip 或解压目录；默认取最新 shard")
    ing.set_defaults(func=cmd_ingest)

    sub.add_parser("render", help="生成看板与日报").set_defaults(func=cmd_render)
    sub.add_parser("reclassify", help="按最新规则重算军种与标签").set_defaults(func=cmd_reclassify)

    lp = sub.add_parser("loop", help="一次跑完 collect → pack → ingest → render")
    lp.add_argument("--source", default="all")
    lp.add_argument("--limit", type=int, default=30)
    lp.add_argument("--no-media", action="store_true")
    lp.add_argument("--video", type=int, default=0)
    lp.set_defaults(func=cmd_loop)

    sub.add_parser("status", help="查看库存状态").set_defaults(func=cmd_status)
    tl = sub.add_parser("translate", help="补齐中英双语（标题+摘要）")
    tl.add_argument("--limit", type=int, default=40)
    tl.add_argument("--refresh", action="store_true", help="连已翻过的也重翻")
    tl.add_argument("--sleep", type=float, default=0.6, help="每次请求间隔秒数")
    tl.set_defaults(func=cmd_translate)
    sub.add_parser("social", help="抓取各部队的 FB/X 账号线索").set_defaults(func=cmd_social)
    sub.add_parser("orbat", help="生成作战序列图谱").set_defaults(func=cmd_orbat)
    br = sub.add_parser("brief", help="生成按作战序列组织的态势周报")
    br.add_argument("--days", type=int, default=30)
    br.set_defaults(func=cmd_brief)
    pb = sub.add_parser("probe", help="实测各信源可达性（云端跑一遍最准）")
    pb.add_argument("--discover", action="store_true", help="在各军种站点抓取真实 RSS 地址")
    pb.set_defaults(func=cmd_probe)
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
