#!/usr/bin/env python3
"""第二类博客：静态站（源码私有或托管平台）。

discover: feed 取条目；没有 feed 的走 sitemap（支持 sitemapindex 嵌套）。
load:     feed 正文过短（只给标题/摘要的站，如 modular）时回退到抓文章页，
          正文优先用站点自带的 CSS 选择器，其次 trafilatura。

站点配置见 sites.yaml（type: static）。
"""

import os
import xml.etree.ElementTree as ET

import feedparser

import common

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


# ---------------- discover ----------------

def _feed_entries(site):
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
        out.append({
            "key": e.get("link", "") or e.get("title", ""),
            "url": e.get("link", ""),
            "title": common.clean_title(e.get("title", "")),
            "date": common.to_datetime(e.get("published") or e.get("updated")),
            "author": e.get("author", ""),
            "_entry": e,
        })
    return out


def _sitemap_urls(sitemap_url, filter_str, depth=0):
    if depth > 2:
        return []
    root = ET.fromstring(common.fetch(sitemap_url).content)

    # sitemapindex：展开子 sitemap
    children = root.findall("sm:sitemap/sm:loc", NS)
    if children:
        urls = []
        for loc in children:
            if loc.text:
                urls += _sitemap_urls(loc.text.strip(), filter_str, depth + 1)
        return urls

    urls = []
    for node in root.findall("sm:url", NS):
        loc = node.find("sm:loc", NS)
        if loc is None or not loc.text:
            continue
        text = loc.text.strip()
        if filter_str and filter_str not in text:
            continue
        lastmod = node.find("sm:lastmod", NS)
        urls.append({
            "url": text,
            "lastmod": common.to_datetime(lastmod.text) if lastmod is not None else None,
        })
    return urls


def _sitemap_items(site):
    urls = _sitemap_urls(site["sitemap"], site.get("filter", ""))
    if not urls:
        raise RuntimeError(f'sitemap 无匹配 URL: {site["sitemap"]}')
    # 没有 lastmod 的站退回按 URL 里的日期排序，再退回 URL 本身
    urls.sort(
        key=lambda u: (u["lastmod"] or common.to_datetime(u["url"][-10:]) or common.to_datetime("1970-01-01"), u["url"]),
        reverse=True,
    )
    out = []
    for u in urls[: site.get("limit", 10)]:
        out.append({
            "key": u["url"],
            "url": u["url"],
            "title": os.path.basename(u["url"].rstrip("/")).replace("-", " "),
            "date": u["lastmod"],
            "author": "",
        })
    return out


def discover(site):
    if site.get("feed"):
        return _feed_entries(site)
    return _sitemap_items(site)


# ---------------- load ----------------

def _page(site, url, out_dir, assets_basename):
    r = common.fetch(url)
    meta = extract_meta(r.text)
    body = common.html_to_md(r.text, url, os.path.join(out_dir, assets_basename), assets_basename, site.get("content"))
    return meta, body


def extract_meta(html_text):
    """元数据提取链：JSON-LD -> og/article meta -> <title> -> 正文里的日期文本。"""
    import json
    import re

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "lxml")
    title = author = date = ""

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        for d in data if isinstance(data, list) else [data]:
            if not isinstance(d, dict):
                continue
            title = title or d.get("headline", "")
            date = date or d.get("datePublished", "")
            if not author:
                a = d.get("author")
                if isinstance(a, dict):
                    author = a.get("name", "")
                elif isinstance(a, list) and a and isinstance(a[0], dict):
                    author = a[0].get("name", "")

    def meta_content(prop=None, name=None):
        node = soup.find("meta", attrs={"property": prop}) if prop else soup.find("meta", attrs={"name": name})
        return node.get("content", "") if node else ""

    title = title or meta_content(prop="og:title")
    date = date or meta_content(prop="article:published_time") or meta_content(prop="og:published_time")
    if not title:
        t = soup.find("title")
        if t and t.string:
            title = t.string
    if not date:
        m = re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}", html_text) or re.search(
            r"(January|February|March|April|May|June|July|August|September|October|November|December)"
            r"\s+\d{1,2},?\s+20\d{2}",
            html_text,
        )
        if m:
            date = m.group(0)
    return {"title": common.clean_title(title), "author": author, "date": date}


def load(site, item, out_dir, assets_basename):
    e = item.get("_entry")
    title, date, author = item["title"], item["date"], item["author"]
    body = ""

    if e is not None:
        html = (e.get("content") or [{}])[0].get("value", "") or e.get("summary", "")
        body = common.html_to_md(html, item["url"], os.path.join(out_dir, assets_basename),
                                 assets_basename, site.get("content"), fragment=True)
        author = author or e.get("author", "")

    # feed 只给了标题/摘要，正文太短就回退抓文章页
    if len(body.strip()) < 400 and item["url"]:
        meta, page_body = _page(site, item["url"], out_dir, assets_basename)
        if len(page_body.strip()) > len(body.strip()):
            body = page_body
            title = title or meta["title"]
            author = author or meta["author"]
            date = date or common.to_datetime(meta["date"])

    if not title or title == item["url"]:
        meta, _ = _page(site, item["url"], out_dir, assets_basename)
        title = meta["title"] or os.path.basename(item["url"].rstrip("/"))

    return common.Article(
        site=site["name"],
        key=item["key"],
        title=common.clean_title(title),
        date=common.norm_date(date),
        author=author,
        url=item["url"],
        body=body,
    )
