#!/usr/bin/env python3
"""统一入口：并发跑全部站点，只落地「没见过」的新文章。

    python3 run.py                     # 全部站点，增量
    python3 run.py -s lmsys -s leimao   # 只跑指定站点
    python3 run.py --full               # 忽略已见记录，重新输出最近 limit 篇
    python3 run.py --workers 6          # 并发度

输出：
    output/<type>/<site>/<date>-<slug>.md
    output/<type>/<site>/<date>-<slug>_assets/   正文图片
    .state/seen.json                            已见条目（每站保留最近 500 条）

退出码：有站点失败返回 1，方便 cron/告警判断。
"""

import argparse
import importlib
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import common

MODULES = {
    "github": "crawler_type1_github",
    "git": "crawler_type1_git",
    "static": "crawler_type2_static",
    "cms": "crawler_type3_cms",
}
# github 和 git 都是「第一类：源码公开」，落到同一个目录
TYPE_DIR = {"github": "git", "git": "git", "static": "static", "cms": "cms"}
_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def _stem_from_key(key):
    """从文件路径/URL 里推一个稳定的文件名。2026-11-30-foo.md -> foo"""
    base = os.path.basename(str(key).rstrip("/"))
    base = os.path.splitext(base)[0] if "." in base else base
    return re.sub(r"^20\d{2}-\d{2}-\d{2}-", "", base)


def write(a, type_dir, stem):
    out_dir = os.path.join(common.OUT, type_dir, a.site)
    path = os.path.join(out_dir, stem + ".md")
    if os.path.exists(path):
        return None  # 同一天同标题，已经写过了
    os.makedirs(out_dir, exist_ok=True)
    # 标题里常有冒号，必须按 YAML 标量转义，否则 front matter 解析不了
    q = lambda s: json.dumps(str(s or ""), ensure_ascii=False)
    front = ["---", f"title: {q(a.title)}", f"date: {q(a.date)}", f"author: {q(a.author)}",
             f"source: {q(a.url)}", f"site: {q(a.site)}", "---", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(front) + "\n" + a.body.lstrip("\n"))
    return path


def run_site(site, full, max_per_site):
    name = site["name"]
    try:
        mod = importlib.import_module(MODULES[site["type"]])
        items = mod.discover(site)
        seen = set() if full else set(common.load_state().get(name, []))
        fresh = [i for i in items if i["key"] not in seen]
        if not fresh:
            log(f"[{name:14s}] 无新文章（候选 {len(items)}）")
            return True
        todo = fresh[:max_per_site] if max_per_site else fresh

        written = []
        flushed = []  # 本轮处理过（含失败）的条目
        for item in todo:
            # 文件名用条目自带的日期+标题；标题还没拿到的（github 类型只给了路径）
            # 就退回路径里的 slug，保证落盘名稳定、不撞车。
            name_hint = item.get("title") or _stem_from_key(item.get("path") or item.get("key") or "")
            stem = f"{common.norm_date(item.get('date')) or '0000-00-00'}-{common.slugify(name_hint)}"
            try:
                a = mod.load(site, item,
                             os.path.join(common.OUT, TYPE_DIR.get(site["type"], site["type"]), name),
                             f"{stem}_assets")
                p = write(a, TYPE_DIR.get(site["type"], site["type"]), stem)
                if p:
                    written.append(os.path.relpath(p, common.BASE))
                flushed.append(item["key"])
            except Exception as e:
                log(f"[{name:14s}] 条目失败 {item.get('key')}: {e}")
                flushed.append(item["key"])  # 失败也记下，避免每天卡在同一篇

        # 本轮上限之外没轮到的候选也记下来；候选本身就是按新到旧排的，
        # 更老的等下次被发现时再处理，避免每天重抓同样几篇。
        overflow = [i["key"] for i in fresh[len(todo):]]
        if flushed or overflow:
            common.mark_seen(name, flushed + overflow)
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

    sites = common.load_sites()
    if args.site:
        names = set(args.site)
        sites = [s for s in sites if s["name"] in names]
        missing = names - {s["name"] for s in sites}
        if missing:
            ap.error(f"未知站点: {', '.join(sorted(missing))}")
    if args.list:
        for s in sites:
            print(f'{s["name"]:14s} {s["type"]:7s} {s.get("repo") or s.get("feed") or s.get("sitemap") or s.get("api")}')
        return 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        results = list(pool.map(lambda s: run_site(s, args.full, args.max_per_site), sites))

    failed = [s["name"] for s, ok in zip(sites, results) if not ok]
    print(f"\n完成 {len(sites) - len(failed)}/{len(sites)} 个站点" + (f"，失败: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
