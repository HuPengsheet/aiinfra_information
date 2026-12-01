#!/usr/bin/env python3
"""第一类的免 clone 变体：走 GitHub REST API + raw 取原始 Markdown。

原来 clone 这几个仓库要下 3G（vllm 2.1G、lmsys 736M、ezyang 180M），
而这些内容一篇文章只有十几 KB。这里改成：

    列目录（1 次 API） -> 按文件名/正文里的日期排序 -> 只取最新的几篇 raw

实测第一步 0.7s、每篇 0.5s，仓库缓存为零。

限流：GitHub 未认证 60 次/小时/IP，一个站点一次运行只占 1 次。
配了 GITHUB_TOKEN 环境变量就走 5000 次/小时。

配置见 sites.yaml（type: github）：
    github: owner/repo          必填
    branch: main                默认 main
    path / paths: 目录          列的目录，可以是列表
    url_base / url_style        拼文章原始链接（slug | filename | datepath）
"""

import os
import posixpath
import re

import common
import image_utils

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

_list_cache = {}


def _headers(accept):
    h = {"Accept": accept, "User-Agent": common.UA["User-Agent"]}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def list_dir(repo, path, branch):
    """列出仓库某个目录下的文件（一次 API 调用，结果在一次运行内缓存）。"""
    key = (repo, path, branch)
    if key in _list_cache:
        return _list_cache[key]
    r = common.fetch(f"{API}/repos/{repo}/contents/{path}?ref={branch}",
                     headers=_headers("application/vnd.github+json"))
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError(f"{repo}:{path} 不是目录")
    _list_cache[key] = data
    return data


def raw(repo, branch, path):
    """取文件原文。raw.githubusercontent.com 不占 API 配额。"""
    r = common.fetch(f"{RAW}/{repo}/{branch}/{path}", headers=_headers("*/*"))
    return r.text


# ---------------- 日期 / 链接 ----------------

def _date_from_name(name):
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", name)
    if not m:
        return None
    from datetime import datetime
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _article_url(site, path, date, meta):
    base = site.get("url_base", "").rstrip("/")
    name = posixpath.basename(path)
    stem = posixpath.splitext(name)[0]
    style = site.get("url_style", "filename")
    if style == "slug":          # vllm.ai/blog/<去掉日期前缀的 slug>
        slug = re.sub(r"^20\d{2}-\d{2}-\d{2}-", "", stem)
        return f"{base}/{slug}"
    if style == "datepath":      # blog.ezyang.com/YYYY/MM/<slug>/
        d = date
        return f"{base}/{d.strftime('%Y/%m')}/{stem}/" if d else f"{base}/{stem}/"
    return f"{base}/{stem}"      # lmsys.org/blog/<带日期的文件名>


# ---------------- discover ----------------

def discover(site):
    repo = site["github"]
    branch = site.get("branch", "main")
    dirs = site.get("paths") or [site["path"]]
    limit = site.get("limit", 5)

    files = []
    for d in dirs:
        for f in list_dir(repo, d, branch):
            if f.get("type") != "file" or not f["name"].endswith(".md"):
                continue
            if f["name"] in ("README.md", "index.md"):
                continue
            files.append(f["path"])

    items = []
    dated = []
    undated = []
    for p in files:
        d = _date_from_name(p)
        (dated if d else undated).append((p, d))

    for p, d in dated:
        items.append({"key": p, "path": p, "date": d})

    # 文件名没日期的（ezyang）：把文件拉下来看 front matter。
    # 目录已经按年切好，文件数很少，成本可控。
    for p, _ in undated[:60]:
        text = raw(repo, branch, p)
        meta, _body = parse_frontmatter(text)
        items.append({"key": p, "path": p,
                      "date": common.to_datetime(meta.get("date")),
                      "title": meta.get("title", "")})

    from datetime import datetime
    items.sort(key=lambda i: (i["date"] or datetime.min, i["path"]), reverse=True)
    return items[:limit]


def parse_frontmatter(text):
    import yaml
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[m.end():]


# ---------------- load ----------------

def load(site, item, out_dir, assets_basename):
    repo = site["github"]
    branch = site.get("branch", "main")
    text = raw(repo, branch, item["path"])
    meta, body = parse_frontmatter(text)

    title = str(meta.get("title") or item.get("title") or "").strip().strip('"')
    if not title:
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        title = m.group(1).strip() if m else posixpath.basename(item["path"])

    author = meta.get("author") or meta.get("authors") or ""
    if isinstance(author, (list, tuple)):
        author = ", ".join(str(a) for a in author)

    date = common.to_datetime(meta.get("date")) or item.get("date")
    assets_dir = os.path.join(out_dir, assets_basename)
    body = image_utils.download_images_from_repo(
        body, repo, branch, item["path"], assets_dir, assets_basename
    )

    return common.Article(
        site=site["name"],
        key=item["key"],
        title=title,
        date=common.norm_date(date),
        author=str(author),
        url=_article_url(site, item["path"], date, meta),
        body=body,
    )
