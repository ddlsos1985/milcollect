"""渲染：静态看板 + 每日简报。输出为自包含 HTML，断网可读。"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import DIRS
from .store import connect
from .taxonomy import SERVICE_ZH

SERVICE_ORDER = ["army", "navy", "airforce", "marines", "spaceforce", "coastguard"]


def _j(value, default):
    try:
        return json.loads(value) if value else default
    except Exception:
        return default


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _excerpt(text: str, limit: int = 180) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    return t[:limit] + ("…" if len(t) > limit else "")


def _opt(row, name: str) -> str:
    """老库可能没有双语列，取不到就当空。"""
    try:
        return row[name] or ""
    except Exception:
        return ""


def _media_rel(local_path: str | None) -> str | None:
    if not local_path:
        return None
    return "../" + local_path.lstrip("./").replace("\\", "/")


def build_payload(limit: int = 800) -> dict:
    conn = connect()
    rows = conn.execute(
        """
        SELECT p.*, a.handle AS account_handle, a.display_name AS account_name,
               a.account_class AS account_class
        FROM post p JOIN account a ON a.id = p.account_id
        ORDER BY COALESCE(p.published_at, p.collected_at) DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    media_rows = conn.execute("SELECT * FROM media ORDER BY post_id, ordinal").fetchall()
    media_map: dict[int, list] = {}
    for m in media_rows:
        media_map.setdefault(m["post_id"], []).append(m)

    totals = {
        "posts": conn.execute("SELECT COUNT(*) c FROM post").fetchone()["c"],
        "accounts": conn.execute("SELECT COUNT(*) c FROM account").fetchone()["c"],
        "media": conn.execute("SELECT COUNT(*) c FROM media").fetchone()["c"],
        "sources": conn.execute("SELECT COUNT(DISTINCT source_channel) c FROM post").fetchone()["c"],
    }
    conn.close()

    items = []
    for p in rows:
        services = [s for s in (p["service_hint"] or "").split(",") if s]
        tags = _j(p["tags_json"], [])
        media = []
        for m in media_map.get(p["id"], []):
            rel = _media_rel(m["local_path"])
            if rel:
                media.append({"path": rel, "type": m["media_type"], "alt": m["alt_text"] or "", "role": m["role"] or ""})
        items.append({
            "id": p["id"],
            "platform": p["platform"],
            "account": p["account_name"] or p["account_handle"] or "—",
            "handle": p["account_handle"],
            "title": p["title"] or "",
            "title_zh": _opt(p, "title_zh"),
            "text": p["text_raw"] or "",
            "text_zh": _opt(p, "text_zh"),
            "url": p["url"] or "",
            "published": p["published_at"],
            "collected": p["collected_at"],
            "tags": tags,
            "services": services,
            "service_label": " / ".join(SERVICE_ZH.get(s, s) for s in services) or "未分类",
            "author": p["author_name"] or "",
            "channel": p["source_channel"] or "",
            "type": p["post_type"],
            "media": media,
            "raw": _j(p["raw_json"], {}),
        })

    published = [i["published"] for i in items if i["published"]]
    ref = max(published) if published else None
    ref_dt = _dt(ref)
    last24 = 0
    if ref_dt:
        last24 = sum(1 for i in items if i["published"] and (_dt(i["published"]) or ref_dt) >= ref_dt - timedelta(hours=24))

    svc_count: dict[str, int] = {}
    tag_count: dict[str, int] = {}
    src_count: dict[str, int] = {}
    for i in items:
        key = i["services"][0] if i["services"] else "other"
        svc_count[key] = svc_count.get(key, 0) + 1
        for t in i["tags"]:
            tag_count[t] = tag_count.get(t, 0) + 1
        if i["channel"]:
            src_count[i["channel"]] = src_count.get(i["channel"], 0) + 1

    date_range = "—"
    if published:
        date_range = f"{min(published)[:10]} → {max(published)[:10]}"

    return {
        "generated_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M"),
        "totals": totals,
        "last24": last24,
        "date_range": date_range,
        "ref_time": ref,
        "items": items,
        "svc_count": svc_count,
        "tag_count": dict(sorted(tag_count.items(), key=lambda x: -x[1])),
        "src_count": dict(sorted(src_count.items(), key=lambda x: -x[1])),
    }


DASHBOARD_CSS = """
:root{--ink:#14181d;--muted:#66707b;--line:#e2ddd0;--paper:#fcfbf6;--bg:#efede5;
--navy:#173a5e;--amber:#a45a08;--teal:#0d6b63;--red:#a32b22}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font-family:"Source Han Sans SC","Noto Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
font-size:14.5px;line-height:1.7}
a{color:var(--navy);text-decoration:none}
a:hover{text-decoration:underline}
.top{background:linear-gradient(120deg,#122c47,#1b466f);color:#f7f5ef;padding:22px 0}
.top .wrap{display:flex;align-items:flex-end;justify-content:space-between;gap:18px;flex-wrap:wrap}
.brand{font-family:"Source Han Serif SC","Noto Serif SC","Songti SC",serif;font-size:26px;font-weight:700;letter-spacing:.02em}
.brand span{font-family:inherit;font-size:12px;font-weight:400;letter-spacing:.18em;color:#c9b98f;
border:1px solid rgba(255,255,255,.25);border-radius:999px;padding:3px 10px;margin-left:10px;vertical-align:middle}
.top .meta{font-size:12.5px;color:#cfdae3;text-align:right}
.top .meta a{color:#e8d9b5;border-bottom:1px solid rgba(232,217,181,.35);text-decoration:none;margin-left:12px;font-size:12px}
.top .meta a:hover{border-bottom-color:#e8d9b5}
.wrap{max-width:1380px;margin:0 auto;padding:0 26px}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:14px;margin:22px 0 16px}
.kpi{background:var(--paper);border:1px solid var(--line);border-radius:6px;padding:14px 16px}
.kpi .k{font-size:11.5px;letter-spacing:.12em;color:var(--muted);text-transform:uppercase}
.kpi .v{font-family:"Source Han Serif SC","Noto Serif SC",serif;font-size:28px;color:var(--navy);line-height:1.2;margin-top:2px}
.kpi .d{font-size:12px;color:var(--muted)}
.split{display:grid;grid-template-columns:minmax(0,1fr) 292px;gap:20px;align-items:start}
.toolbar{position:sticky;top:0;z-index:20;background:rgba(239,237,229,.94);backdrop-filter:blur(6px);
border:1px solid var(--line);border-radius:6px;padding:10px;display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.toolbar input,.toolbar select{font:inherit;font-size:13px;padding:7px 10px;border:1px solid var(--line);
border-radius:4px;background:#fff;color:var(--ink);outline:none}
.toolbar input{flex:1;min-width:160px}
.toolbar input:focus,.toolbar select:focus{border-color:var(--navy)}
#count{font-size:12.5px;color:var(--muted);margin-left:auto;white-space:nowrap}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:16px}
.card{background:var(--paper);border:1px solid var(--line);border-radius:6px;overflow:hidden;cursor:pointer;
display:flex;flex-direction:column;transition:box-shadow .18s ease,transform .18s ease}
.card:hover{box-shadow:0 8px 24px rgba(20,34,50,.12);transform:translateY(-2px)}
.thumb{height:176px;background:#dfe6ec center/cover no-repeat;position:relative;flex:none}
.thumb.empty{background:linear-gradient(135deg,#e7edf2,#d5dee6)}
.thumb .plat{position:absolute;left:10px;top:10px;background:rgba(18,44,71,.86);color:#fff;
font-size:11px;letter-spacing:.08em;padding:3px 8px;border-radius:3px;text-transform:uppercase}
.thumb .ph{position:absolute;right:10px;bottom:8px;font-size:11px;color:#5a6875}
.body{padding:13px 15px 12px;display:flex;flex-direction:column;gap:7px;flex:1}
.chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{font-size:11px;padding:1px 7px;border-radius:3px;background:#e9e5d8;color:#414b56}
.chip.svc{background:#e3eef4;color:#1b4a6b}
.chip.tag{background:#f6ead6;color:#8a4a05}
.chip.plat{background:#122c47;color:#fff;letter-spacing:.08em;text-transform:uppercase}
.chip.vid{background:#c0392b;color:#fff}
.langbtn{font:inherit;font-size:12.5px;padding:7px 12px;border:1px solid #c6d2dc;background:#fff;
  color:#122c47;border-radius:6px;cursor:pointer}
.langbtn:hover{background:#eef4f8}
.card .alt{font-size:12px;color:#7c8b99;line-height:1.5;margin:2px 0 0}
.mbody .txt.alt,.m-body .txt.alt{color:#7c8b99;font-size:13px;border-top:1px dashed #dfe6ec;padding-top:8px}
.thumb .vbadge{position:absolute;right:10px;top:10px;background:#c0392b;color:#fff;font-size:11px;
  padding:3px 9px;border-radius:99px;letter-spacing:.04em;box-shadow:0 1px 4px rgba(0,0,0,.25)}
.mbody video,.m-body video{width:100%;max-height:420px;border-radius:6px;margin:8px 0;background:#000}
.card.noimg .body{padding:18px 16px 14px;border-left:3px solid var(--navy)}
.card h3{font-size:15.5px;line-height:1.45;margin:0;font-family:"Source Han Serif SC","Noto Serif SC",serif;font-weight:600}
.card p{margin:0;font-size:12.8px;color:#4d5864;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.foot{margin-top:auto;padding-top:8px;border-top:1px dashed #e6e1d4;display:flex;justify-content:space-between;
gap:8px;font-size:11.5px;color:var(--muted)}
.side{position:sticky;top:0;display:flex;flex-direction:column;gap:14px}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:6px;padding:14px 15px}
.panel h4{margin:0 0 9px;font-size:12px;letter-spacing:.14em;color:var(--muted);text-transform:uppercase;font-family:inherit}
.panel .row{display:flex;justify-content:space-between;gap:10px;font-size:12.6px;padding:3px 0;border-bottom:1px dashed #ece7da}
.panel .row:last-child{border-bottom:0}
.panel .row b{font-weight:600;color:var(--navy)}
.note{font-size:12.2px;color:#5b6571;line-height:1.75}
.note code{background:#eee9dc;padding:0 4px;border-radius:3px;font-size:11.5px}
.empty{grid-column:1/-1;text-align:center;color:var(--muted);padding:60px 0;background:var(--paper);border:1px dashed var(--line);border-radius:6px}
.overlay{position:fixed;inset:0;background:rgba(14,22,30,.55);display:none;z-index:80;padding:34px 16px;overflow:auto}
.overlay.on{display:block}
.modal{background:var(--paper);max-width:880px;margin:0 auto;border-radius:8px;overflow:hidden;box-shadow:0 24px 70px rgba(0,0,0,.35)}
.modal .mhead{background:#122c47;color:#fff;padding:18px 22px;display:flex;justify-content:space-between;gap:14px}
.modal .mhead h2{font-family:"Source Han Serif SC","Noto Serif SC",serif;font-size:19px;margin:0;line-height:1.5}
.modal .mhead .sub{font-size:12px;color:#c9d6e0;margin-top:4px}
.close{background:transparent;border:1px solid rgba(255,255,255,.35);color:#fff;border-radius:4px;
padding:2px 9px;cursor:pointer;font-size:16px;line-height:1.4;height:30px}
.mbody{padding:20px 22px 26px}
.mbody .metatable{width:100%;border-collapse:collapse;font-size:12.5px;margin-bottom:14px}
.mbody .metatable td{padding:5px 8px;border-bottom:1px solid #ece7da;vertical-align:top}
.mbody .metatable td:first-child{color:var(--muted);width:88px;white-space:nowrap}
.mbody img{max-width:100%;border-radius:4px;margin:6px 0;display:block}
.mbody .txt{white-space:pre-wrap;font-size:14px;color:#26313d;background:#f7f5ee;border-left:3px solid var(--amber);
padding:12px 14px;border-radius:0 4px 4px 0;max-height:300px;overflow:auto}
.mbody details{margin-top:14px}
.mbody summary{cursor:pointer;font-size:12.5px;color:var(--navy)}
.mbody pre{background:#1d2530;color:#dbe4ec;padding:12px;border-radius:4px;overflow:auto;font-size:11.5px;max-height:260px}
.btn{display:inline-block;background:var(--navy);color:#fff;padding:7px 13px;border-radius:4px;font-size:12.5px;margin-top:4px}
.btn:hover{text-decoration:none;background:#1f4a76}
footer{max-width:1380px;margin:34px auto 0;padding:18px 26px 40px;color:var(--muted);font-size:12px;border-top:1px solid var(--line)}
@media(max-width:1100px){.split{grid-template-columns:1fr}.side{position:static;flex-direction:row;flex-wrap:wrap}.side .panel{flex:1;min-width:240px}}
@media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}.brand{font-size:21px}}
"""

DASHBOARD_JS = r"""
const DATA = JSON.parse(document.getElementById('data').textContent);
const ITEMS = DATA.items;
const $ = s => document.querySelector(s);
const esc = s => (s||'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = s => { if(!s) return '—'; const d = new Date(s); if(isNaN(d)) return s;
  return d.toLocaleString('zh-CN',{hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}); };
const svcName = {army:'陆军',navy:'海军',airforce:'空军',marines:'海军陆战队',spaceforce:'太空军',coastguard:'海岸警卫队',other:'未分类'};
let LANG = localStorage.getItem('bcLang') || 'both';
const LANG_LABEL = {both:'双语', zh:'中文', en:'英文'};

function card(it){
  const img = it.media.find(m=>m.type!=='video');
  const hasImg = !!img;
  const hasVideo = it.media.some(m=>m.type==='video');
  const chips = (hasImg ? '' : `<span class="chip plat">${esc(it.platform)}</span>`)
    + (hasVideo && !hasImg ? `<span class="chip vid">▶ 视频</span>` : '')
    + it.services.map(s=>`<span class="chip svc">${esc(svcName[s]||s)}</span>`).join('')
    + it.tags.slice(0,2).map(t=>`<span class="chip tag">${esc(t)}</span>`).join('');
  const tEn = it.title || (it.text||'').slice(0,60) || '（无标题）';
  const tZh = it.title_zh || '';
  const bEn = it.text || '', bZh = it.text_zh || '';
  let head, body, alt = '';
  if(LANG==='zh'){ head = tZh || tEn; body = bZh || bEn; }
  else if(LANG==='en'){ head = tEn; body = bEn; }
  else {
    head = tZh || tEn;
    body = bZh || bEn;
    if(tZh && tZh !== tEn) alt = `<div class="alt">${esc(tEn)}</div>`;
  }
  const vbadge = hasVideo ? '<span class="vbadge">▶ 视频</span>' : '';
  const thumb = hasImg
    ? `<div class="thumb" style="background-image:url('${esc(img.path)}')">${vbadge}<span class="plat">${esc(it.platform)}</span></div>`
    : '';
  return `<article class="card ${hasImg?'':'noimg'}" data-id="${it.id}">
    ${thumb}
    <div class="body">
      <div class="chips">${chips}</div>
      <h3>${esc(head)}</h3>
      ${alt}
      <p>${esc(body)}</p>
      <div class="foot"><span>${esc(it.account)}</span><span>${fmt(it.published)}</span></div>
    </div>
  </article>`;
}

function apply(){
  const q = $('#q').value.trim().toLowerCase();
  const svc = $('#svc').value, tag = $('#tag').value, src = $('#src').value, sort = $('#sort').value;
  let rows = ITEMS.filter(it=>{
    if(svc && !(it.services.includes(svc) || (svc==='other' && it.services.length===0))) return false;
    if(tag && !it.tags.includes(tag)) return false;
    if(src && it.channel!==src) return false;
    if(q){
      const blob = [it.title,it.text,it.account,it.author,it.channel,(it.tags||[]).join(' ')].join(' ').toLowerCase();
      if(!blob.includes(q)) return false;
    }
    return true;
  });
  rows.sort((a,b)=>{
    const ta = a.published?Date.parse(a.published):0, tb = b.published?Date.parse(b.published):0;
    return sort==='asc' ? ta-tb : tb-ta;
  });
  $('#count').textContent = `显示 ${rows.length} / ${ITEMS.length} 条`;
  $('#list').innerHTML = rows.length ? rows.map(card).join('') : '<div class="empty">没有匹配的记录。调整筛选条件试试。</div>';
}

function openModal(id){
  const it = ITEMS.find(x=>String(x.id)===String(id)); if(!it) return;
  $('#m-title').textContent = (LANG === 'en')
    ? (it.title || '（无标题）')
    : (it.title_zh || it.title || '（无标题）');
  $('#m-sub').textContent = `${it.platform.toUpperCase()} · ${it.account} · ${fmt(it.published)}`;
  const vids = it.media.filter(m=>m.type==='video')
    .map(m=>`<video controls preload="metadata" src="${esc(m.path)}"></video>`).join('');
  const media = it.media.filter(m=>m.type!=='video')
    .map(m=>`<img src="${esc(m.path)}" alt="${esc(m.alt)}">`).join('');
  const raw = esc(JSON.stringify(it.raw||{}, null, 2));
  $('#m-body').innerHTML = `
    <table class="metatable">
      <tr><td>账号</td><td>${esc(it.account)} ${it.handle?'('+esc(it.handle)+')':''}</td></tr>
      <tr><td>发布时间</td><td>${fmt(it.published)}</td></tr>
      <tr><td>采集时间</td><td>${fmt(it.collected)}</td></tr>
      <tr><td>采集通路</td><td>${esc(it.channel)}</td></tr>
      <tr><td>作者/来源</td><td>${esc(it.author||'—')}</td></tr>
      <tr><td>分类</td><td>${esc(it.service_label)} · ${esc((it.tags||[]).join('、')||'—')}</td></tr>
      <tr><td>原贴</td><td><a href="${esc(it.url)}" target="_blank" rel="noreferrer">${esc(it.url)}</a></td></tr>
    </table>
    ${vids}
    ${media}
    <div class="txt">${esc(it.text_zh || it.text || '（无正文）')}</div>
    ${it.text_zh && it.text ? `<div class="txt alt">${esc(it.text)}</div>` : ''}
    <details><summary>原始数据（采集时点）</summary><pre>${raw}</pre></details>
    <a class="btn" href="${esc(it.url)}" target="_blank" rel="noreferrer">打开原贴</a>`;
  $('#overlay').classList.add('on');
}

document.addEventListener('click', e=>{
  const c = e.target.closest('.card'); if(c) openModal(c.dataset.id);
  if(e.target.id==='overlay' || e.target.classList.contains('close')) $('#overlay').classList.remove('on');
});
document.addEventListener('keydown', e=>{ if(e.key==='Escape') $('#overlay').classList.remove('on'); });
['q','svc','tag','src','sort'].forEach(id=>document.getElementById(id).addEventListener('input', apply));
const _lb = document.getElementById('langbtn');
if(_lb){
  _lb.textContent = LANG_LABEL[LANG] || '双语';
  _lb.addEventListener('click', ()=>{
    const order = ['both','zh','en'];
    LANG = order[(order.indexOf(LANG) + 1) % order.length];
    localStorage.setItem('bcLang', LANG);
    _lb.textContent = LANG_LABEL[LANG];
    apply();
  });
}
apply();
"""

DASHBOARD_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>美军信息看板 · MVP 闭环</title>
<style>__CSS__</style></head>
<body>
<header class="top"><div class="wrap">
  <div class="brand">美军信息跟踪 · 看板<span>MVP 闭环</span></div>
  <div class="meta">生成于 __GENERATED__<br>数据窗口 __RANGE__ · 参考时点 __REF__<br>
    <a href="../reports/美军信息日报-__DATE__.html">当日日报</a><a href="../reports/美陆军防空反导态势周报-__DATE__.html">态势周报</a><a href="美陆军防空反导作战序列图谱.html">作战序列图谱</a><a href="../美军社交媒体信息跟踪系统建设方案.html">建设方案</a>
  </div>
</div></header>
<div class="wrap">
  <section class="kpis">
    <div class="kpi"><div class="k">帖子总数</div><div class="v">__N_POSTS__</div><div class="d">已入库去重</div></div>
    <div class="kpi"><div class="k">账号</div><div class="v">__N_ACCOUNTS__</div><div class="d">官方影像 + 国防媒体</div></div>
    <div class="kpi"><div class="k">媒体文件</div><div class="v">__N_MEDIA__</div><div class="d">内容寻址存储</div></div>
    <div class="kpi"><div class="k">采集通路</div><div class="v">__N_SOURCES__</div><div class="d">可追溯来源</div></div>
    <div class="kpi"><div class="k">近 24 小时</div><div class="v">__N_24H__</div><div class="d">相对最新发布时间</div></div>
  </section>
  <div class="split">
    <div class="maincol">
      <div class="toolbar">
        <input id="q" placeholder="搜索标题、正文、账号、作者…">
        <select id="svc">__SVC_OPTIONS__</select>
        <select id="tag">__TAG_OPTIONS__</select>
        <select id="src">__SRC_OPTIONS__</select>
        <select id="sort"><option value="desc">最新在前</option><option value="asc">最早在前</option></select>
        <button id="langbtn" type="button" class="langbtn">双语</button>
        <span id="count"></span>
      </div>
      <div id="list" class="grid"></div>
    </div>
    <aside class="side">
      <div class="panel"><h4>数据源</h4>__SRC_ROWS__</div>
      <div class="panel"><h4>标签分布</h4>__TAG_ROWS__</div>
      <div class="panel"><h4>说明</h4>
        <div class="note">
          本页由 <code>milcollect</code> 自动生成：采集 → 规范化 → 打包 → 入库 → 渲染。<br>
          当前真实通路：DVIDS 官方 RSS（影像/通稿）+ 国防媒体 RSS。<br>
          镜像通路：RSSHub（YouTube）、FxTwitter（X 单帖）、图片代理（缩略图）。<br>
          Truth Social 与 YouTube 官方适配器已就绪，需在境外节点运行。<br>
          每条记录保留原始 JSON 与采集通路，可追溯到抓取时点。
        </div>
      </div>
    </aside>
  </div>
</div>
<footer>数据仅用于研究性存档；图片版权归原发布方所有。生成器 milcollect v0.1.0。</footer>
<div class="overlay" id="overlay"><div class="modal">
  <div class="mhead"><div><h2 id="m-title"></h2><div class="sub" id="m-sub"></div></div><button class="close">×</button></div>
  <div class="mbody" id="m-body"></div>
</div></div>
<script id="data" type="application/json">__DATA__</script>
<script>__JS__</script>
</body></html>"""

REPORT_CSS = """
:root{--ink:#14181d;--muted:#66707b;--line:#e2ddd0;--paper:#fcfbf6;--bg:#efede5;--navy:#173a5e;--amber:#a45a08}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:"Source Han Sans SC","Noto Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:14.5px;line-height:1.75}
.page{max-width:980px;margin:0 auto;background:var(--paper);border:1px solid var(--line);padding:44px 54px 50px;margin-top:28px;margin-bottom:36px}
.kicker{font-size:11.5px;letter-spacing:.26em;color:var(--amber);text-transform:uppercase}
h1{font-family:"Source Han Serif SC","Noto Serif SC",serif;font-size:33px;margin:8px 0 6px;color:var(--navy)}
.sub{color:var(--muted);font-size:13px;border-bottom:2px solid var(--navy);padding-bottom:14px;margin-bottom:22px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0 26px}
.kpi{border:1px solid var(--line);padding:10px 12px;border-radius:4px;background:#fff}
.kpi .k{font-size:11px;color:var(--muted);letter-spacing:.1em}
.kpi .v{font-family:"Source Han Serif SC","Noto Serif SC",serif;font-size:23px;color:var(--navy)}
h2{font-size:19px;color:var(--navy);border-left:4px solid var(--amber);padding-left:10px;margin:30px 0 12px}
.item{display:grid;grid-template-columns:150px minmax(0,1fr);gap:14px;padding:13px 0;border-bottom:1px dashed #e6e1d4}
.item img{width:150px;height:96px;object-fit:cover;border-radius:4px;background:#dfe6ec}
.item .noimg{width:150px;height:96px;border-radius:4px;background:linear-gradient(135deg,#e7edf2,#d5dee6)}
.item h3{margin:0 0 3px;font-size:15px;line-height:1.5;font-family:"Source Han Serif SC","Noto Serif SC",serif}
.item .meta{font-size:11.5px;color:var(--muted);margin-bottom:4px}
.item p{margin:0;font-size:12.8px;color:#4d5864}
.item a{color:var(--navy);text-decoration:none}
footer{margin-top:30px;padding-top:14px;border-top:1px solid var(--line);font-size:11.5px;color:var(--muted)}
@media print{body{background:#fff}.page{border:0;margin:0;padding:18mm}}
@media(max-width:700px){.page{padding:22px 18px}.kpis{grid-template-columns:repeat(2,1fr)}.item{grid-template-columns:1fr}.item img,.item .noimg{width:100%;height:170px}}
"""


def _options(values: list[tuple[str, str]]) -> str:
    return "".join(f'<option value="{html.escape(v)}">{html.escape(label)}</option>' for v, label in values)


def _rows(counts: dict, key_prefix: str = "") -> str:
    if not counts:
        return '<div class="row"><span>暂无</span><b>0</b></div>'
    return "".join(f'<div class="row"><span>{html.escape(str(k))}</span><b>{v}</b></div>' for k, v in counts.items())


def render_dashboard(payload: dict) -> Path:
    DIRS["web"].mkdir(parents=True, exist_ok=True)
    svc_values = [("", "全部军种")] + [(s, SERVICE_ZH.get(s, s)) for s in SERVICE_ORDER] + [("other", "未分类")]
    tag_values = [("", "全部标签")] + [(t, t) for t in payload["tag_count"].keys()]
    src_values = [("", "全部通路")] + [(s, s) for s in payload["src_count"].keys()]

    ref = payload["ref_time"]
    ref_label = ref.replace("T", " ").replace("Z", " UTC") if ref else "—"
    ref_dt = _dt(ref)
    date_label = ref_dt.astimezone().strftime("%Y-%m-%d") if ref_dt else "—"
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    out = (DASHBOARD_HTML
           .replace("__CSS__", DASHBOARD_CSS)
           .replace("__JS__", DASHBOARD_JS)
           .replace("__GENERATED__", payload["generated_at"])
           .replace("__RANGE__", payload["date_range"])
           .replace("__REF__", ref_label)
           .replace("__DATE__", date_label)
           .replace("__N_POSTS__", str(payload["totals"]["posts"]))
           .replace("__N_ACCOUNTS__", str(payload["totals"]["accounts"]))
           .replace("__N_MEDIA__", str(payload["totals"]["media"]))
           .replace("__N_SOURCES__", str(payload["totals"]["sources"]))
           .replace("__N_24H__", str(payload["last24"]))
           .replace("__SVC_OPTIONS__", _options(svc_values))
           .replace("__TAG_OPTIONS__", _options(tag_values))
           .replace("__SRC_OPTIONS__", _options(src_values))
           .replace("__SRC_ROWS__", _rows(payload["src_count"]))
           .replace("__TAG_ROWS__", _rows(dict(list(payload["tag_count"].items())[:10])))
           .replace("__DATA__", data_json))
    path = DIRS["web"] / "美军信息看板.html"
    path.write_text(out, encoding="utf-8")
    print(f"[render] 看板 -> {path}")
    return path


def render_report(payload: dict) -> Path:
    DIRS["reports"].mkdir(parents=True, exist_ok=True)
    items = payload["items"]
    ref = payload["ref_time"]
    ref_dt = _dt(ref)
    window = [i for i in items if i["published"] and ref_dt and (_dt(i["published"]) or ref_dt) >= ref_dt - timedelta(hours=48)]
    window = window[:48]
    if not window:
        window = items[:24]

    groups: dict[str, list] = {}
    for it in window:
        key = it["services"][0] if it["services"] else "other"
        groups.setdefault(key, []).append(it)

    sections = []
    for key in SERVICE_ORDER + ["other"]:
        rows = groups.get(key) or []
        if not rows:
            continue
        cards = []
        for it in rows:
            title = it["title"] or _excerpt(it["text"], 70)
            img = (f'<img src="{html.escape(it["media"][0]["path"])}" alt="">' if it["media"]
                   else '<div class="noimg"></div>')
            cards.append(f"""
      <div class="item">{img}
        <div>
          <h3><a href="{html.escape(it['url'])}" target="_blank" rel="noreferrer">{html.escape(title)}</a></h3>
          <div class="meta">{html.escape(it['account'])} · {html.escape(it['platform'].upper())} · {html.escape((it['published'] or '')[:16].replace('T',' '))} UTC
            · {html.escape('、'.join(it['tags']))}</div>
          <p>{html.escape(_excerpt(it['text'], 200))}</p>
        </div>
      </div>""")
        sections.append(f"<h2>{SERVICE_ZH.get(key, '未分类')}<span style='font-size:12px;color:#66707b;font-weight:400'> · {len(rows)} 条</span></h2>" + "".join(cards))

    date_label = "—"
    if ref_dt:
        date_label = ref_dt.astimezone().strftime("%Y-%m-%d")

    out = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>美军信息日报 {date_label}</title><style>{REPORT_CSS}</style></head>
<body><div class="page">
  <div class="kicker">US Military Social Media Monitor</div>
  <h1>美军信息日报</h1>
  <div class="sub">数据日期 {date_label} · 生成于 {payload['generated_at']} · 数据窗口 {payload['date_range']}</div>
  <div class="kpis">
    <div class="kpi"><div class="k">本期条目</div><div class="v">{len(window)}</div></div>
    <div class="kpi"><div class="k">累计入库</div><div class="v">{payload['totals']['posts']}</div></div>
    <div class="kpi"><div class="k">账号</div><div class="v">{payload['totals']['accounts']}</div></div>
    <div class="kpi"><div class="k">媒体</div><div class="v">{payload['totals']['media']}</div></div>
  </div>
  {''.join(sections) or '<p>本期无新增内容。</p>'}
  <footer>
    采集通路：{'；'.join(f'{k}（{v}）' for k, v in payload['src_count'].items())}<br>
    本报告由 milcollect 自动生成，仅用于研究性存档；原文与图片版权归原发布方所有。
  </footer>
</div></body></html>"""
    path = DIRS["reports"] / f"美军信息日报-{date_label}.html"
    path.write_text(out, encoding="utf-8")
    print(f"[render] 日报 -> {path}")
    return path


def render_all() -> tuple[Path, Path]:
    payload = build_payload()
    return render_dashboard(payload), render_report(payload)
