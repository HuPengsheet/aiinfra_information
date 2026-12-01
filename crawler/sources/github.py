"""GitHub 仓库（不 clone）：API 列目录 + raw 取原文。

clone 这几个仓库要下 3G（vllm 2.1G、lmsys 736M、ezyang 180M），
而一篇文章只有十几 KB。所以走：

    列目录（1 次 API） -> 按文件名/正文里的日期排序 -> 只取最新的几篇 raw

限流：未认证 60 次/小时/IP，一个站点一次运行只占 1 次。
配了 GITHUB_TOKEN 就是 5000 次/小时。

配置项：github / branch / path(s) / url_base / url_style
"""

import posixpath
import re
from datetime import datetime

import yaml

from .. import http, images, text
from ..models import Article

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

_list_cache = {}


def list_dir(repo, path, branch):
    """列出仓库某个目录下的文件（一次 API 调用，结果在一次运行内缓存）。"""
    key = (repo, path, branch)
    if key not in _list_cache:
        r = http.fetch(f"{API}/repos/{repo}/contents/{path}?ref={branch}",
                       headers=http.github_headers())
        data = r.json()
        if not isinstance(data, list):
            raise RuntimeError(f"{repo}:{path} 不是目录")
        _list_cache[key] = data
    return _list_cache[key]


def raw(repo, branch, path):
    """取文件原文。raw.githubusercontent.com 不占 API 配额。"""
    return http.fetch(f"{RAW}/{repo}/{branch}/{path}", headers=http.github_headers("*/*")).text


def parse_frontmatter(md):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", md, re.DOTALL)
    if not m:
        return {}, md
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), md[m.end():]


def _date_from_name(name):
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", name)
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _article_url(site, path, date):
    base = site.get("url_base", "").rstrip("/")
    stem = posixpath.splitext(posixpath.basename(path))[0]
    style = site.get("url_style", "filename")
    if style == "slug":          # vllm.ai/blog/<去掉日期前缀的 slug>
        slug = re.sub(r"^20\d{2}-\d{2}-\d{2}-", "", stem)
        return f"{base}/{slug}"
    if style == "datepath":      # blog.ezyang.com/YYYY/MM/<slug>/
        return f"{base}/{date.strftime('%Y/%m')}/{stem}/" if date else f"{base}/{stem}/"
    return f"{base}/{stem}"      # lmsys.org/blog/<带日期的文件名>


def discover(site):
    repo = site["github"]
    branch = site.get("branch", "main")
    dirs = site.get("paths") or [site["path"]]

    files = []
    for d in dirs:
        for f in list_dir(repo, d, branch):
            if f.get("type") != "file" or not f["name"].endswith(".md"):
                continue
            if f["name"] in ("README.md", "index.md"):
                continue
            files.append(f["path"])

    items = []
    undated = []
    for p in files:
        d = _date_from_name(p)
        if d:
            items.append({"key": p, "path": p, "date": d})
        else:
            undated.append(p)

    # 文件名没日期的（ezyang）：把文件拉下来看 front matter。
    # 目录已经按年切好，文件数很少，成本可控。
    for p in undated[:60]:
        meta, _ = parse_frontmatter(raw(repo, branch, p))
        items.append({"key": p, "path": p,
                      "date": text.to_datetime(meta.get("date")),
                      "title": meta.get("title", "")})

    items.sort(key=lambda i: (i["date"] or datetime.min, i["path"]), reverse=True)
    return items[: site.get("limit", 5)]


def load(site, item, out_dir, assets_basename):
    repo = site["github"]
    branch = site.get("branch", "main")
    meta, body = parse_frontmatter(raw(repo, branch, item["path"]))

    title = str(meta.get("title") or item.get("title") or "").strip().strip('"')
    if not title:
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        title = m.group(1).strip() if m else posixpath.basename(item["path"])

    author = meta.get("author") or meta.get("authors") or ""
    if isinstance(author, (list, tuple)):
        author = ", ".join(str(a) for a in author)

    date = text.to_datetime(meta.get("date")) or item.get("date")
    body = images.download_images_from_repo(
        body, repo, branch, item["path"],
        out_dir + "/" + assets_basename, assets_basename,
    )

    return Article(
        site=site["name"], key=item["key"], title=title,
        date=text.norm_date(date), author=str(author),
        url=_article_url(site, item["path"], date), body=body,
    )
