"""富文本 CMS / 平台：走官方 API 或 feed，不硬抓 HTML。

WordPress 站走 REST API，Substack 走 RSS。正文过短（有些 Substack 条目
只有一句 "Subscribe now"）时回退抓文章页。
"""

import html as html_mod
import os

import feedparser

from .. import http, markdown, text
from ..models import Article

THIN_BODY = 400


def _wp_items(site):
    posts = http.fetch(site["api"], params={"per_page": site.get("limit", 10), "_embed": 1}).json()
    if not isinstance(posts, list) or not posts:
        raise RuntimeError(f'API 无文章: {site["api"]}')
    items = []
    for p in posts:
        embedded = p.get("_embedded") or {}
        author = embedded["author"][0].get("name", "") if embedded.get("author") else ""
        items.append({
            "key": p.get("link") or str(p.get("id")),
            "url": p.get("link", ""),
            "title": html_mod.unescape(p.get("title", {}).get("rendered", "")),
            "date": text.to_datetime(p.get("date")),
            "author": author,
            "_html": p.get("content", {}).get("rendered", ""),
        })
    return items


def _feed_items(site):
    d = feedparser.parse(http.fetch(site["feed"]).content)
    if not d.entries:
        raise RuntimeError(f'feed 无条目: {site["feed"]}')
    entries = sorted(
        d.entries,
        key=lambda e: e.get("published_parsed") or e.get("updated_parsed") or (0,) * 9,
        reverse=True,
    )
    limit = site.get("limit", 10)
    keywords = site.get("keywords")
    take = max(limit * 8, 60) if keywords else limit
    items = [{
        "key": e.get("link", "") or e.get("title", ""),
        "url": e.get("link", ""),
        "title": e.get("title", ""),
        "date": text.to_datetime(e.get("published") or e.get("updated")),
        "author": e.get("author", ""),
        "_html": (e.get("content") or [{}])[0].get("value", "") or e.get("summary", ""),
    } for e in entries[:take]]
    if keywords:
        items = [i for i in items
                 if text.keyword_hit(keywords, i["title"], text.strip_html(i["_html"]))]
    return items[:limit]


def discover(site):
    return _wp_items(site) if site.get("api") else _feed_items(site)


def load(site, item, out_dir, assets_basename):
    body = markdown.html_to_md(
        item.get("_html", ""), item["url"], os.path.join(out_dir, assets_basename),
        assets_basename, site.get("content"), fragment=True,
    )
    title, date, author = item["title"], item["date"], item["author"]

    if len(body.strip()) < THIN_BODY and item["url"]:
        from .static import extract_meta  # 只在这里用，避免顶层循环导入

        r = http.fetch(item["url"])
        page = markdown.html_to_md(r.text, item["url"], os.path.join(out_dir, assets_basename),
                                   assets_basename, site.get("content"))
        if len(page.strip()) > len(body.strip()):
            meta = extract_meta(r.text)
            body = page
            title = title or meta["title"]
            author = author or meta["author"]
            date = date or meta["date"]

    return Article(
        site=site["name"], key=item["key"], title=text.clean_title(title),
        date=text.norm_date(date), author=author, url=item["url"], body=body,
    )
