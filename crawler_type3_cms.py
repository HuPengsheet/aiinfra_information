#!/usr/bin/env python3
"""第三类博客：富文本 CMS / 平台，走官方 API 或 feed，不硬抓 HTML。

  colfax / nvidia developer  -> WordPress REST API
  cudaforfun / chipsandcheese -> Substack RSS

站点配置见 sites.yaml（type: cms）。
"""

import html as html_mod
import os

import feedparser

import common


def _wp_items(site):
    limit = site.get("limit", 10)
    r = common.fetch(site["api"], params={"per_page": limit, "_embed": 1})
    posts = r.json()
    if not isinstance(posts, list) or not posts:
        raise RuntimeError(f'API 无文章: {site["api"]}')
    out = []
    for p in posts:
        author = ""
        if (p.get("_embedded") or {}).get("author"):
            author = p["_embedded"]["author"][0].get("name", "")
        out.append({
            "key": p.get("link") or str(p.get("id")),
            "url": p.get("link", ""),
            "title": html_mod.unescape(p.get("title", {}).get("rendered", "")),
            "date": common.to_datetime(p.get("date")),
            "author": author,
            "_html": p.get("content", {}).get("rendered", ""),
        })
    return out


def _feed_items(site):
    r = common.fetch(site["feed"])
    d = feedparser.parse(r.content)
    if not d.entries:
        raise RuntimeError(f'feed 无条目: {site["feed"]}')
    entries = sorted(
        d.entries,
        key=lambda e: e.get("published_parsed") or e.get("updated_parsed") or (0,) * 9,
        reverse=True,
    )
    out = []
    for e in entries[: site.get("limit", 10)]:
        html = (e.get("content") or [{}])[0].get("value", "") or e.get("summary", "")
        out.append({
            "key": e.get("link", "") or e.get("title", ""),
            "url": e.get("link", ""),
            "title": e.get("title", ""),
            "date": common.to_datetime(e.get("published") or e.get("updated")),
            "author": e.get("author", ""),
            "_html": html,
        })
    return out


def discover(site):
    if site.get("api"):
        return _wp_items(site)
    return _feed_items(site)


def load(site, item, out_dir, assets_basename):
    body = common.html_to_md(
        item.get("_html", ""),
        item["url"],
        os.path.join(out_dir, assets_basename),
        assets_basename,
        site.get("content"),
        fragment=True,  # API/feed 给的是正文片段，不是完整页面
    )
    title, date, author = item["title"], item["date"], item["author"]

    # 有些 Substack 条目正文只有一句「Subscribe now」，回退到抓文章页
    if len(body.strip()) < 400 and item["url"]:
        from crawler_type2_static import extract_meta

        r = common.fetch(item["url"])
        page = common.html_to_md(r.text, item["url"], os.path.join(out_dir, assets_basename),
                                 assets_basename, site.get("content"))
        if len(page.strip()) > len(body.strip()):
            body = page
            meta = extract_meta(r.text)
            title = title or meta["title"]
            author = author or meta["author"]
            date = date or meta["date"]

    return common.Article(
        site=site["name"],
        key=item["key"],
        title=common.clean_title(title),
        date=common.norm_date(date),
        author=author,
        url=item["url"],
        body=body,
    )
