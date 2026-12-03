"""静态站（源码私有）：feed 或 sitemap 定位文章，抓 HTML 抽正文。

feed 只给标题/摘要的站（如 modular）会自动回退到抓文章页；
页面有站点自带正文容器时用配置里的 content 选择器。
"""

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

from .. import http, markdown, text
from ..models import Article

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
THIN_BODY = 400  # 正文短于这个字符数就认为 feed 只给了摘要


# ---------------- feed ----------------

def _strip_site_suffix(site, title):
    """去掉标题尾部的站点名（如 dramx 的「-全球半导体观察」）。"""
    for suffix in site.get("strip_title") or []:
        if title.endswith(suffix):
            return title[: -len(suffix)].strip()
    return title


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
    # 要过滤时多拿一些候选，否则过滤完可能一篇不剩
    take = max(limit * 8, 60) if keywords else limit
    items = [{
        "key": e.get("link", "") or e.get("title", ""),
        "url": e.get("link", ""),
        "title": text.clean_title(e.get("title", "")),
        "date": text.to_datetime(e.get("published") or e.get("updated")),
        "author": e.get("author", ""),
        "_entry": e,
    } for e in entries[:take]]
    if keywords:
        items = [i for i in items
                 if text.keyword_hit(keywords, i["title"], text.strip_html(_entry_text(i["_entry"])))]
    return items[:limit]


def _entry_text(entry):
    return entry.get("summary", "") or "".join(c.get("value", "") for c in entry.get("content") or [])


# ---------------- sitemap ----------------

def _decode_response(r):
    """修复未声明 charset 时 requests 默认按 ISO-8859-1 解码导致的 UTF-8 乱码。"""
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "latin-1", "latin1"):
        r.encoding = r.apparent_encoding or "utf-8"
    return r.text


def _date_from_url(url):
    """从 URL 中提取日期，支持 YYYY-MM-DD 和 DeepSeek 的 newsYYMMDD 形式。"""
    m = re.search(r"(20\d{2})[-/](\d{2})[-/](\d{2})", url)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    m = re.search(r"/news(2\d)(\d{2})(\d{2})(?:/|$)", url)
    if m:
        try:
            return datetime(2000 + int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    return text.to_datetime(url[-10:])


def _sitemap_urls(sitemap_url, filter_str, exclude=None, url_regex=None, depth=0):
    if depth > 2:
        return []
    root = ET.fromstring(http.fetch(sitemap_url).content)

    # sitemapindex：展开子 sitemap
    children = root.findall("sm:sitemap/sm:loc", NS)
    if children:
        urls = []
        for loc in children:
            if loc.text:
                urls += _sitemap_urls(loc.text.strip(), filter_str, exclude, url_regex, depth + 1)
        return urls

    exclude = exclude or []
    rx = re.compile(url_regex) if url_regex else None
    urls = []
    for node in root.findall("sm:url", NS):
        loc = node.find("sm:loc", NS)
        if loc is None or not loc.text:
            continue
        url = loc.text.strip()
        if filter_str:
            if filter_str not in url or url.rstrip("/").endswith(filter_str.rstrip("/")):
                continue
        if rx and not rx.search(url):
            continue
        if any(ex in url for ex in exclude):
            continue
        lastmod = node.find("sm:lastmod", NS)
        urls.append({"url": url,
                     "lastmod": text.to_datetime(lastmod.text) if lastmod is not None else None})
    return urls


def _sitemap_items(site):
    urls = _sitemap_urls(site["sitemap"], site.get("filter", ""), site.get("exclude"),
                         site.get("url_regex"))
    if not urls:
        raise RuntimeError(f'sitemap 无匹配 URL: {site["sitemap"]}')
    # 没有 lastmod 的站退回按 URL 里的日期排序，再退回 URL 本身
    for u in urls:
        u["date"] = u["lastmod"] or _date_from_url(u["url"])
    urls.sort(key=lambda u: (u["date"] or datetime(1970, 1, 1), u["url"]), reverse=True)

    limit = site.get("limit", 10)
    keywords = site.get("keywords")
    items = [{
        "key": u["url"],
        "url": u["url"],
        "title": os.path.basename(u["url"].rstrip("/")).replace("-", " "),
        "date": u["date"],
        "author": "",
    } for u in urls[: max(limit * 8, 60) if keywords else limit]]
    if keywords:
        items = [i for i in items if text.keyword_hit(keywords, i["title"], i["url"])]
    items = items[:limit]

    # URL 是数字 ID 的站（如 dramx 的 /News/IC/20261203-41558.html），
    # 拿页面真实标题；顺便缓存正文，load 时不必再抓一次。
    if site.get("title_from_page"):
        for it in items:
            try:
                r = http.fetch(it["url"])
                html_text = _decode_response(r)
                meta = extract_meta(html_text)
                it["_page_html"] = html_text
                it["_page_meta"] = meta
                it["title"] = _strip_site_suffix(site, meta["title"] or it["title"])
                # URL 里的日期更可靠（页面里的日期常是推荐位/免责声明里的旧日期）
                it["date"] = it["date"] or text.to_datetime(meta["date"])
                it["author"] = meta["author"]
            except Exception:
                pass
    return items


def _page_items(site):
    """单页版本追踪（如 CUDA Toolkit Release Notes）：从页面标题提取版本号作为去重 key。"""
    url = site["page"]
    r = http.fetch(url)
    html_text = _decode_response(r)
    meta = extract_meta(html_text)
    title = meta["title"] or site["name"]
    version = ""
    if site.get("version_regex"):
        m = re.search(site["version_regex"], html_text)
        if m:
            version = re.sub(r"\s+", "-", m.group(0).strip())
            title = m.group(0).strip() + " Release Notes"
    key = f"{url}#{version}" if version else url
    dt = (
        text.to_datetime(meta["date"])
        or text.to_datetime(r.headers.get("Last-Modified"))
        or datetime.now()
    )
    return [{
        "key": key,
        "url": url,
        "title": title,
        "date": dt,
        "author": meta["author"],
        "_page_html": html_text,
        "_page_meta": meta,
    }]


def _index_items(site):
    """无 RSS/Sitemap 的博客：从列表页按正则提取文章链接（保留页面原有新到旧顺序）。"""
    base = site["index"]
    r = http.fetch(base)
    soup = BeautifulSoup(_decode_response(r), "lxml")
    rx = re.compile(site["link_regex"])
    exclude = site.get("exclude") or []
    seen_urls, items = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not rx.search(href):
            continue
        url = urljoin(base, href)
        if any(ex in url for ex in exclude) or url in seen_urls:
            continue
        seen_urls.add(url)
        title = a.get_text(" ", strip=True) or os.path.basename(url.rstrip("/")).replace("-", " ")
        items.append({
            "key": url,
            "url": url,
            "title": title,
            "date": _date_from_url(url),
            "author": "",
        })
        if len(items) >= site.get("limit", 10):
            break
    if not items:
        raise RuntimeError(f'列表页无匹配链接: {base}')
    return items


def discover(site):
    if site.get("page"):
        return _page_items(site)
    if site.get("index"):
        return _index_items(site)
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
    html_text = _decode_response(r)
    meta = extract_meta(html_text)
    body = markdown.html_to_md(html_text, url, os.path.join(out_dir, assets_basename), assets_basename,
                               site.get("content"))
    return meta, body


# ---------------- load ----------------

def load(site, item, out_dir, assets_basename):
    if "_page_html" in item:
        body = markdown.html_to_md(
            item["_page_html"], item["url"],
            os.path.join(out_dir, assets_basename), assets_basename,
            site.get("content"),
        )
        return Article(
            site=site["name"], key=item["key"], title=item["title"],
            date=text.norm_date(item["date"]), author=item.get("author", ""),
            url=item["url"], body=body,
        )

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
            # sitemap 模式下 discover 只有 URL 猜出的假标题，优先用页面真实标题
            title = (meta["title"] or title) if entry is None else (title or meta["title"])
            author = author or meta["author"]
            date = date or text.to_datetime(meta["date"])

    if not title or title == item["url"]:
        meta, _ = _fetch_page(site, item["url"], out_dir, assets_basename)
        title = meta["title"] or os.path.basename(item["url"].rstrip("/"))

    return Article(
        site=site["name"], key=item["key"], title=text.clean_title(_strip_site_suffix(site, title)),
        date=text.norm_date(date), author=author, url=item["url"], body=body,
    )
