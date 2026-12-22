#!/usr/bin/env python3
"""GitHub 明星榜静态站生成器。

抓取 GitHub Trending 日/周/月榜 + 热门 Skill 榜（GitHub Search API），
生成 data.json 和自包含 index.html（内嵌 CSS/JS，无外部 CDN）。
仅用 Python 标准库，可在 GitHub Actions 里直接跑。
"""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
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


def intro(r, board_label):
    """无 LLM 时的结构化简介，只用真实元数据，不编造。"""
    parts = []
    if r["description"]:
        parts.append(f"定位：{r['description']}")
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
<title>GitHub 明星榜 · 日/周/月榜与热门 Skill</title>
<meta name="description" content="每天自动更新的 GitHub Trending 明星榜：日榜、周榜、月榜、热门 Skill，中文简介与安装方式。">
<style>
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#0d1117;color:#e6edf3}
header{padding:24px 16px 8px;max-width:880px;margin:auto}
h1{margin:0;font-size:26px}.sub{color:#8b949e;font-size:13px;margin-top:6px}
.tabs{display:flex;gap:8px;flex-wrap:wrap;max-width:880px;margin:14px auto;padding:0 16px}
.tab{border:1px solid #30363d;background:#161b22;color:#e6edf3;border-radius:999px;padding:8px 18px;cursor:pointer;font-size:15px}
.tab.on{background:#d29922;color:#111;border-color:#d29922;font-weight:700}
.bar{display:flex;gap:8px;flex-wrap:wrap;max-width:880px;margin:0 auto 12px;padding:0 16px}
.bar input,.bar select{background:#161b22;border:1px solid #30363d;color:#e6edf3;border-radius:8px;padding:8px 10px;font-size:14px}
main{max-width:880px;margin:auto;padding:0 16px 40px}
.card{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:14px 16px;margin-bottom:12px}
.row{display:flex;gap:12px;align-items:flex-start}
.rank{font-size:22px;font-weight:700;color:#8b949e;min-width:36px}
.name{font-size:17px;font-weight:600;word-break:break-all}
.name a{color:#e6edf3;text-decoration:none}.name a:hover{color:#58a6ff}
.desc{color:#c9d1d9;font-size:14px;margin:6px 0;line-height:1.55}
.meta{color:#8b949e;font-size:13px;display:flex;gap:14px;flex-wrap:wrap}
.plus{margin-left:auto;text-align:right;color:#3fb950;font-weight:700;font-size:18px;white-space:nowrap}
.plus small{display:block;color:#8b949e;font-weight:400;font-size:12px}
.gh{display:inline-block;margin-top:8px;border:1px solid #30363d;border-radius:999px;padding:4px 14px;color:#e6edf3;text-decoration:none;font-size:13px}
.detail{display:none;margin-top:10px;border-top:1px solid #30363d;padding-top:10px;font-size:14px;line-height:1.7;color:#c9d1d9}
.toggle{color:#d29922;cursor:pointer;font-size:13px;background:none;border:none;padding:0;margin-left:10px}
pre{background:#0d1117;border:1px solid #30363d;border-radius:8px;padding:10px;overflow-x:auto;font-size:13px;white-space:pre-wrap;word-break:break-all}
.copy{border:1px solid #30363d;background:#21262d;color:#e6edf3;border-radius:6px;padding:3px 10px;cursor:pointer;font-size:12px}
.sponsor{border:1px dashed #30363d;border-radius:12px;padding:18px;text-align:center;color:#8b949e;margin:16px 0;font-size:14px}
footer{max-width:880px;margin:auto;padding:0 16px 40px;color:#8b949e;font-size:13px;line-height:1.8}
footer input{background:#161b22;border:1px solid #30363d;color:#e6edf3;border-radius:8px;padding:8px 10px}
</style>
</head>
<body>
<header>
<h1>⭐ GitHub 明星榜</h1>
<div class="sub">数据来源 GitHub Trending · 更新于 __UPDATED__ · 每天自动刷新</div>
</header>
<nav class="tabs" id="tabs"></nav>
<div class="bar">
<input id="q" type="search" placeholder="搜索仓库…" style="flex:1;min-width:160px">
<select id="lang"><option value="">全部语言</option></select>
</div>
<main>
<div class="sponsor">赞助位招租 · 面向开发者的产品想出现在这里？联系站长</div>
<div id="list"></div>
</main>
<footer>
<div>订阅每日榜单（占位）：<input type="email" placeholder="你的邮箱"> <button class="copy" onclick="this.textContent='已记录（演示）'">订阅</button></div>
<p>榜单数据来自 GitHub Trending 与 GitHub Search API，简介由仓库描述与公开元数据生成，安装命令摘自各仓库 README。</p>
</footer>
<script>
const DATA = __DATA__;
const BOARDS = [["daily","日榜","今日涨星"],["weekly","周榜","本周涨星"],["monthly","月榜","本月涨星"],["skills","热门 Skill","总星数"]];
let board = "daily";
const tabs = document.getElementById("tabs"), list = document.getElementById("list");
BOARDS.forEach(([k,label])=>{
  const b=document.createElement("button");b.className="tab"+(k===board?" on":"");b.textContent=label;
  b.onclick=()=>{board=k;document.querySelectorAll(".tab").forEach(t=>t.classList.remove("on"));b.classList.add("on");fillLangs();render();};
  tabs.appendChild(b);
});
function fillLangs(){
  const sel=document.getElementById("lang");const cur=sel.value;
  const langs=[...new Set(DATA[board].map(r=>r.language).filter(Boolean))].sort();
  sel.innerHTML='<option value="">全部语言</option>'+langs.map(l=>`<option>${l}</option>`).join("");
  sel.value=langs.includes(cur)?cur:"";
}
function esc(s){return (s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}
function render(){
  const q=document.getElementById("q").value.toLowerCase(), lang=document.getElementById("lang").value;
  const label=BOARDS.find(b=>b[0]===board)[2];
  const items=DATA[board].filter(r=>(!lang||r.language===lang)&&(!q||(r.full_name+" "+r.description).toLowerCase().includes(q)));
  list.innerHTML=items.map((r,i)=>`
  <article class="card"><div class="row">
    <div class="rank">${i+1}</div>
    <div style="flex:1;min-width:0">
      <div class="name"><a href="${r.url}" target="_blank" rel="noopener">${esc(r.full_name)}</a></div>
      <div class="desc">${esc(r.description)||"（暂无描述）"}</div>
      <div class="meta">${r.language?`<span>● ${esc(r.language)}</span>`:""}<span>★ ${r.stars.toLocaleString()}</span>${r.forks?`<span>⑂ ${r.forks.toLocaleString()}</span>`:""}
      <button class="toggle" onclick="const d=this.closest('.card').querySelector('.detail');d.style.display=d.style.display==='block'?'none':'block'">详细介绍 ▾</button></div>
      <div class="detail">${r.intro.map(p=>`<p>${esc(p)}</p>`).join("")}
      ${board==="skills"?(r.install?`<p>简要安装方式：</p><pre>${esc(r.install)}</pre><button class="copy" onclick="navigator.clipboard.writeText(this.previousElementSibling.textContent);this.textContent='已复制'">复制安装命令</button>`:`<p>安装方式：该仓库 README 未给出统一命令，请看仓库说明。</p>`):""}
      </div>
      <a class="gh" href="${r.url}" target="_blank" rel="noopener">GitHub 直达 ↗</a>
    </div>
    <div class="plus">${r.period_stars?"+"+r.period_stars.toLocaleString():"★ "+r.stars.toLocaleString()}<small>${r.period_stars?label:"总星数"}</small></div>
  </div></article>`).join("")||'<p style="color:#8b949e">没有符合条件的仓库。</p>';
}
document.getElementById("q").oninput=render;
document.getElementById("lang").onchange=render;
fillLangs();render();
</script>
</body>
</html>
"""


def main():
    daily = fetch_trending("daily")
    weekly = fetch_trending("weekly")
    monthly = fetch_trending("monthly")
    skills = fetch_skills(daily + weekly + monthly)
    labels = {"daily": "今日", "weekly": "本周", "monthly": "本月", "skills": "近期"}
    data = {"daily": daily, "weekly": weekly, "monthly": monthly, "skills": skills}
    for k, items in data.items():
        for r in items:
            r["intro"] = intro(r, labels[k])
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
