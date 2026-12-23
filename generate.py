#!/usr/bin/env python3
"""GitHub 明星榜静态站生成器。

抓取 GitHub Trending 日/周/月榜 + 新星潜力榜 + 热门 Skill 榜（GitHub Search API），
生成 data.json 和自包含 index.html（内嵌 CSS/JS，无外部 CDN）。
仅用 Python 标准库，可在 GitHub Actions 里直接跑。
"""
import html
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "github-stars-site/1.0 (+https://github.com/trending)"}
CST = timezone(timedelta(hours=8))


def fetch(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def clean(s):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse_trending(page):
    repos = []
    for block in re.split(r'<article class="Box-row">', page)[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="/([^"/]+/[^"/]+)"', block)
        if not m:
            continue
        full = m.group(1)
        desc_m = re.search(r'<p class="col-9[^"]*"[^>]*>(.*?)</p>', block, re.S)
        lang_m = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
        stars_m = re.search(r'href="/' + re.escape(full) + r'/stargazers"[^>]*>(.*?)</a>', block, re.S)
        forks_m = re.search(r'href="/' + re.escape(full) + r'/forks"[^>]*>(.*?)</a>', block, re.S)
        period_m = re.search(r'([\d,]+)\s+stars?\s+(today|this week|this month)', block)
        def num(x):
            return int(clean(x).replace(",", "")) if x and clean(x).replace(",", "").isdigit() else 0
        repos.append({
            "full_name": full,
            "url": f"https://github.com/{full}",
            "description": clean(desc_m.group(1)) if desc_m else "",
            "language": clean(lang_m.group(1)) if lang_m else "",
            "stars": num(stars_m.group(1)) if stars_m else 0,
            "forks": num(forks_m.group(1)) if forks_m else 0,
            "period_stars": int(period_m.group(1).replace(",", "")) if period_m else 0,
        })
    return repos


def fetch_trending(since):
    try:
        return parse_trending(fetch(f"https://github.com/trending?since={since}"))
    except Exception as e:
        print(f"[warn] trending {since} failed: {e}", file=sys.stderr)
        return []


def fetch_skills(trending_all):
    """热门 Skill：Search API 为主，trending 里的 skill 仓库补位。"""
    found = {}
    for q in ["agent skills", "claude code skills", "codex skills"]:
        try:
            url = ("https://api.github.com/search/repositories?q="
                   + urllib.request.quote(q + " in:name,description")
                   + "&sort=stars&order=desc&per_page=20")
            data = json.loads(fetch(url, {"Accept": "application/vnd.github+json"}))
            for it in data.get("items", []):
                if "skill" not in (it["full_name"] + " " + (it.get("description") or "")).lower():
                    continue
                found[it["full_name"]] = {
                    "full_name": it["full_name"],
                    "url": it["html_url"],
                    "description": it.get("description") or "",
                    "language": it.get("language") or "",
                    "stars": it.get("stargazers_count", 0),
                    "forks": it.get("forks_count", 0),
                    "period_stars": 0,
                }
        except Exception as e:
            print(f"[warn] skill search '{q}' failed (rate limit?): {e}", file=sys.stderr)
    for r in trending_all:
        if "skill" in (r["full_name"] + " " + r["description"]).lower():
            if r["full_name"] in found:
                found[r["full_name"]]["period_stars"] = r["period_stars"]
            else:
                found[r["full_name"]] = dict(r)
    skills = sorted(found.values(), key=lambda x: -x["stars"])[:25]
    for s in skills:
        s["install"] = extract_install(s["full_name"])
    return skills


POTENTIAL_EXCLUDE = re.compile(
    r"(awesome|roadmap|cheat[-_ ]?sheet|interview|curated collection|"
    r"prompt collection|skills collection|agent skills|claude code skills|"
    r"unofficial[^.]{0,40}fork|fork concept|fairplay|permasign|delisted apps|3ufpsync|"
    r"卡网|发卡站)",
    re.I,
)


def fetch_potential(limit=20):
    """新星潜力榜：30 天内新建、还没爆但涨势异常强的仓库。

    与 Trending 的区别：Trending 看已经火的；这里用星数分段查询把上限压住
    （7 天内 ≤2500 星、14 天内 ≤5000 星、30 天内 ≤8000 星），只找刚冒头的。
    评分 = 日均涨星速度（平滑后）+ Fork 转化率 + 新鲜度/活跃度 + 完整度。
    反刷星：实测发现有机器人农场批量生成 <1 天、星数雷同（约 513）、
    Fork 率约 16%、无语言、描述写 Unofficial fork 的仓库，逐条过滤。
    """
    now = datetime.now(timezone.utc)

    def day(days_ago):
        return (now - timedelta(days=days_ago)).date().isoformat()

    queries = [
        f"created:>={day(7)} stars:50..2500 fork:false archived:false pushed:>={day(7)}",
        f"created:{day(14)}..{day(8)} stars:100..5000 fork:false archived:false pushed:>={day(7)}",
        f"created:{day(30)}..{day(15)} stars:300..8000 fork:false archived:false pushed:>={day(10)}",
    ]
    found = {}
    for q in queries:
        try:
            url = ("https://api.github.com/search/repositories?q="
                   + urllib.request.quote(q)
                   + "&sort=stars&order=desc&per_page=100")
            data = json.loads(fetch(url, {"Accept": "application/vnd.github+json"}))
            for it in data.get("items", []):
                found[it["full_name"]] = it
        except Exception as e:
            print(f"[warn] potential search failed: {e}", file=sys.stderr)
    star_counts = Counter(it["stargazers_count"] for it in found.values())
    rows = []
    for it in found.values():
        desc = (it.get("description") or "").strip()
        if len(desc) < 12 or not it.get("language"):
            continue
        if POTENTIAL_EXCLUDE.search(it["full_name"] + " " + desc):
            continue
        created = datetime.fromisoformat(it["created_at"].replace("Z", "+00:00"))
        pushed = datetime.fromisoformat(it["pushed_at"].replace("Z", "+00:00"))
        age = max((now - created).total_seconds() / 86400, 0.1)
        if age < 1 or (age < 3 and star_counts[it["stargazers_count"]] >= 4):
            continue
        push_age = max((now - pushed).total_seconds() / 86400, 0)
        stars, forks = it["stargazers_count"], it["forks_count"]
        velocity = stars / (age + 2)  # 平滑，避免几小时的新仓靠噪声登顶
        fork_ratio = forks / stars if stars else 0
        if fork_ratio > 0.35:
            continue  # Fork 率过高更像镜像/刷量，不当潜力信号
        completeness = sum([
            2 if it.get("topics") else 0,
            2 if it.get("license") else 0,
            2 if it.get("homepage") else 0,
            2 if len(desc) >= 40 else 0,
            2,  # language 已在上面作为硬门槛
        ]) / 2
        score = (
            min(50, 50 * math.log10(velocity + 1) / math.log10(301))
            + min(10, 10 * math.log10(stars + 1) / math.log10(5001))
            + min(15, fork_ratio / 0.12 * 15)
            + 10 * max(0, 1 - age / 30)
            + 5 * max(0, 1 - push_age / 10)
            + completeness
        )
        rows.append({
            "full_name": it["full_name"],
            "url": it["html_url"],
            "description": desc,
            "language": it.get("language") or "",
            "stars": stars,
            "forks": forks,
            "period_stars": round(stars / age),  # 本榜右侧大数字 = 日均涨星
            "age_days": round(age, 1),
            "stars_per_day": round(stars / age),
            "fork_ratio_pct": round(fork_ratio * 100, 1),
            "pushed_days_ago": round(push_age, 1),
            "potential_score": round(min(score, 100), 1),
            "created_at": it["created_at"],
            "topics": it.get("topics") or [],
            "license": (it.get("license") or {}).get("spdx_id") or "",
        })
    rows.sort(key=lambda x: -x["potential_score"])
    return rows[:limit]


INSTALL_HINTS = ("npx skills add", "/plugin", "marketplace add", "git clone",
                 "pip install", "npm install", "uvx", "skills add")


def extract_install(full_name):
    """从 README 提取安装命令；提取不到返回空串（页面标注看仓库说明）。"""
    readme = ""
    for name in ("README.md", "readme.md", "README.rst", "README"):
        try:
            readme = fetch(f"https://raw.githubusercontent.com/{full_name}/HEAD/{name}", timeout=20)
            break
        except Exception:
            continue
    if not readme:
        return ""
    cmds = []
    for block in re.findall(r"```[^\n]*\n(.*?)```", readme, re.S):
        for line in block.splitlines():
            line = line.strip().lstrip("$ ").strip()
            if any(h in line.lower() for h in INSTALL_HINTS) and len(line) < 200:
                if line not in cmds:
                    cmds.append(line)
        if cmds:
            break
    return "\n".join(cmds[:3])


def load_summaries():
    path = os.path.join(BASE, "summaries.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def translate_zh(text):
    """免费翻译兜底（新仓库无中文缓存时用），失败返回空串。"""
    if not text or re.search(r"[一-鿿]", text):
        return text
    q = urllib.request.quote(text[:450])
    urls = [
        f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-CN&dt=t&q={q}",
        f"https://api.mymemory.translated.net/get?q={q}&langpair=en|zh-CN",
    ]
    for url in urls:
        try:
            data = json.loads(fetch(url, {"User-Agent": "Mozilla/5.0"}, timeout=15))
            if isinstance(data, list):
                out = "".join(s[0] for s in data[0] if s and s[0])
            else:
                out = (data.get("responseData") or {}).get("translatedText", "")
            if out and re.search(r"[一-鿿]", out):
                return out.strip()
        except Exception as e:
            print(f"[warn] translate failed: {e}", file=sys.stderr)
    return ""


def intro(r, board_label):
    """中文详细介绍：优先用 AI 写的缓存，没有则用中文描述+真实元数据拼。"""
    if r.get("potential_score") is not None:
        base = list(r.get("intro_zh") or [])
        if not base:
            desc = r.get("zh_desc") or r["description"]
            if desc:
                base.append(f"是什么：{desc}")
            base.append(f"元数据：主要语言 {r['language']}，总星数 {r['stars']:,}，Fork {r['forks']:,}。")
        base.append(
            f"潜力信号：建仓仅 {r['age_days']} 天，日均涨星约 +{r['stars_per_day']:,}，"
            f"Fork 率 {r['fork_ratio_pct']}%，最近更新在 {r['pushed_days_ago']} 天前，"
            f"潜力分 {r['potential_score']}。"
        )
        warn = "注意：新仓的功能声明未经本站验证，先看 README、Release 与 Issue 再决定是否采用"
        if r["fork_ratio_pct"] >= 20:
            warn += "；Fork 率异常高，也要留意刷量可能"
        base.append(warn + "。")
        return base
    if r.get("intro_zh"):
        return r["intro_zh"]
    parts = []
    desc = r.get("zh_desc") or r["description"]
    if desc:
        parts.append(f"是什么：{desc}")
    meta = []
    if r["language"]:
        meta.append(f"主要语言 {r['language']}")
    meta.append(f"总星数 {r['stars']:,}")
    if r.get("forks"):
        meta.append(f"Fork {r['forks']:,}")
    parts.append("元数据：" + "，".join(meta) + "。")
    if r.get("period_stars"):
        parts.append(f"为什么火：{board_label}涨星 +{r['period_stars']:,}，登上 GitHub Trending。")
    return parts


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GitHub 明星榜 · 日/周/月榜、新星潜力与热门 Skill</title>
<meta name="description" content="每小时自动更新的 GitHub 明星榜：日榜、新星潜力榜（30天内刚发布、涨势强的新仓）、周榜、月榜、热门 Skill，中文简介与安装方式。">
<style>
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#0a0e14;color:#f2ead9}
header{padding:28px 16px 4px;max-width:880px;margin:auto}
.kicker{color:#c9bfa5;font-size:14px}
h1{margin:6px 0;font-size:40px;letter-spacing:1px}.sub{color:#9a917e;font-size:14px;margin-top:6px;line-height:1.6}
.sub b{color:#2fd68f}
.tabs{display:flex;background:#141a24;border:1px solid #232c3a;border-radius:999px;padding:4px;max-width:848px;margin:18px auto 12px;width:calc(100% - 32px)}
.tab{flex:1;border:none;background:transparent;color:#9a917e;border-radius:999px;padding:11px 2px;cursor:pointer;font-size:15px;white-space:nowrap}
@media(max-width:560px){.tab{font-size:13px;padding:10px 1px}h1{font-size:34px}.rank{font-size:34px;min-width:34px}.plus{font-size:20px}}
.tab.on{background:#f5c542;color:#111;font-weight:700}
.bar{max-width:880px;margin:0 auto 10px;padding:0 16px}
.bar input{width:100%;background:#141a24;border:1px solid #232c3a;color:#f2ead9;border-radius:14px;padding:13px 16px;font-size:15px}
.chips{display:flex;gap:8px;flex-wrap:wrap;max-width:880px;margin:0 auto 14px;padding:0 16px}
.chip{border:1px solid #2a3446;background:#141a24;color:#c9bfa5;border-radius:999px;padding:7px 16px;cursor:pointer;font-size:14px}
.chip.on{background:#f5c542;color:#111;border-color:#f5c542;font-weight:700}
main{max-width:880px;margin:auto;padding:0 16px 40px}
.card{background:#10151f;border:1px solid #232c3a;border-radius:18px;padding:18px;margin-bottom:14px}
.card.top{border-color:#8a6d1f}
.row{display:flex;gap:16px;align-items:flex-start}
.rank{font-size:44px;font-weight:700;color:#f5c542;font-family:Georgia,serif;line-height:1;min-width:44px;text-align:center}
.name{font-size:19px;font-weight:600;word-break:break-all}
.name a{color:#f2ead9;text-decoration:none}.name a:hover{color:#f5c542}
.desc{color:#c9bfa5;font-size:16px;margin:8px 0;line-height:1.6}
.meta{color:#9a917e;font-size:14px;display:flex;gap:16px;flex-wrap:wrap;align-items:center}
.plus{margin-left:auto;text-align:right;color:#2fd68f;font-weight:700;font-size:26px;white-space:nowrap}
.plus small{display:block;color:#9a917e;font-weight:400;font-size:13px;margin-top:2px}
.gh{display:inline-block;margin-top:10px;border:1px solid #2a3446;border-radius:999px;padding:6px 16px;color:#f2ead9;text-decoration:none;font-size:14px}
.detail{display:none;margin-top:12px;border-top:1px solid #232c3a;padding-top:10px;font-size:15px;line-height:1.75;color:#ddd3ba}
.toggle{color:#f5c542;cursor:pointer;font-size:14px;background:none;border:none;padding:0}
.bar-track{height:5px;background:#1c2432;border-radius:99px;margin-top:14px;overflow:hidden}
.bar-fill{height:100%;background:#2fd68f;border-radius:99px}
pre{background:#0a0e14;border:1px solid #232c3a;border-radius:8px;padding:10px;overflow-x:auto;font-size:13px;white-space:pre-wrap;word-break:break-all}
.copy{border:1px solid #2a3446;background:#1c2432;color:#f2ead9;border-radius:6px;padding:4px 12px;cursor:pointer;font-size:13px}
.sponsor{border:1px dashed #2a3446;border-radius:14px;padding:16px;text-align:center;color:#9a917e;margin:0 0 14px;font-size:14px}
footer{max-width:880px;margin:auto;padding:0 16px 40px;color:#9a917e;font-size:13px;line-height:1.8}
footer input{background:#141a24;border:1px solid #232c3a;color:#f2ead9;border-radius:8px;padding:8px 10px}
</style>
</head>
<body>
<header>
<div class="kicker">⭐ GitHub Trending · 涨星排行榜</div>
<h1>今日谁最火</h1>
<div class="sub">更新于 __UPDATED__ · 每小时自动刷新</div>
<div class="sub" id="summary"></div>
</header>
<nav class="tabs" id="tabs"></nav>
<div class="bar">
<input id="q" type="search" placeholder="🔍 搜仓库名、关键词、语言…">
</div>
<div class="chips" id="langs"></div>
<main>
<div class="sponsor">赞助位招租 · 面向开发者的产品想出现在这里？联系站长</div>
<div id="list"></div>
</main>
<footer>
<div>订阅每日榜单（占位）：<input type="email" placeholder="你的邮箱"> <button class="copy" onclick="this.textContent='已记录（演示）'">订阅</button></div>
<p>榜单数据来自 GitHub Trending 与 GitHub Search API，简介由仓库描述与公开元数据生成，安装命令摘自各仓库 README。新星潜力榜只收 30 天内新建仓库，按日均涨星速度、Fork 率、更新活跃度与资料完整度评分，并过滤星数雷同的刷星农场、纯清单/Skill 集合与无语言仓库；潜力分是发现信号，不是质量保证。</p>
</footer>
<script>
const DATA = __DATA__;
const BOARDS = [["daily","日榜","今日涨星"],["potential","🌱 新星潜力","日均涨星"],["weekly","周榜","本周涨星"],["monthly","月榜","本月涨星"],["skills","热门 Skill","总星数"]];
let board = "daily", lang = "";
const tabs = document.getElementById("tabs"), list = document.getElementById("list");
BOARDS.forEach(([k,label])=>{
  const b=document.createElement("button");b.className="tab"+(k===board?" on":"");b.textContent=label;
  b.onclick=()=>{board=k;document.querySelectorAll(".tab").forEach(t=>t.classList.remove("on"));b.classList.add("on");fillLangs();render();};
  tabs.appendChild(b);
});
function fillLangs(){
  const counts={};DATA[board].forEach(r=>{if(r.language)counts[r.language]=(counts[r.language]||0)+1;});
  const langs=Object.entries(counts).sort((a,b)=>b[1]-a[1]);
  if(lang&&!counts[lang])lang="";
  document.getElementById("langs").innerHTML=
    `<button class="chip${!lang?" on":""}" onclick="lang='';fillLangs();render()">全部</button>`+
    langs.map(([l,c])=>`<button class="chip${lang===l?" on":""}" onclick="lang='${l}';fillLangs();render()">${l} ${c}</button>`).join("");
}
function esc(s){return (s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
function render(){
  const q=document.getElementById("q").value.toLowerCase();
  const label=BOARDS.find(b=>b[0]===board)[2];
  const items=DATA[board].filter(r=>(!lang||r.language===lang)&&(!q||(r.full_name+" "+r.description+" "+(r.zh_desc||"")).toLowerCase().includes(q)));
  const total=DATA[board].reduce((a,r)=>a+(r.period_stars||0),0);
  const maxP=Math.max(...DATA[board].map(r=>r.period_stars||r.stars),1);
  document.getElementById("summary").innerHTML=board==="potential"
    ?`🌱 30 天内刚发布、还没爆但涨势强的新仓 ${DATA[board].length} 个 · 按日均涨星、Fork 率、活跃度评分，已过滤刷星农场与纯清单仓库 · 功能声明未经验证，先看详细介绍里的提醒`
    :`本榜 ${DATA[board].length} 个仓库`+(total?` · ${label}合计 <b>+${total.toLocaleString()}</b> 星`:"")+` · 点开任意一条看详细评价`;
  list.innerHTML=items.map((r,i)=>`
  <article class="card${i===0?" top":""}"><div class="row">
    <div class="rank">${i+1}</div>
    <div style="flex:1;min-width:0">
      <div class="name"><a href="${r.url}" target="_blank" rel="noopener">${esc(r.full_name)}</a></div>
      <div class="desc">${esc(r.zh_desc||r.description)||"（暂无描述）"}</div>
      <div class="meta">${r.language?`<span>● ${esc(r.language)}</span>`:""}<span>★ ${r.stars.toLocaleString()}</span>${r.forks?`<span>⑂ ${r.forks.toLocaleString()}</span>`:""}${board==="potential"?`<span>🌱 建仓 ${r.age_days} 天</span><span>潜力分 ${r.potential_score}</span><span>Fork 率 ${r.fork_ratio_pct}%</span>`:""}
      <button class="toggle" onclick="const d=this.closest('.card').querySelector('.detail');d.style.display=d.style.display==='block'?'none':'block'">详细介绍 ▾</button></div>
      <div class="detail">${r.intro.map(p=>`<p>${esc(p)}</p>`).join("")}
      ${board==="skills"?(r.install?`<p>简要安装方式：</p><pre>${esc(r.install)}</pre><button class="copy" onclick="navigator.clipboard.writeText(this.previousElementSibling.textContent);this.textContent='已复制'">复制安装命令</button>`:`<p>安装方式：该仓库 README 未给出统一命令，请看仓库说明。</p>`):""}
      </div>
      <a class="gh" href="${r.url}" target="_blank" rel="noopener">GitHub 直达 ↗</a>
    </div>
    <div class="plus">${r.period_stars?"+"+r.period_stars.toLocaleString():"★ "+r.stars.toLocaleString()}<small>${r.period_stars?label:"总星数"}</small></div>
  </div><div class="bar-track"><div class="bar-fill" style="width:${Math.max(3,Math.round(100*(r.period_stars||r.stars)/maxP))}%"></div></div></article>`).join("")||'<p style="color:#8b949e">没有符合条件的仓库。</p>';
}
document.getElementById("q").oninput=render;
fillLangs();render();
</script>
<script data-goatcounter="https://mingxingbang.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
</body>
</html>
"""


def main():
    daily = fetch_trending("daily")
    weekly = fetch_trending("weekly")
    monthly = fetch_trending("monthly")
    skills = fetch_skills(daily + weekly + monthly)
    potential = fetch_potential()
    labels = {"daily": "今日", "potential": "新星潜力", "weekly": "本周", "monthly": "本月", "skills": "近期"}
    data = {"daily": daily, "potential": potential, "weekly": weekly, "monthly": monthly, "skills": skills}
    summaries = load_summaries()
    changed = False
    for k, items in data.items():
        for r in items:
            s = summaries.get(r["full_name"]) or {}
            r["zh_desc"] = s.get("zh_desc", "")
            r["intro_zh"] = s.get("intro", [])
            if not r["zh_desc"]:
                zh = translate_zh(r["description"])
                if zh and zh != r["description"]:
                    r["zh_desc"] = zh
                    summaries[r["full_name"]] = {"zh_desc": zh, "intro": r["intro_zh"]}
                    changed = True
            r["intro"] = intro(r, labels[k])
    if changed:
        with open(os.path.join(BASE, "summaries.json"), "w", encoding="utf-8") as f:
            json.dump(summaries, f, ensure_ascii=False, indent=1)
    updated = datetime.now(CST).strftime("%Y-%m-%d %H:%M（北京时间）")
    payload = {"updated_at": updated, **data}
    with open(os.path.join(BASE, "data.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    page = (HTML_TEMPLATE.replace("__UPDATED__", updated)
            .replace("__DATA__", json.dumps(data, ensure_ascii=False)))
    with open(os.path.join(BASE, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    for k, items in data.items():
        print(k, len(items), [r["full_name"] for r in items[:3]])


if __name__ == "__main__":
    main()
