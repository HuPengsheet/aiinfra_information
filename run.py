#!/usr/bin/env python3
"""抓取入口：并发跑全部站点，只落地「没见过」的新文章。

    python3 run.py                      # 全部站点，增量
    python3 run.py -s lmsys -s leimao   # 只跑指定站点
    python3 run.py --full               # 忽略已见记录，重新输出
    python3 run.py --list               # 列出站点

输出：
    output/<type>/<site>/<date>-<slug>.md
    output/<type>/<site>/<date>-<slug>_assets/   正文图片
    .state/seen.json                            已见条目（每站保留最近 500 条）

退出码：有站点失败返回 1，方便 cron/告警判断。
"""

import argparse
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from crawler import config, state, text
from crawler.sources import get as get_source, output_dir

_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def _stem_from_key(key):
    """从文件路径/URL 里推一个稳定的文件名。2026-11-30-foo.md -> foo"""
    base = os.path.basename(str(key).rstrip("/"))
    base = os.path.splitext(base)[0] if "." in base else base
    return re.sub(r"^20\d{2}-\d{2}-\d{2}-", "", base)


def write(article, type_name, stem):
    out_dir = os.path.join(config.OUT, output_dir(type_name), article.site)
    path = os.path.join(out_dir, stem + ".md")
    if os.path.exists(path):
        return None  # 同一天同标题，已经写过了
    os.makedirs(out_dir, exist_ok=True)

    # 标题里常有冒号，必须按 YAML 标量转义，否则 front matter 解析不了
    quote = lambda s: json.dumps(str(s or ""), ensure_ascii=False)
    front = ["---",
             f"title: {quote(article.title)}",
             f"date: {quote(article.date)}",
             f"author: {quote(article.author)}",
             f"source: {quote(article.url)}",
             f"site: {quote(article.site)}",
             "---", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(front) + "\n" + article.body.lstrip("\n"))
    return path


def run_site(site, full, max_per_site):
    name = site["name"]
    try:
        source = get_source(site["type"])
        items = source.discover(site)
        seen = set() if full else state.seen_keys(name)
        fresh = [i for i in items if i["key"] not in seen]
        if not fresh:
            log(f"[{name:14s}] 无新文章（候选 {len(items)}）")
            return True

        todo = fresh[:max_per_site] if max_per_site else fresh
        written, handled = [], []

        for item in todo:
            # 文件名用条目自带的日期+标题；标题还没拿到的（github 类型只给了路径）
            # 就退回路径里的 slug，保证落盘名稳定、不撞车。
            hint = item.get("title") or _stem_from_key(item.get("path") or item.get("key") or "")
            date_prefix = text.norm_date(item.get("date"))
            slug = text.slugify(hint)
            # 没有发布日期的站点（如按序号排列的仓库文档）不加伪日期前缀
            stem = f"{date_prefix}-{slug}" if date_prefix else slug
            try:
                article = source.load(site, item,
                                      os.path.join(config.OUT, output_dir(site["type"]), name),
                                      f"{stem}_assets")
                path = write(article, site["type"], stem)
                if path:
                    written.append(os.path.relpath(path, config.BASE))
                handled.append(item["key"])
            except Exception as e:
                log(f"[{name:14s}] 条目失败 {item.get('key')}: {e}")
                handled.append(item["key"])  # 失败也记下，避免每天卡在同一篇

        # 本轮上限之外没轮到的候选也记下来；候选本身就是按新到旧排的
        overflow = [i["key"] for i in fresh[len(todo):]]
        if handled or overflow:
            state.mark_seen(name, handled + overflow)

        log(f"[{name:14s}] 新增 {len(written)} 篇（候选 {len(fresh)}，本轮处理 {len(todo)}）"
            + (f"：{', '.join(os.path.basename(w) for w in written)}" if written else ""))
        return True
    except Exception as e:
        log(f"[{name:14s}] 失败: {e}")
        return False


def main():
    ap = argparse.ArgumentParser(description="AI Infra 博客增量抓取")
    ap.add_argument("-s", "--site", action="append", help="只跑指定站点（可重复）")
    ap.add_argument("-w", "--workers", type=int, default=5, help="并发度，默认 5")
    ap.add_argument("--full", action="store_true", help="忽略已见记录，重新输出")
    ap.add_argument("--max-per-site", type=int, default=3, help="每站每次最多输出几篇，默认 3")
    ap.add_argument("--list", action="store_true", help="列出站点后退出")
    args = ap.parse_args()

    sites = config.load_sites()
    if args.site:
        names = set(args.site)
        sites = [s for s in sites if s["name"] in names]
        missing = names - {s["name"] for s in sites}
        if missing:
            ap.error(f"未知站点: {', '.join(sorted(missing))}")
    if args.list:
        for s in sites:
            target = (s.get("github") or s.get("repo") or s.get("feed") or s.get("sitemap")
                      or s.get("api") or s.get("page") or s.get("index")
                      or s.get("org") or ",".join(s.get("orgs") or []))
            print(f'{s["name"]:20s} {s["type"]:14s} {target}')
        return 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        results = list(pool.map(lambda s: run_site(s, args.full, args.max_per_site), sites))

    failed = [s["name"] for s, ok in zip(sites, results) if not ok]
    print(f"\n完成 {len(sites) - len(failed)}/{len(sites)} 个站点"
          + (f"，失败: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
