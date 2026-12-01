"""浅 clone 仓库读 Markdown。

只在「内容里没有日期、只能靠 git 提交时间判断新旧」的站点用（yang-yifan、mlc）。
日期解析只在整个仓库上跑一次 git log（--name-only 一次拿到所有文件的时间），
不对每个文件起一个 git 子进程。
"""

import glob
import os
import re
import subprocess

import yaml

from .. import config, images, text
from ..models import Article

CACHE = os.path.join(config.CACHE, "git")
HISTORY_SINCE = "3 years ago"
SKIP_NAMES = {"README.md", "index.md"}


def run(cmd, timeout=600):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)


def repo_dir(site):
    return os.path.join(CACHE, site["name"])


def prepare_repo(site):
    """浅克隆；已存在则更新。需要提交历史的站点只在首次 unshallow。"""
    d = repo_dir(site)
    if os.path.isdir(os.path.join(d, ".git")):
        if run(f'git -C "{d}" pull --quiet --ff-only').returncode != 0:
            # 远端改写过历史时 ff-only 会失败，直接对齐远端
            if run(f'git -C "{d}" fetch --quiet --depth 1 origin HEAD').returncode == 0:
                run(f'git -C "{d}" reset --hard --quiet FETCH_HEAD')
    else:
        os.makedirs(CACHE, exist_ok=True)
        r = run(f'git clone --depth 1 --quiet "{site["repo"]}" "{d}"')
        if r.returncode != 0:
            raise RuntimeError(f"clone 失败: {r.stderr.strip()[:200]}")

    if site.get("git_history") and os.path.isfile(os.path.join(d, ".git", "shallow")):
        run(f'git -C "{d}" fetch --unshallow --quiet', timeout=1800)
    return d


def git_dates(d):
    """一次 git log 拿到 {relpath: 最后提交时间戳}。"""
    r = run(f'git -C "{d}" log --diff-filter=AM --name-only --format=@@%ct --since="{HISTORY_SINCE}"',
            timeout=300)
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


def parse_frontmatter(md):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", md, re.DOTALL)
    if not m:
        return {}, md
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), md[m.end():]


def keep_file(site, rel):
    """排除索引页、章节首页、翻译副本。"""
    base = os.path.basename(rel)
    if base in SKIP_NAMES:
        return False
    for frag in site.get("exclude") or []:
        if frag in base:
            return False
    for d in site.get("exclude_dirs") or []:
        if rel.startswith(d) or f"/{d}" in rel:
            return False
    label = site.get("label")  # 只保留带该标签的译文；无后缀的视为原文
    if label:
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

        dt = text.to_datetime(meta.get("date"))
        if dt is None:
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", rel)
            if m:
                from datetime import datetime
                try:
                    dt = datetime(int(m[1]), int(m[2]), int(m[3]))
                except ValueError:
                    dt = None
        if dt is None and rel in dates:
            from datetime import datetime
            dt = datetime.fromtimestamp(dates[rel])

        title = str(meta.get("title") or "").strip().strip('"')
        if not title:
            m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
            title = m.group(1).strip() if m else os.path.splitext(os.path.basename(rel))[0]

        items.append({"key": rel, "date": dt, "title": title, "author": _author(meta)})

    # 日期相同（同一次提交里改的）再按路径排序，避免顺序随机
    from datetime import datetime
    items.sort(key=lambda i: (i["date"] or datetime.min, i["key"]), reverse=True)
    return items[: site.get("limit", 5)]


def _author(meta):
    a = meta.get("author") or meta.get("authors") or ""
    if isinstance(a, (list, tuple)):
        a = ", ".join(str(x) for x in a)
    return str(a)


def load(site, item, out_dir, assets_basename):
    d = repo_dir(site)
    with open(os.path.join(d, item["key"]), encoding="utf-8") as fh:
        _, body = parse_frontmatter(fh.read())

    body = images.copy_images_from_repo(
        body, d, item["key"], out_dir + "/" + assets_basename, assets_basename
    )
    slug = os.path.splitext(item["key"])[0].split("/", 1)[-1]
    return Article(
        site=site["name"], key=item["key"], title=item["title"],
        date=text.norm_date(item["date"]), author=item["author"],
        url=f'{site["home"].rstrip("/")}/{slug}', body=body,
    )
