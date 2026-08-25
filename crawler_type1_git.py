#!/usr/bin/env python3
"""第一类博客抓取：源码公开，直接 git clone 拿最新文章的原始 Markdown。

最新判断优先级：front matter 的 date -> 文件路径里的日期 -> git 最后提交时间。
标题优先级：front matter 的 title -> 正文第一个 H1 -> 文件名。

覆盖站点：vllm / lmsys / ezyang / yang-yifan / mlc(书)

依赖：git 命令、PyYAML、python-dateutil
用法：python3 crawler_type1_git.py
产出：output/type1/<name>.md
"""

import glob
import os
import re
import subprocess
from datetime import datetime

import yaml
from dateutil import parser as date_parser

import image_utils

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, ".cache", "git")
OUT = os.path.join(BASE, "output", "type1")

SITES = [
    {
        "name": "vllm",
        "repo": "https://github.com/vllm-project/vllm-project.github.io.git",
        "pattern": "_posts/*.md",
        "home": "https://vllm.ai/blog",
        "git_history": False,  # 文件名带日期，无需完整历史
    },
    {
        "name": "lmsys",
        "repo": "https://github.com/lm-sys/lm-sys.github.io.git",
        "pattern": "blog/*.md",
        "home": "https://www.lmsys.org/blog",
        "git_history": False,
    },
    {
        "name": "ezyang",
        "repo": "https://github.com/ezyang/blog.ezyang.com.git",
        "pattern": "content/posts/**/*.md",
        "home": "https://blog.ezyang.com",
        "git_history": False,  # front matter 里有 date
    },
    {
        "name": "yang-yifan",
        "repo": "https://github.com/Yang-YiFan/Yang-YiFan.github.io.git",
        "pattern": "blogs/**/*.md",
        "home": "https://yang-yifan.github.io/blogs/blogs.html",
        "git_history": True,  # 文件无日期，靠 git 提交时间
    },
    {
        "name": "mlc",
        "repo": "https://github.com/mlc-ai/modern-gpu-programming-for-mlsys.git",
        "pattern": "chapter_*/**/*.md",
        "home": "https://mlc.ai/modern-gpu-programming-for-mlsys/",
        "git_history": True,  # 书，无日期，取最近更新的章节
    },
]


def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)


def ensure_repo(site):
    """浅克隆源码仓库（已存在则更新）；需要历史的站点再 unshallow。"""
    repo_dir = os.path.join(CACHE, site["name"])
    if os.path.isdir(os.path.join(repo_dir, ".git")):
        run(f'git -C "{repo_dir}" pull --quiet --ff-only')
    else:
        os.makedirs(CACHE, exist_ok=True)
        r = run(f'git clone --depth 1 --quiet "{site["repo"]}" "{repo_dir}"')
        if r.returncode != 0:
            print(f"  [clone 失败] {site['name']}: {r.stderr.strip()[:200]}")
            return None
    if site.get("git_history"):
        run(f'git -C "{repo_dir}" fetch --unshallow --quiet')
    return repo_dir


def _naive(dt):
    """去掉时区信息，统一为 naive datetime，避免比较报错。"""
    if dt is not None and dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt


def to_datetime(d):
    if d is None:
        return None
    if isinstance(d, datetime):
        return _naive(d)
    if isinstance(d, str):
        s = d.strip()
        if not s:
            return None
        try:
            return _naive(date_parser.parse(s))
        except Exception:
            try:
                return datetime.strptime(s[:10], "%Y-%m-%d")
            except Exception:
                return None
    return None


def parse_frontmatter(text):
    """解析 YAML Front Matter，返回 (meta, body)。"""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return meta, text[m.end():]


def resolve_date(relpath, meta, repo_dir):
    d = to_datetime(meta.get("date"))
    if d:
        return d
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", relpath)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    r = run(f'git -C "{repo_dir}" log -1 --format=%ci -- "{relpath}"')
    try:
        return datetime.strptime(r.stdout.strip()[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.min


def resolve_title(meta, body, fallback):
    t = meta.get("title")
    if t:
        return str(t).strip().strip('"')
    m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    if m:
        return m.group(1).strip()
    return fallback


def pick_latest(repo_dir, site):
    """扫描全部 md，按日期取最新，返回 (date, relpath, meta, body)。"""
    files = [f for f in glob.glob(os.path.join(repo_dir, site["pattern"]), recursive=True) if f.endswith(".md")]
    best = None
    for f in files:
        rel = os.path.relpath(f, repo_dir)
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        meta, body = parse_frontmatter(text)
        d = resolve_date(rel, meta, repo_dir) or datetime.min
        if best is None or d > best[0]:
            best = (d, rel, meta, body)
    return best


def save(name, title, date, author, source, source_file, body):
    os.makedirs(OUT, exist_ok=True)
    lines = [
        "---",
        f"title: {title}",
        f"date: {date}",
        f"author: {author}",
        f"source: {source}",
        f"source_file: {source_file}",
        "---",
        "",
        body.lstrip("\n"),
    ]
    with open(os.path.join(OUT, f"{name}.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    for site in SITES:
        print(f"[{site['name']}] ...")
        repo_dir = ensure_repo(site)
        if not repo_dir:
            continue
        best = pick_latest(repo_dir, site)
        if not best:
            print("  -> 未找到 markdown 文章，跳过")
            continue
        date, rel, meta, body = best
        title = resolve_title(meta, body, os.path.splitext(os.path.basename(rel))[0])
        author = meta.get("author") or meta.get("authors") or ""
        if isinstance(author, (list, tuple)):
            author = ", ".join(str(a) for a in author)
        assets_dir = os.path.join(OUT, f"{site['name']}_assets")
        body = image_utils.copy_images_from_repo(body, repo_dir, rel, assets_dir, f"{site['name']}_assets")
        save(site["name"], title, date.strftime("%Y-%m-%d"), author, site["home"], rel, body)
        print(f"  -> 最新: {title} ({date.strftime('%Y-%m-%d')})")
    print(f"\n完成。输出目录: {OUT}")


if __name__ == "__main__":
    main()