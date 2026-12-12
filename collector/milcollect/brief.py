"""态势周报：按作战序列组织，不按信息流组织。

输出 reports/美陆军防空反导态势周报-{日期}.html，每条都带原文链接，双语呈现。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from .config import CONFIG_DIR, DIRS
from .store import connect

TYPE_LABEL = {"service": "军种", "command": "司令部", "brigade": "旅",
              "battalion": "营", "wing": "联队"}

CSS = """
:root{--navy:#0f2338;--gold:#a8862a;--line:#e2e8ee;--ink:#22303c;--muted:#7b8b99}
*{box-sizing:border-box}
body{margin:0;background:#f6f8fa;color:var(--ink);
  font-family:"Microsoft YaHei","PingFang SC",-apple-system,"Segoe UI",sans-serif;
  font-size:14px;line-height:1.7}
.page{max-width:1000px;margin:0 auto;padding:0 28px 60px}
header{background:linear-gradient(120deg,#0f2338,#1b3b57);color:#fff;padding:34px 28px 26px;margin-bottom:26px}
header .kicker{font-size:12px;letter-spacing:.22em;color:#9fb6c9;margin-bottom:8px}
header h1{margin:0 0 10px;font-size:25px;letter-spacing:.02em}
header .meta{font-size:13px;color:#b9cbd9}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:0 0 26px}
.kpi{background:#fff;border-radius:8px;padding:16px 18px;border:1px solid var(--line)}
.kpi b{display:block;font-size:26px;color:var(--navy);line-height:1.2}
.kpi span{font-size:12px;color:var(--muted)}
h2{font-size:16px;margin:30px 0 12px;padding-left:11px;border-left:4px solid var(--gold);color:var(--navy)}
h2 small{font-weight:400;color:var(--muted);font-size:12px;margin-left:8px}
.unit{background:#fff;border:1px solid var(--line);border-radius:8px;margin-bottom:14px;overflow:hidden}
.uh{display:flex;align-items:center;gap:10px;padding:12px 16px;background:#fbfcfd;border-bottom:1px solid var(--line)}
.uh .tag{font-size:11px;padding:2px 8px;border-radius:99px;background:#e8eef4;color:#4a6076}
.uh .nm{font-weight:600;font-size:14px}
.uh .n{margin-left:auto;font-size:12px;color:var(--muted)}
.item{padding:12px 16px;border-top:1px solid #f0f4f7}
.item:first-child{border-top:none}
.item .t{font-size:14px;font-weight:600;color:#16324b;margin:0 0 3px}
.item .en{font-size:12px;color:var(--muted);margin:0 0 5px}
.item .d{font-size:12px;color:#8b9aa8}
.item .d a{color:#2f6690;text-decoration:none;margin-left:8px}
.item .d a:hover{text-decoration:underline}
.item p{margin:4px 0 0;font-size:13px;color:#41525f}
.empty{background:#fff;border:1px dashed #cfd9e2;border-radius:8px;padding:16px;color:var(--muted);font-size:13px}
footer{margin-top:36px;padding-top:16px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}
"""


def _load_orbat() -> dict:
    return json.loads((CONFIG_DIR / "ada_orbat.json").read_text(encoding="utf-8"))


def _rows(days: int) -> list[dict]:
    conn = connect()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = conn.execute(
        """select p.id, p.title, p.title_zh, p.text_raw, p.text_zh, p.url, p.platform,
                  p.published_at, p.tags_json, a.handle, a.display_name
           from post p join account a on a.id = p.account_id
           where coalesce(p.published_at, p.collected_at) >= ?
           order by p.published_at desc limit 600""",
        (since,),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        try:
            tags = json.loads(r["tags_json"] or "[]")
        except Exception:
            tags = []
        out.append({
            "id": r["id"], "title": r["title"] or "", "title_zh": r["title_zh"] or "",
            "text": r["text_raw"] or "", "text_zh": r["text_zh"] or "",
            "url": r["url"] or "", "platform": r["platform"],
            "published": (r["published_at"] or "")[:10],
            "tags": tags, "handle": (r["handle"] or "").lower(),
            "account": r["display_name"] or r["handle"] or "",
        })
    return out


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _item_html(it: dict) -> str:
    zh = it["title_zh"] or ""
    en = it["title"] or ""
    head = zh or en or "（无标题）"
    alt = f'<p class="en">{_esc(en)}</p>' if zh and en and zh != en else ""
    body = (it["text_zh"] or it["text"] or "").strip()
    body = body[:160].replace("\n", " ")
    body_html = f"<p>{_esc(body)}…</p>" if body else ""
    link = f'<a href="{_esc(it["url"])}" target="_blank" rel="noopener">原文</a>' if it["url"] else ""
    return (
        f'<div class="item"><p class="t">{_esc(head)}</p>{alt}'
        f'<div class="d">{it["published"]} · {_esc(it["platform"])}{link}</div>'
        f"{body_html}</div>"
    )


def render_brief(days: int = 30, per_unit: int = 6) -> str:
    obrat = _load_orbat()["nodes"]
    node_by_handle = {n["id"].lower(): n for n in obrat}
    rows = _rows(days)

    groups: dict[str, list[dict]] = {}
    other: list[dict] = []
    for it in rows:
        node = node_by_handle.get(it["handle"])
        if node:
            groups.setdefault(node["id"], []).append(it)
        elif it["platform"] == "news":
            other.append(it)

    order = [n for n in obrat if n["id"] in groups]
    order.sort(key=lambda n: {"command": 0, "brigade": 1, "battalion": 2,
                              "wing": 1, "service": 3}.get(n["type"], 4))

    sections = []
    for n in order:
        items = groups[n["id"]][:per_unit]
        rows_html = "".join(_item_html(i) for i in items)
        sections.append(
            f'<div class="unit"><div class="uh">'
            f'<span class="tag">{TYPE_LABEL.get(n["type"], n["type"])}</span>'
            f'<span class="nm">{_esc(n["name"])}</span>'
            f'<span class="n">{len(groups[n["id"]])} 条</span></div>{rows_html}</div>'
        )

    other_html = ""
    if other:
        items = other[:10]
        other_html = ('<h2>相关公开报道<small>来自新闻索引通道，非官方账号发布</small></h2>'
                      f'<div class="unit">{"".join(_item_html(i) for i in items)}</div>')

    tag_count: dict[str, int] = {}
    for it in rows:
        for t in it["tags"]:
            tag_count[t] = tag_count.get(t, 0) + 1
    top_tags = sorted(tag_count.items(), key=lambda x: -x[1])[:8]
    tags_html = "".join(f'<span class="tag" style="margin-right:6px">{_esc(k)} {v}</span>' for k, v in top_tags)

    dates = [it["published"] for it in rows if it["published"]]
    span = f"{min(dates)} 至 {max(dates)}" if dates else "无数据"
    today = datetime.now().strftime("%Y-%m-%d")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>美陆军防空反导态势周报 {today}</title><style>{CSS}</style></head><body>
<header>
  <div class="kicker">OPEN SOURCE INTELLIGENCE BRIEF</div>
  <h1>美陆军防空反导（ADA）与空军重点单位态势周报</h1>
  <div class="meta">生成日期 {today} · 数据窗口最近 {days} 天 · 实际覆盖 {span}</div>
</header>
<div class="page">
  <div class="kpis">
    <div class="kpi"><b>{len(rows)}</b><span>本期条目</span></div>
    <div class="kpi"><b>{len(order)}</b><span>涉及单位</span></div>
    <div class="kpi"><b>{len(tag_count)}</b><span>主题标签</span></div>
    <div class="kpi"><b>{len(other)}</b><span>公开报道</span></div>
  </div>
  <h2>本期主题分布</h2>
  <div style="background:#fff;border:1px solid var(--line);border-radius:8px;padding:14px 16px">{tags_html or '<span class="empty">暂无标签</span>'}</div>
  <h2>按作战序列</h2>
  {"".join(sections) if sections else '<div class="empty">本期窗口内没有单位级内容，可放宽 --days 或先补采。</div>'}
  {other_html}
  <footer>
    数据来源：DVIDS 官方单位频道、GDELT 新闻索引；每条均附原文链接。
    本报告由本地采集库自动生成，中文标题为机器翻译，英文原文为准。
  </footer>
</div></body></html>"""

    out = DIRS["reports"] / f"美陆军防空反导态势周报-{today}.html"
    out.write_text(html, encoding="utf-8")
    return str(out)
