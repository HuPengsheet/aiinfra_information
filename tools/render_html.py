#!/usr/bin/env python3
"""把 output/ 里的文章按日期范围渲染成一个自包含的 HTML 报告。

    python3 tools/render_html.py --days 3
    python3 tools/render_html.py --days 7 --out output/week.html

不依赖外部 JS/CSS，双击就能看，也能直接丢到任何静态服务器上。
"""

import argparse
import html
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from crawler import config  # noqa: E402

# 落盘目录 -> 分组标题（顺序即展示顺序）
GROUPS = {
    "git": "源码博客",
    "static": "工程博客",
    "cms": "媒体与平台",
    "release": "版本发布",
    "model": "模型发布",
}

# 站点中文名，没配的用原名
SITE_LABELS = {
    "vllm": "vLLM", "lmsys": "LMSYS", "ezyang": "ezyang", "yang-yifan": "杨一凡",
    "mlc": "MLC", "tensorrt-llm-tech-blog": "TensorRT-LLM 技术博客",
    "leimao": "Lei Mao", "veitner": "Veitner", "modular": "Modular", "aleksagordic": "Aleks Gorcic",
    "colfax": "Colfax", "nvidia": "NVIDIA", "cudaforfun": "CUDA for Fun", "chipsandcheese": "Chips and Cheese",
    "dramx": "全球半导体观察", "digitimes": "DigiTimes", "trendforce": "TrendForce", "pandaily": "Pandaily",
    "deepseek": "DeepSeek", "qwen": "Qwen", "semianalysis": "SemiAnalysis",
    "anthropic-eng": "Anthropic", "openai": "OpenAI", "meta-engineering": "Meta 工程",
    "thinkingmachines": "Thinking Machines", "cloudflare": "Cloudflare", "cursor": "Cursor",
}


def parse_md(path):
    text = open(path, encoding="utf-8").read()
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return meta, text[m.end():]


def excerpt(body, limit=180):
    """markdown -> 纯文本摘要。"""
    s = re.sub(r"\A\s*#\s+[^\n]*\n", "", body or "")  # 去掉开头的一级标题（和卡片标题重复）
    s = re.sub(r"```.*?```", " ", s, flags=re.DOTALL)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[#>*`|_-]{1,}", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    for sep in ("。", ". ", "！", "？"):
        i = cut.rfind(sep)
        if i > limit * 0.6:
            return s[: i + 1]
    return cut + "…"


def collect(root, since, until):
    rows = []
    for group in GROUPS:
        base = os.path.join(root, group)
        if not os.path.isdir(base):
            continue
        for site in sorted(os.listdir(base)):
            site_dir = os.path.join(base, site)
            if not os.path.isdir(site_dir):
                continue
            for name in sorted(os.listdir(site_dir)):
                if not name.endswith(".md"):
                    continue
                path = os.path.join(site_dir, name)
                meta, body = parse_md(path)
                raw = str(meta.get("date") or "").strip()
                try:
                    d = datetime.strptime(raw[:10], "%Y-%m-%d").date()
                except ValueError:
                    continue
                if not (since <= d <= until):
                    continue
                rows.append({
                    "group": group,
                    "site": site,
                    "label": SITE_LABELS.get(site, site),
                    "title": str(meta.get("title") or name),
                    "date": d,
                    "url": str(meta.get("source") or ""),
                    "author": str(meta.get("author") or "").strip(),
                    "excerpt": excerpt(body),
                    "images": len(re.findall(r"!\[[^\]]*\]\(", body or "")),
                    "key": str(meta.get("source") or "") or os.path.relpath(path, root),
                    "body_head": excerpt(body, 900),
                })
    # 同一篇可能因为早期没有日期而落盘了两次（文件名带不同日期），按 source 去重留最新的
    best = {}
    for r in rows:
        k = (r["site"], r["url"] or r["title"])
        if k not in best or r["date"] > best[k]["date"]:
            best[k] = r
    rows = list(best.values())

    # 先按分组（固定顺序），组内按日期倒序，保证每个分组连续出现一次
    order = {g: i for i, g in enumerate(GROUPS)}
    rows.sort(key=lambda r: (order.get(r["group"], 99), -r["date"].toordinal(), r["site"]))
    return rows


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1a1a18;--dim:#6b6b66;--line:#e3e3de;--accent:#2f6f4f}
@media(prefers-color-scheme:dark){:root{--bg:#16161a;--card:#1e1e23;--ink:#e8e8e4;--dim:#9a9a94;--line:#2c2c33;--accent:#6fbf95}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
     font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
header{padding:28px 24px 16px;max-width:1080px;margin:0 auto}
h1{margin:0 0 6px;font-size:22px;letter-spacing:-.01em}
.meta{color:var(--dim);font-size:13px}
.toolbar{position:sticky;top:0;z-index:5;background:var(--bg);padding:12px 24px;
         border-bottom:1px solid var(--line);max-width:1080px;margin:0 auto;
         display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input,button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--ink);
             border-radius:8px;padding:6px 12px;cursor:pointer}
input{cursor:text;flex:1;min-width:180px}
button.on{border-color:var(--accent);color:var(--accent);font-weight:600}
main{max-width:1080px;margin:0 auto;padding:8px 24px 64px;
     display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}
section{margin:20px 0 6px;grid-column:1/-1;font-size:13px;font-weight:600;
        color:var(--dim);letter-spacing:.06em;text-transform:uppercase}
article{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;
        display:flex;flex-direction:column;gap:8px}
p.zh{margin:0;font-size:14px;line-height:1.65}
p.ex{color:var(--dim);font-size:13px}
article a.t{color:var(--dim);text-decoration:none;font-size:12.5px;line-height:1.4;
            border-top:1px solid var(--line);padding-top:8px}
article a.t:hover{color:var(--accent)}
.arrow{font-size:11px;opacity:.7}
.badges{display:flex;gap:8px;align-items:center;font-size:12px;color:var(--dim);flex-wrap:wrap}
.badge{background:var(--bg);border:1px solid var(--line);border-radius:999px;padding:1px 8px}
.ex{color:var(--dim);font-size:13px;margin:0}
.empty{color:var(--dim);padding:40px 0}
footer{max-width:1080px;margin:0 auto;padding:0 24px 40px;color:var(--dim);font-size:12px}
"""

JS = """
const q=document.getElementById('q'),chips=[...document.querySelectorAll('button.chip')];
let group='all';
function apply(){
  const kw=q.value.trim().toLowerCase();
  document.querySelectorAll('article').forEach(a=>{
    const okG=group==='all'||a.dataset.group===group;
    const okK=!kw||a.dataset.text.includes(kw);
    a.style.display=(okG&&okK)?'':'none';
  });
  document.querySelectorAll('section').forEach(s=>{
    let n=0;for(let e=s.nextElementSibling;e&&e.tagName==='ARTICLE';e=e.nextElementSibling)
      if(e.style.display!=='none')n++;
    s.style.display=n?'':'none';
  });
}
q.addEventListener('input',apply);
chips.forEach(c=>c.addEventListener('click',()=>{
  chips.forEach(x=>x.classList.remove('on'));c.classList.add('on');
  group=c.dataset.group;apply();
}));
"""


def render(rows, since, until, out):
    zh_cache = {}
    cache_path = os.path.join(config.BASE, ".state", "zh_summaries.json")
    if os.path.isfile(cache_path):
        try:
            zh_cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            zh_cache = {}

    counts = {}
    for r in rows:
        counts[r["group"]] = counts.get(r["group"], 0) + 1

    chips = '<button class="chip on" data-group="all">全部 %d</button>' % len(rows)
    for g in GROUPS:
        if counts.get(g):
            chips += '<button class="chip" data-group="%s">%s %d</button>' % (html.escape(g), GROUPS[g], counts[g])

    cards = []
    current = None
    for r in rows:
        if r["group"] != current:
            current = r["group"]
            cards.append(f"<section>{GROUPS[current]}</section>")

        zh = zh_cache.get(r["key"], "")
        meta_bits = [f'<span class="badge">{html.escape(r["label"])}</span>',
                     f'<time>{r["date"]}</time>']
        if r["author"]:
            who = r["author"] if len(r["author"]) <= 24 else r["author"][:24].rstrip() + "…"
            meta_bits.append(f'<span>{html.escape(who)}</span>')

        title = html.escape(r["title"])
        if r["url"]:
            link = (f'<a class="t" href="{html.escape(r["url"])}" target="_blank" rel="noopener" '
                    f'title="打开原文">{title} <span class="arrow">↗</span></a>')
        else:
            link = f'<span class="t">{title}</span>'

        # 中文大纲为主；没有大纲时才退到原文摘要
        outline = f'<p class="zh">{html.escape(zh)}</p>' if zh else f'<p class="zh ex">{html.escape(r["excerpt"])}</p>'
        haystack = html.escape((zh + " " + r["title"] + " " + r["excerpt"] + " " + r["site"]).lower(),
                               quote=True)
        cards.append(
            f'<article data-group="{r["group"]}" data-text="{haystack}">'
            f'{outline}{link}<div class="badges">{"".join(meta_bits)}</div></article>'
        )

    body = "".join(cards) if rows else '<p class="empty">这个时间段没有抓到内容。</p>'
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Infra 资讯 {since} ~ {until}</title>
<style>{CSS}</style></head>
<body>
<header>
  <h1>AI Infra 资讯速览</h1>
  <p class="meta">{since} ~ {until} · 共 {len(rows)} 篇 · 生成于 {datetime.now():%Y-%m-%d %H:%M}</p>
</header>
<div class="toolbar">
  <input id="q" type="search" placeholder="搜索标题、摘要、站点…">
  {chips}
</div>
<main>{body}</main>
<footer>由 aiinfra_information 自动抓取 · 点标题跳原文</footer>
<script>{JS}</script>
</body></html>
"""
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    return len(rows)


def main():
    ap = argparse.ArgumentParser(description="按日期范围生成 HTML 报告")
    ap.add_argument("--days", type=int, default=3, help="含今天在内往前几天，默认 3")
    ap.add_argument("--out", default=os.path.join(config.OUT, "report.html"))
    args = ap.parse_args()

    until = date.today()
    since = until - timedelta(days=args.days - 1)
    rows = collect(config.OUT, since, until)
    n = render(rows, since, until, args.out)
    print(f"{since} ~ {until}: {n} 篇 -> {args.out}")


if __name__ == "__main__":
    main()
