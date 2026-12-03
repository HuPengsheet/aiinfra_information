#!/usr/bin/env python3
"""给报告里的每篇文章生成中文大纲，缓存在 .state/zh_summaries.json。

报告要求「每项给中文大纲 + 原文链接」，英文源占多数，所以这里用 codex 批量
把标题和正文开头压成一两句中文。按 source URL 做 key，增量运行只补新的，
重复渲染不会重复调用模型。

    python3 tools/summarize_zh.py --days 3
    python3 tools/render_html.py --days 3

没有 codex 或调用失败时静默跳过，render 会回退到原文摘要。
"""

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from crawler import config  # noqa: E402
from tools.render_html import collect  # noqa: E402

CACHE = os.path.join(config.BASE, ".state", "zh_summaries.json")
BATCH = 12
WORKERS = 4
MODEL = "gpt-6.2-sol"

PROMPT = """你是 AI Infra 领域的技术编辑。下面是若干篇文章的标题、站点和正文开头。

为每一篇写一段**中文大纲**：
- 40~80 字，一到两句话
- 说清楚这篇文章讲了什么、关键做法或结论是什么
- 用陈述句，不要「本文介绍了」这种套话开头，直接说内容
- 专有名词保留英文（如 vLLM、MoE、KV cache）
- 如果原文已经是中文，也要用中文重新概括，不要照抄标题

只输出一个 JSON 数组，不要任何其它文字、不要代码块围栏：
[{"id": "a1", "zh": "中文大纲"}, ...]

文章如下：
"""


def load_cache():
    if not os.path.isfile(CACHE):
        return {}
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {}


def save_cache(data):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)


def _parse_array(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    i, j = text.find("["), text.rfind("]")
    if i < 0 or j < 0:
        return []
    try:
        return json.loads(text[i:j + 1])
    except Exception:
        return []


def summarize_batch(items):
    """items: [(id, title, site, head)] -> {id: 中文大纲}"""
    body = "\n\n".join(
        f"### {i}\n标题：{t}\n站点：{s}\n正文开头：{h[:800]}" for i, t, s, h in items
    )
    try:
        p = subprocess.run(
            ["codex", "exec", "-m", MODEL, "-s", "read-only", "--skip-git-repo-check",
             PROMPT + body],
            capture_output=True, text=True, timeout=420,
        )
    except Exception:
        return {}
    out = _parse_array(p.stdout)
    return {d["id"]: str(d.get("zh", "")).strip() for d in out
            if isinstance(d, dict) and d.get("id") and d.get("zh")}


def main():
    ap = argparse.ArgumentParser(description="为报告文章生成中文大纲")
    ap.add_argument("--days", type=int, default=3)
    args = ap.parse_args()

    until = date.today()
    since = until - timedelta(days=args.days - 1)
    rows = collect(config.OUT, since, until)

    cache = load_cache()
    todo = [r for r in rows if r["key"] not in cache]
    print(f"{since} ~ {until}: {len(rows)} 篇，已有中文大纲 {len(rows) - len(todo)} 篇，待生成 {len(todo)} 篇")
    if not todo:
        return

    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = []
        for n, batch in enumerate(batches):
            items = [(f"a{n}_{k}", r["title"], r["label"], r["body_head"]) for k, r in enumerate(batch)]
            futures.append((batch, items, pool.submit(summarize_batch, items)))
        for batch, items, fut in futures:
            got = fut.result()
            for (iid, _t, _s, _h), r in zip(items, batch):
                zh = got.get(iid, "")
                if zh:
                    cache[r["key"]] = zh
                    done += 1
            save_cache(cache)
            print(f"  批次完成：{len(got)}/{len(batch)}")

    save_cache(cache)
    print(f"完成，写入 {done} 条 -> {CACHE}")


if __name__ == "__main__":
    main()
