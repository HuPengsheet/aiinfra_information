"""GitHub Releases：追踪底层库与框架的版本发版记录。

优先走 GitHub Releases API（能准确过滤 prerelease/draft，并直接拿原始 Markdown），
如果遇到未认证限流（403/429），自动回退到仓库公开的 releases.atom。

配置项：
  github              owner/repo
  limit               最多发现多少条候选（默认 5）
  include_prerelease  是否包含预发布版本（默认 false）
  exclude_tag         可选正则，过滤掉命中的 tag/标题（默认跳过 rc/alpha/beta/dev/nightly）
"""

import os
import re

import feedparser

from .. import http, markdown, text
from ..models import Article

API = "https://api.github.com"
DEFAULT_PRE_RE = re.compile(
    r"(?:^|[-._\s]|\d)(rc\d*|alpha\d*|beta\d*|dev\d*|nightly|preview)(?:$|[-._\s])", re.I
)


def _is_prerelease_tag(tag, title, site):
    if site.get("include_prerelease"):
        return False
    pattern = site.get("exclude_tag")
    rx = re.compile(pattern, re.I) if pattern else DEFAULT_PRE_RE
    return bool(rx.search(tag or "") or rx.search(title or ""))


def _discover_api(site):
    repo = site["github"]
    limit = site.get("limit", 5)
    per_page = min(100, max(limit * 4, 20))
    r = http.fetch(
        f"{API}/repos/{repo}/releases",
        params={"per_page": per_page},
        headers=http.github_headers(),
    )
    releases = r.json()
    if not isinstance(releases, list):
        raise RuntimeError(f"{repo} releases 返回异常")

    items = []
    for rel in releases:
        if rel.get("draft"):
            continue
        if not site.get("include_prerelease") and rel.get("prerelease"):
            continue
        tag = rel.get("tag_name") or ""
        name = (rel.get("name") or "").strip() or tag
        if _is_prerelease_tag(tag, name, site):
            continue
        url = rel.get("html_url") or f"https://github.com/{repo}/releases/tag/{tag}"
        author = (rel.get("author") or {}).get("login", "")
        dt = text.to_datetime(rel.get("published_at") or rel.get("created_at"))
        items.append({
            "key": url,
            "url": url,
            "tag": tag,
            "title": name,
            "date": dt,
            "author": author,
            "_body": rel.get("body") or "",
        })
        if len(items) >= limit:
            break
    return items


def _discover_atom(site):
    repo = site["github"]
    limit = site.get("limit", 5)
    atom_url = f"https://github.com/{repo}/releases.atom"
    d = feedparser.parse(http.fetch(atom_url).content)
    if not d.entries:
        raise RuntimeError(f"releases.atom 无条目: {atom_url}")

    items = []
    for e in d.entries:
        url = e.get("link", "")
        tag = url.rstrip("/").rsplit("/", 1)[-1] if url else ""
        title = (e.get("title") or "").strip() or tag
        if _is_prerelease_tag(tag, title, site):
            continue
        html = (e.get("content") or [{}])[0].get("value", "") or e.get("summary", "")
        dt = text.to_datetime(e.get("updated") or e.get("published"))
        items.append({
            "key": url or tag,
            "url": url,
            "tag": tag,
            "title": title,
            "date": dt,
            "author": e.get("author", ""),
            "_html": html,
        })
        if len(items) >= limit:
            break
    return items


def discover(site):
    try:
        items = _discover_api(site)
        if items:
            return items
    except Exception as e:
        # GitHub 未认证 60 次/小时限流时回退到公开 Atom feed
        msg = str(e)
        if not any(code in msg for code in ("403", "429")):
            raise
    return _discover_atom(site)


def load(site, item, out_dir, assets_basename):
    if "_body" in item:
        body = (item["_body"] or "").strip()
        if not body:
            body = f"Release `{item.get('tag') or item['title']}`: {item['url']}"
    else:
        body = markdown.html_to_md(
            item.get("_html", ""), item["url"],
            os.path.join(out_dir, assets_basename), assets_basename,
            fragment=True,
        )
        if not body.strip():
            body = f"Release `{item.get('tag') or item['title']}`: {item['url']}"

    return Article(
        site=site["name"],
        key=item["key"],
        title=item["title"],
        date=text.norm_date(item["date"]),
        author=item.get("author", ""),
        url=item["url"],
        body=body,
    )
