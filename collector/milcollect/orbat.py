"""作战序列图谱：把采集到的内容挂回部队编制上，而不是只做一个信息流。

输出 web/美陆军防空反导作战序列图谱.html（自包含，双击可开）。
"""
from __future__ import annotations

import json
from datetime import datetime

from .config import CONFIG_DIR, DIRS
from .store import connect

TYPE_LABEL = {
    "service": "军种",
    "command": "司令部",
    "brigade": "旅",
    "battalion": "营",
    "wing": "联队",
}
TYPE_ORDER = {"service": 0, "command": 1, "brigade": 2, "battalion": 3, "wing": 2}


def _load_orbat() -> dict:
    path = CONFIG_DIR / "ada_orbat.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _unit_posts() -> dict[str, dict]:
    """按账号 handle 聚合采集量，handle 与节点 id 一致时才计入。"""
    conn = connect()
    rows = conn.execute(
        """select a.handle h, count(p.id) n, max(p.published_at) latest
           from post p join account a on a.id = p.account_id
           group by a.handle"""
    ).fetchall()
    latest: dict[str, list[str]] = {}
    for r in conn.execute(
        """select a.handle h, p.title t, p.published_at d from post p
           join account a on a.id = p.account_id
           where a.platform='dvids' order by p.published_at desc limit 400"""
    ).fetchall():
        latest.setdefault(r["h"], []).append(f"{r['d'][:10] if r['d'] else ''} {r['t'] or ''}")
    conn.close()
    out = {r["h"]: {"count": r["n"], "latest": r["latest"]} for r in rows}
    for h, items in latest.items():
        out.setdefault(h, {"count": 0, "latest": None})
        out[h]["titles"] = items[:6]
    return out


def _children(nodes: list[dict], parent: str | None) -> list[dict]:
    kids = [n for n in nodes if n["parent"] == parent]
    kids.sort(key=lambda n: (TYPE_ORDER.get(n["type"], 9), n["name"]))
    return kids


def _node_html(node: dict, nodes: list[dict], posts: dict, depth: int) -> str:
    kids = _children(nodes, node["id"])
    stat = posts.get(node["id"]) or {}
    n = stat.get("count") or 0
    conf = node.get("confidence", "reported")
    eq = "".join(f'<span class="eq">{e}</span>' for e in node.get("equipment") or [])
    badge = f'<span class="cnt">{n}</span>' if n else '<span class="cnt empty">0</span>'
    titles = stat.get("titles") or []
    data = {
        "name": node["name"],
        "type": TYPE_LABEL.get(node["type"], node["type"]),
        "station": node.get("station") or "—",
        "equipment": node.get("equipment") or [],
        "evidence": node.get("evidence") or "",
        "confidence": conf,
        "count": n,
        "titles": titles,
    }
    payload = json.dumps(data, ensure_ascii=False).replace("'", "&#39;")
    sub = "".join(_node_html(k, nodes, posts, depth + 1) for k in kids)
    return (
        f'<div class="branch" style="--d:{depth}">'
        f'<div class="node {conf}" data-info=\'{payload}\'>'
        f'<span class="tag t-{node["type"]}">{TYPE_LABEL.get(node["type"], node["type"])}</span>'
        f'<span class="nm">{node["name"]}</span>'
        f'<span class="st">{node.get("station") or ""}</span>'
        f'{eq}{badge}'
        f"</div>{sub}</div>"
    )


CSS = """
:root{--navy:#0f2338;--navy2:#17324a;--gold:#c9a227;--red:#b3392f;--line:#dbe3ea;--ink:#1b2b3a}
*{box-sizing:border-box}
body{margin:0;background:#f4f7fa;color:var(--ink);
  font-family:"Microsoft YaHei","PingFang SC",-apple-system,"Segoe UI",sans-serif}
header{background:linear-gradient(120deg,var(--navy),var(--navy2));color:#fff;padding:26px 34px 22px}
header h1{margin:0 0 6px;font-size:21px;letter-spacing:.04em}
header p{margin:0;font-size:13px;color:#b9c9d6}
.wrap{display:flex;gap:20px;padding:22px 34px 40px;align-items:flex-start}
.tree{flex:1;background:#fff;border-radius:10px;padding:18px 22px;box-shadow:0 1px 3px rgba(16,42,67,.08)}
.branch{margin-left:calc(var(--d) * 26px);border-left:1px solid var(--line);padding-left:14px}
.branch:first-child{border-left:none;padding-left:0;margin-left:0}
.node{display:flex;align-items:center;gap:9px;padding:7px 10px;border-radius:6px;cursor:pointer;
  border:1px solid transparent;transition:.12s}
.node:hover{background:#eef4f9;border-color:#d7e3ee}
.node.sel{background:#e6eff7;border-color:#a9c4da}
.tag{font-size:11px;padding:2px 7px;border-radius:99px;background:#eef2f6;color:#4a6076;letter-spacing:.04em}
.t-service{background:var(--navy);color:#fff}
.t-command{background:#2c5f8a;color:#fff}
.t-brigade{background:#3f7fa8;color:#fff}
.t-battalion{background:#7ba7c4;color:#fff}
.t-wing{background:#3f7fa8;color:#fff}
.nm{font-size:14px;font-weight:600}
.st{font-size:12px;color:#7d8fa0}
.eq{font-size:11px;padding:1px 7px;border-radius:4px;background:#fbf3d9;color:#8a6d1a;border:1px solid #efe0b0}
.cnt{margin-left:auto;font-size:12px;min-width:26px;text-align:center;padding:2px 6px;border-radius:99px;
  background:#dfeaf3;color:#22506f;font-weight:600}
.cnt.empty{background:#f2f4f6;color:#9aa8b4}
.node.confirmed .nm::after{content:"✓";color:#2e8b57;font-size:11px;margin-left:6px}
aside{width:340px;position:sticky;top:22px;background:#fff;border-radius:10px;padding:18px;
  box-shadow:0 1px 3px rgba(16,42,67,.08)}
aside h2{margin:0 0 10px;font-size:15px;color:var(--navy)}
.kv{font-size:13px;line-height:1.9;color:#41586b}
.kv b{color:var(--navy);font-weight:600;display:inline-block;min-width:56px}
.note{font-size:12px;color:#8b9aa8;margin-top:12px;line-height:1.7}
.titles{margin:10px 0 0;padding:0;list-style:none}
.titles li{font-size:12px;color:#48606f;border-top:1px solid #eef2f5;padding:7px 0;line-height:1.5}
.legend{display:flex;gap:14px;font-size:12px;color:#7d8fa0;margin-top:14px;flex-wrap:wrap}
.legend i{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px}
"""

JS = """
const panel = document.getElementById('detail');
document.querySelectorAll('.node').forEach(el=>{
  el.addEventListener('click', ()=>{
    document.querySelectorAll('.node').forEach(x=>x.classList.remove('sel'));
    el.classList.add('sel');
    const d = JSON.parse(el.dataset.info);
    const eqs = (d.equipment||[]).map(e=>`<span class="eq">${e}</span>`).join(' ') || '—';
    const titles = (d.titles||[]).map(t=>`<li>${t}</li>`).join('');
    panel.innerHTML = `<h2>${d.name}</h2>
      <div class="kv"><b>层级</b>${d.type}<br>
      <b>驻地</b>${d.station}<br>
      <b>装备</b>${eqs}<br>
      <b>依据</b>${d.evidence}<br>
      <b>已采</b>${d.count} 条</div>
      ${titles ? `<ul class="titles">${titles}</ul>` : '<div class="note">该单位暂无独立采集频道，内容归在上级频道内。</div>'}`;
  });
});
"""


def render_orbat() -> str:
    cfg = _load_orbat()
    nodes = cfg["nodes"]
    posts = _unit_posts()

    roots = [n for n in nodes if n["parent"] is None]
    tree = "".join(_node_html(r, nodes, posts, 0) for r in roots)
    total = sum(1 for n in nodes)
    confirmed = sum(1 for n in nodes if n.get("confidence") == "confirmed")
    covered = sum(1 for n in nodes if (posts.get(n["id"]) or {}).get("count"))
    today = datetime.now().strftime("%Y-%m-%d")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>美陆军防空反导与空军重点单位作战序列图谱</title>
<style>{CSS}</style></head><body>
<header>
  <h1>美陆军防空反导（ADA）与空军重点单位作战序列图谱</h1>
  <p>节点共 {total} 个，其中 {confirmed} 个有一手证据支撑；{covered} 个已接入采集源。生成日期 {today}</p>
</header>
<div class="wrap">
  <div class="tree">
    {tree}
    <div class="legend">
      <span><i style="background:#2e8b57"></i>✓ 一手证据</span>
      <span><i style="background:#c9a227"></i>公开资料待确认</span>
      <span>右侧数字 = 已入库条数</span>
    </div>
  </div>
  <aside id="detail">
    <h2>点击左侧单位查看详情</h2>
    <div class="note">每个节点都能追溯到证据来源：DVIDS 官方单位页、官方频道报道原文，或公开资料。没有证据的节点会标为“待确认”，不冒充已核实。</div>
  </aside>
</div>
<script>{JS}</script>
</body></html>"""

    out = DIRS["web"] / "美陆军防空反导作战序列图谱.html"
    out.write_text(html, encoding="utf-8")
    return str(out)
