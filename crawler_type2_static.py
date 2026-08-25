#!/usr/bin/env python3
"""第二类博客抓取：静态站（源码私有/托管平台）。

通过 feed 或 sitemap 定位最新文章，抓 HTML 后抽取正文与元数据，并下载正文图片。
元数据提取链：JSON-LD -> meta(og/article) -> <title> -> 正文日期文本。

覆盖站点：
  veitner(Bearblog)                -> Atom feed
  modular(Astro)                   -> RSS feed
  leimao(Hexo) / aleksagordic(Next.js) -> sitemap.xml + 页面抽取

依赖：requests, feedparser, trafilatura, lxml, bs4, python-dateutil
用法：python3 crawler_type2_static.py
产出：output/type2/<name>.md + output/type2/<name>_assets/ 图片
"""

import os
import re
import xml.etree.ElementTree as ET

import feedparser
import requests
import trafilatura
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

import image_utils

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "output", "type2")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 25

SITES = [
    {"name": "veitner", "type": "feed", "feed": "https://veitner.bearblog.dev/feed/"},
    {"name": "modular", "type": "feed", "feed": "https://www.modular.com/blog/rss.xml"},
    {"name": "leimao", "type": "sitemap", "sitemap": "https://leimao.github.io/sitemap.xml", "filter": "/blog/"},
    {"name": "aleksagordic", "type": "sitemap", "sitemap": "https://www.aleksagordic.com/sitemap.xml", "filter": "/blog/"},
]


def norm_date(s):
    if not s:
        return ""
    try:
        return date_parser.parse(s).strftime("%Y-%m-%d")
    except Exception:
        return s


def clean_title(t):
    t = (t or "").strip()
    if not t:
        return t
    parts = t.split(" - ")
    if len(parts) > 1 and len(parts[-1]) <= 25:
        t = " - ".join(parts[:-1])
    if ": " in t:
        head, rest = t.split(": ", 1)
        if len(head) <= 25 and head.isascii():
            t = rest
    return t.strip()


def html_to_md_with_images(html, base_url, assets_dir, assets_basename):
    """下载 HTML 正文里的图片，抽取正文并还原图片占位符。"""
    new_html, mapping = image_utils.download_images_from_html(html, base_url, assets_dir)
    try:
        md = trafilatura.extract(new_html, output_format="markdown", include_comments=False)
        if md and md.strip():
            return image_utils.restore_tokens(md.strip(), mapping, assets_basename)
    except Exception:
        pass
    text = BeautifulSoup(new_html, "lxml").get_text("\n", strip=True)
    return image_utils.restore_tokens(text, mapping, assets_basename)


def extract_meta(html_text):
    soup = BeautifulSoup(html_text, "lxml")
    title = author = date = ""

    for script in soup.find_all("script", type="application/ld+json"):
        import json
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        for d in (data if isinstance(data, list) else [data]):
            if not isinstance(d, dict):
                continue
            if not title and d.get("headline"):
                title = d["headline"]
            if not date and d.get("datePublished"):
                date = d["datePublished"]
            if not author:
                a = d.get("author")
                if isinstance(a, dict):
                    author = a.get("name", "")
                elif isinstance(a, list) and a and isinstance(a[0], dict):
                    author = a[0].get("name", "")

    def meta_content(prop=None, name=None):
        node = soup.find("meta", attrs={"property": prop}) if prop else soup.find("meta", attrs={"name": name})
        return node.get("content", "") if node else ""

    if not title:
        title = meta_content(prop="og:title")
    if not date:
        date = meta_content(prop="article:published_time") or meta_content(prop="og:published_time")
    if not title:
        t = soup.find("title")
        if t and t.string:
            title = t.string
    if not date:
        m = re.search(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}", html_text)
        if m:
            date = m.group(0)
        else:
            m = re.search(
                r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+20\d{2}",
                html_text,
            )
            if m:
                date = m.group(0)
    return {"title": clean_title(title), "author": author, "date": date}


def fetch(url):
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r


def latest_from_feed(feed_url):
    d = feedparser.parse(feed_url)
    if not d.entries:
        raise RuntimeError("feed 无条目")
    entries = sorted(
        d.entries,
        key=lambda e: e.get("published_parsed") or e.get("updated_parsed") or (0,) * 9,
        reverse=True,
    )
    return entries[0]


def feed_article(feed_url, name):
    e = latest_from_feed(feed_url)
    base_url = e.get("link", "")
    html = ""
    if e.get("content"):
        html = e["content"][0].get("value", "")
    elif e.get("summary"):
        html = e.get("summary", "")
    assets_dir = os.path.join(OUT, f"{name}_assets")
    body = html_to_md_with_images(html, base_url, assets_dir, f"{name}_assets")
    return {
        "title": clean_title(e.get("title", "")),
        "date": norm_date(e.get("published") or e.get("updated") or ""),
        "author": e.get("author", ""),
        "body": body,
        "url": base_url,
    }


def latest_from_sitemap(sitemap_url, filter_str):
    xml = fetch(sitemap_url).text
    root = ET.fromstring(xml)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = []
    for url in root.findall("sm:url", ns):
        loc = url.find("sm:loc", ns)
        if loc is None or not loc.text:
            continue
        text = loc.text.strip()
        if filter_str and filter_str not in text:
            continue
        lastmod = url.find("sm:lastmod", ns)
        urls.append((lastmod.text if lastmod is not None else "", text))
    if not urls:
        raise RuntimeError("sitemap 无匹配 URL")
    urls.sort(reverse=True)
    return urls[0][1]


def scrape_article(url, name):
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    meta = extract_meta(r.text)
    assets_dir = os.path.join(OUT, f"{name}_assets")
    body = html_to_md_with_images(r.text, url, assets_dir, f"{name}_assets")
    return {
        "title": meta["title"] or os.path.basename(url.rstrip("/")) or url,
        "date": norm_date(meta["date"]),
        "author": meta["author"],
        "body": body,
        "url": url,
    }


def save(name, a):
    os.makedirs(OUT, exist_ok=True)
    lines = [
        "---",
        f"title: {a['title']}",
        f"date: {a['date']}",
        f"author: {a['author']}",
        f"source: {a['url']}",
        "---",
        "",
        a["body"],
    ]
    with open(os.path.join(OUT, f"{name}.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    for site in SITES:
        print(f"[{site['name']}] ...")
        try:
            if site["type"] == "feed":
                a = feed_article(site["feed"], site["name"])
            else:
                latest_url = latest_from_sitemap(site["sitemap"], site["filter"])
                a = scrape_article(latest_url, site["name"])
        except Exception as e:
            print(f"  -> 失败: {e}")
            continue
        save(site["name"], a)
        print(f"  -> 最新: {a['title']} ({a['date']})")
    print(f"\n完成。输出目录: {OUT}")


if __name__ == "__main__":
    main()