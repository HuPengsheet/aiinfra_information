"""静态站（源码私有）：feed 或 sitemap 定位文章，抓 HTML 抽正文。

feed 只给标题/摘要的站（如 modular）会自动回退到抓文章页；
页面有站点自带正文容器时用配置里的 content 选择器。
"""

import json
import os
import re
import xml.etree.ElementTree as ET

import feedparser
from bs4 import BeautifulSoup

from .. import http, markdown, text
from ..models import Article

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
THIN_BODY = 400  # 正文短于这个字符数就认为 feed 只给了摘要


# ---------------- feed ----------------

def _feed_items(site):
    d = feedparser.parse(http.fetch(site["feed"]).content)
    if not d.entries:
        raise RuntimeError(f'feed 无条目: {site["feed"]}')
    entries = sorted(
        d.entries,
        key=lambda e: e.get("published_parsed") or e.get("updated_parsed") or (0,) * 9,
        reverse=True,
    )
    return [{
        "key": e.get("link", "") or e.get("title", ""),
        "url": e.get("link", ""),
        "title": text.clean_title(e.get("title", "")),
        "date": text.to_datetime(e.get("published") or e.get("updated")),
        "author": e.get("author", ""),
        "_entry": e,
    } for e in entries[: site.get("limit", 10)]]


# ---------------- sitemap ----------------

def _sitemap_urls(sitemap_url, filter_str, depth=0):
    if depth > 2:
        return []
    root = ET.fromstring(http.fetch(sitemap_url).content)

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
        url = loc.text.strip()
        if filter_str and filter_str not in url:
            continue
        lastmod = node.find("sm:lastmod", NS)
        urls.append({"url": url,
                     "lastmod": text.to_datetime(lastmod.text) if lastmod is not None else None})
    return urls


def _sitemap_items(site):
    urls = _sitemap_urls(site["sitemap"], site.get("filter", ""))
    if not urls:
        raise RuntimeError(f'sitemap 无匹配 URL: {site["sitemap"]}')
    # 没有 lastmod 的站退回按 URL 里的日期排序，再退回 URL 本身
    urls.sort(key=lambda u: (u["lastmod"] or text.to_datetime(u["url"][-10:]) or text.to_datetime("1970-01-01"),
                             u["url"]), reverse=True)
    return [{
        "key": u["url"],
        "url": u["url"],
        "title": os.path.basename(u["url"].rstrip("/")).replace("-", " "),
        "date": u["lastmod"],
        "author": "",
    } for u in urls[: site.get("limit", 10)]]


def discover(site):
    return _feed_items(site) if site.get("feed") else _sitemap_items(site)


# ---------------- 页面元数据 ----------------

def extract_meta(html_text):
    """元数据提取链：JSON-LD -> og/article meta -> <title> -> 正文里的日期文本。"""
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

    def meta(prop=None, name=None):
        node = soup.find("meta", attrs={"property": prop}) if prop else soup.find("meta", attrs={"name": name})
        return node.get("content", "") if node else ""

    title = title or meta(prop="og:title")
    date = date or meta(prop="article:published_time") or meta(prop="og:published_time")
    if not title:
        t = soup.find("title")
        if t and t.string:
            title = t.string
    if not date:
        m = re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}", html_text) or re.search(
            r"(January|February|March|April|May|June|July|August|September|October|November|December)"
            r"\s+\d{1,2},?\s+20\d{2}", html_text)
        if m:
            date = m.group(0)
    return {"title": text.clean_title(title), "author": author, "date": date}


def _fetch_page(site, url, out_dir, assets_basename):
    """抓完整页面，返回 (meta, 正文)。"""
    r = http.fetch(url)
    meta = extract_meta(r.text)
    body = markdown.html_to_md(r.text, url, os.path.join(out_dir, assets_basename), assets_basename,
                               site.get("content"))
    return meta, body


# ---------------- load ----------------

def load(site, item, out_dir, assets_basename):
    entry = item.get("_entry")
    title, date, author = item["title"], item["date"], item["author"]
    body = ""

    if entry is not None:
        html = (entry.get("content") or [{}])[0].get("value", "") or entry.get("summary", "")
        body = markdown.html_to_md(html, item["url"], os.path.join(out_dir, assets_basename),
                                   assets_basename, site.get("content"), fragment=True)
        author = author or entry.get("author", "")

    # feed 只给了标题/摘要，回退抓文章页
    if len(body.strip()) < THIN_BODY and item["url"]:
        meta, page_body = _fetch_page(site, item["url"], out_dir, assets_basename)
        if len(page_body.strip()) > len(body.strip()):
            body = page_body
            title = title or meta["title"]
            author = author or meta["author"]
            date = date or text.to_datetime(meta["date"])

    if not title or title == item["url"]:
        meta, _ = _fetch_page(site, item["url"], out_dir, assets_basename)
        title = meta["title"] or os.path.basename(item["url"].rstrip("/"))

    return Article(
        site=site["name"], key=item["key"], title=text.clean_title(title),
        date=text.norm_date(date), author=author, url=item["url"], body=body,
    )
