#!/usr/bin/env python3
"""第一类博客：源码公开，clone 仓库拿原始 Markdown。

discover: 扫仓库里的 md，按「front matter date -> 路径日期 -> git 最后提交时间」
          排序，排除索引页/翻译副本，返回最近的 limit 条。
load:     直接读文件，把相对路径图片从仓库复制到 assets 目录。

日期解析只在整个仓库上跑一次 git log（--name-only 一次拿到所有文件的时间），
不再对每个文件起一个 git 子进程——那是原来最慢的部分。
"""

import glob
import os
import re
import subprocess

import yaml

import common
import image_utils

CACHE = os.path.join(common.CACHE, "git")
HISTORY_SINCE = "3 years ago"  # 增量场景够用；找不到再回退全量


def run(cmd, timeout=600):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)


def repo_dir(site):
    return os.path.join(CACHE, site["name"])


def prepare_repo(site):
    """浅克隆；已存在则更新。需要提交历史的站点只在首次 unshallow。"""
    d = repo_dir(site)
    if os.path.isdir(os.path.join(d, ".git")):
        r = run(f'git -C "{d}" pull --quiet --ff-only')
        if r.returncode != 0:
            # 远端改写过历史时 ff-only 会失败，直接对齐远端
            r = run(f'git -C "{d}" fetch --quiet --depth 1 origin HEAD')
            if r.returncode == 0:
                run(f'git -C "{d}" reset --hard --quiet FETCH_HEAD')
    else:
        os.makedirs(CACHE, exist_ok=True)
        r = run(f'git clone --depth 1 --quiet "{site["repo"]}" "{d}"')
        if r.returncode != 0:
            raise RuntimeError(f'clone 失败: {r.stderr.strip()[:200]}')

    if site.get("git_history") and os.path.isfile(os.path.join(d, ".git", "shallow")):
        run(f'git -C "{d}" fetch --unshallow --quiet', timeout=1800)
    return d


def git_dates(d):
    """一次 git log 拿到 {relpath: 最后提交时间戳}。"""
    r = run(
        f'git -C "{d}" log --diff-filter=AM --name-only --format=@@%ct --since="{HISTORY_SINCE}"',
        timeout=300,
    )
    dates, ts = {}, None
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("@@"):
            ts = int(line[2:]) if line[2:].isdigit() else None
        elif ts is not None and line not in dates:
            dates[line] = ts  # log 是新的在前，首次出现即最后提交
    return dates


def parse_frontmatter(text):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return meta if isinstance(meta, dict) else {}, text[m.end():]


def resolve_title(meta, body, fallback):
    t = meta.get("title")
    if t:
        return str(t).strip().strip('"')
    m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    if m:
        return m.group(1).strip()
    return fallback


def keep_file(site, rel):
    base = os.path.basename(rel)
    for frag in site.get("exclude") or []:
        if frag in base:
            return False
    for d in site.get("exclude_dirs") or []:
        if rel.startswith(d) or f"/{d}" in rel:
            return False
    label = site.get("label")
    if label:
        # 只保留带该标签的译文；无标签的视为原文
        stem = os.path.splitext(base)[0]
        if re.search(r"_[a-z]{2}$", stem) and not stem.endswith(f"_{label}"):
            return False
    return True


def discover(site):
    d = prepare_repo(site)
    dates = git_dates(d)
    files = [f for f in glob.glob(os.path.join(d, site["pattern"]), recursive=True) if f.endswith(".md")]

    items = []
    for f in files:
        rel = os.path.relpath(f, d)
        if not keep_file(site, rel):
            continue
        with open(f, encoding="utf-8") as fh:
            meta, body = parse_frontmatter(fh.read())
        dt = common.to_datetime(meta.get("date"))
        if dt is None:
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", rel)
            if m:
                try:
                    from datetime import datetime
                    dt = datetime(int(m[1]), int(m[2]), int(m[3]))
                except ValueError:
                    dt = None
        if dt is None and rel in dates:
            from datetime import datetime
            dt = datetime.fromtimestamp(dates[rel])
        items.append({
            "key": rel,
            "date": dt,
            "title": resolve_title(meta, body, os.path.splitext(os.path.basename(rel))[0]),
            "author": _author(meta),
        })

    # 日期相同（同一次提交里改的）再按路径稳定排序，避免顺序随机
    items.sort(key=lambda i: (i["date"] or __import__("datetime").datetime.min, i["key"]), reverse=True)
    return items[: site.get("limit", 5)]


def _author(meta):
    a = meta.get("author") or meta.get("authors") or ""
    if isinstance(a, (list, tuple)):
        a = ", ".join(str(x) for x in a)
    return str(a)


def load(site, item, out_dir, assets_basename):
    d = repo_dir(site)
    path = os.path.join(d, item["key"])
    with open(path, encoding="utf-8") as fh:
        _, body = parse_frontmatter(fh.read())
    assets_dir = os.path.join(out_dir, assets_basename)
    body = image_utils.copy_images_from_repo(body, d, item["key"], assets_dir, assets_basename)
    return common.Article(
        site=site["name"],
        key=item["key"],
        title=item["title"],
        date=common.norm_date(item["date"]),
        author=item["author"],
        url=f'{site["home"].rstrip("/")}/{os.path.splitext(item["key"])[0].split("/", 1)[-1]}',
        body=body,
    )
