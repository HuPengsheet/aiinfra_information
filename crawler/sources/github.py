"""GitHub 仓库（不 clone）：API 列目录 + raw 取原文。

clone 这几个仓库要下 3G（vllm 2.1G、lmsys 736M、ezyang 180M），
而一篇文章只有十几 KB。所以走：

    列目录（1 次 API） -> 按文件名/正文里的日期排序 -> 只取最新的几篇 raw

限流：未认证 60 次/小时/IP，一个站点一次运行只占 1 次。
配了 GITHUB_TOKEN 就是 5000 次/小时。

配置项：
  github / branch / path(s) / url_base
  url_style      文章链接拼法：filename（默认）| slug | datepath | blob
  order          numbered 表示文件名里的序号就是顺序（如 blogNN_），按序号取最新
  date_source    文件名和 front matter 都没日期时：frontmatter（默认）| commit | none
"""

import json
import posixpath
import re
from datetime import datetime

import yaml

from .. import http, images, text
from ..models import Article

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

_list_cache = {}


def _find_tree_items(obj):
    """在 GitHub 目录页内嵌 JSON 里递归找出文件列表。页面结构会变，按形状找。"""
    if isinstance(obj, dict):
        tree = obj.get("tree")
        if isinstance(tree, dict) and isinstance(tree.get("items"), list):
            return tree["items"]
        for v in obj.values():
            found = _find_tree_items(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_tree_items(v)
            if found:
                return found
    return None


def _list_from_html(repo, path, branch):
    """不占 API 配额：解析 github.com/<repo>/tree/<branch>/<path> 的内嵌 JSON。"""
    html = http.fetch(f"https://github.com/{repo}/tree/{branch}/{path}",
                      headers={"User-Agent": http.USER_AGENT, "Accept": "text/html"}).text
    m = re.search(r'<script type="application/json" data-target="react-app\.embeddedData">(.*?)</script>',
                  html, re.S)
    if not m:
        raise RuntimeError("目录页结构无法解析")
    items = _find_tree_items(json.loads(m.group(1)))
    if not items:
        raise RuntimeError("目录页没有文件列表")
    return [{
        "type": "dir" if it.get("contentType") == "directory" else "file",
        "name": it["name"],
        "path": it.get("path") or f"{path}/{it['name']}",
    } for it in items if it.get("name")]


def list_dir(repo, path, branch):
    """列出仓库某个目录下的文件（一次 API 调用，结果在一次运行内缓存）。

    API 限流（未认证 60 次/小时）时回退到目录页 HTML，这条路径不占配额。
    """
    key = (repo, path, branch)
    if key in _list_cache:
        return _list_cache[key]
    try:
        r = http.fetch(f"{API}/repos/{repo}/contents/{path}?ref={branch}",
                       headers=http.github_headers())
        data = r.json()
        if not isinstance(data, list):
            raise RuntimeError(f"{repo}:{path} 不是目录")
    except Exception as e:
        try:
            data = _list_from_html(repo, path, branch)
        except Exception:
            raise e from None
    _list_cache[key] = data
    return data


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
    name = posixpath.basename(path)
    stem = posixpath.splitext(name)[0]
    style = site.get("url_style", "filename")
    if style == "slug":          # vllm.ai/blog/<去掉日期前缀的 slug>
        slug = re.sub(r"^20\d{2}-\d{2}-\d{2}-", "", stem)
        return f"{base}/{slug}"
    if style == "datepath":      # blog.ezyang.com/YYYY/MM/<slug>/
        return f"{base}/{date.strftime('%Y/%m')}/{stem}/" if date else f"{base}/{stem}/"
    if style == "blob":          # github.com/<repo>/blob/<branch>/<path>
        return f"{base}/{name}"
    return f"{base}/{stem}"      # lmsys.org/blog/<带日期的文件名>


def _number_key(path):
    """blog37_xxx.md -> 37。文件名里的序号就是发布顺序。"""
    m = re.match(r"[^\d]*(\d+)", posixpath.basename(path))
    return int(m[1]) if m else 0


def _title_from_name(path):
    """blog37_DeCo_Attention_Foo.md -> DeCo Attention Foo"""
    stem = posixpath.splitext(posixpath.basename(path))[0]
    return re.sub(r"^[a-zA-Z]*\d+[_-]", "", stem).replace("_", " ").replace("-", " ").strip()


def last_commit_date(repo, path, branch):
    """文件最后一次提交时间。只对真正要落盘的几篇调用，一篇一次 API。

    查不到（限流、无权限）就返回 None，不影响抓取本身。
    """
    try:
        r = http.fetch(f"{API}/repos/{repo}/commits",
                       params={"path": path, "sha": branch, "per_page": 1},
                       headers=http.github_headers())
        data = r.json()
        if not isinstance(data, list) or not data:
            return None
        commit = data[0].get("commit") or {}
        return text.to_datetime((commit.get("committer") or {}).get("date")
                                or (commit.get("author") or {}).get("date"))
    except Exception:
        return None


def discover(site):
    repo = site["github"]
    branch = site.get("branch", "main")
    limit = site.get("limit", 5)
    dirs = site.get("paths") or [site["path"]]
    # 没有日期时怎么办：frontmatter（默认，拉文件看头）| commit（查提交时间）| none
    date_source = site.get("date_source", "frontmatter")

    files = []
    for d in dirs:
        for f in list_dir(repo, d, branch):
            if f.get("type") != "file" or not f["name"].endswith(".md"):
                continue
            if f["name"] in ("README.md", "index.md"):
                continue
            files.append(f["path"])

    items, undated = [], []
    for p in files:
        d = _date_from_name(p)
        if d:
            items.append({"key": p, "path": p, "date": d})
        else:
            undated.append(p)

    if site.get("order") == "numbered":
        # 文件名里的序号即顺序（如 blogNN_），直接按序号取最新，不用读文件内容
        undated.sort(key=_number_key, reverse=True)
        for p in undated[:limit]:
            dt = last_commit_date(repo, p, branch) if date_source == "commit" else None
            items.append({"key": p, "path": p, "date": dt, "title": _title_from_name(p)})
    elif date_source == "frontmatter":
        # 文件名没日期的（ezyang）：把文件拉下来看 front matter。
        # 目录已经按年切好，文件数很少，成本可控。
        for p in undated[:60]:
            meta, _ = parse_frontmatter(raw(repo, branch, p))
            items.append({"key": p, "path": p,
                          "date": text.to_datetime(meta.get("date")),
                          "title": meta.get("title", "")})

    items.sort(key=lambda i: (i["date"] or datetime.min, _number_key(i["path"]), i["path"]),
               reverse=True)
    return items[:limit]


def load(site, item, out_dir, assets_basename):
    repo = site["github"]
    branch = site.get("branch", "main")
    meta, body = parse_frontmatter(raw(repo, branch, item["path"]))
    # 去掉文件开头的 SPDX 许可注释块
    body = re.sub(r"^\s*(<!--.*?-->\s*)+", "", body, flags=re.DOTALL)

    title = str(meta.get("title") or "").strip().strip('"')
    if not title:
        # 正文里的 H1 比文件名推出来的标题准确
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        title = m.group(1).strip() if m else ""
    if not title:
        title = item.get("title") or posixpath.basename(item["path"])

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
