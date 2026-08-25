#!/usr/bin/env python3
"""第三类博客抓取：富文本 CMS / 平台，走官方 API 或 feed，不硬抓 HTML。

覆盖站点：
  colfax / nvidia developer            -> WordPress REST API
  cudaforfun / chipsandcheese          -> Substack RSS feed

依赖：requests, feedparser, trafilatura, lxml, python-dateutil
用法：python3 crawler_type3_cms.py
产出：output/type3/<name>.md
"""

import html as html_mod
import os

import feedparser
import requests
import trafilatura
from dateutil import parser as date_parser

import image_utils

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "output", "type3")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 25

SITES = [
    {"name": "colfax", "type": "wp", "api": "https://research.colfax-intl.com/wp-json/wp/v2/posts"},
    {"name": "nvidia", "type": "wp", "api": "https://developer.nvidia.com/blog/wp-json/wp/v2/posts"},
    {"name": "cudaforfun", "type": "substack", "feed": "https://cudaforfun.substack.com/feed"},
    {"name": "chipsandcheese", "type": "substack", "feed": "https://chipsandcheese.com/feed"},
]


def norm_date(s):
    if not s:
        return ""
    try:
        return date_parser.parse(s).strftime("%Y-%m-%d")
    except Exception:
        return s


def html_to_md_with_images(html, base_url, assets_dir, assets_basename):
    if not html:
        return ""
    new_html, mapping = image_utils.download_images_from_html(html, base_url, assets_dir)
    try:
        md = trafilatura.extract(new_html, output_format="markdown", include_comments=False)
        if md and md.strip():
            return image_utils.restore_tokens(md.strip(), mapping, assets_basename)
    except Exception:
        pass
    from bs4 import BeautifulSoup
    text = BeautifulSoup(new_html, "lxml").get_text("\n", strip=True)
    return image_utils.restore_tokens(text, mapping, assets_basename)


def wp_latest(api, name):
    r = requests.get(api, headers=UA, timeout=TIMEOUT, params={"per_page": 1, "_embed": 1})
    r.raise_for_status()
    posts = r.json()
    if not posts:
        raise RuntimeError("API 无文章")
    p = posts[0]
    title = html_mod.unescape(p.get("title", {}).get("rendered", ""))
    author = ""
    embedded = p.get("_embedded", {})
    if embedded.get("author"):
        author = embedded["author"][0].get("name", "")
    assets_dir = os.path.join(OUT, f"{name}_assets")
    return {
        "title": title,
        "date": norm_date(p.get("date", "")),
        "author": author,
        "body": html_to_md_with_images(p.get("content", {}).get("rendered", ""), p.get("link", ""), assets_dir, f"{name}_assets"),
        "url": p.get("link", ""),
    }


def substack_latest(feed_url, name):
    d = feedparser.parse(feed_url)
    if not d.entries:
        raise RuntimeError("feed 无条目")
    entries = sorted(
        d.entries,
        key=lambda e: e.get("published_parsed") or e.get("updated_parsed") or (0,) * 9,
        reverse=True,
    )
    e = entries[0]
    html = ""
    if e.get("content"):
        html = e["content"][0].get("value", "")
    elif e.get("summary"):
        html = e.get("summary", "")
    assets_dir = os.path.join(OUT, f"{name}_assets")
    return {
        "title": e.get("title", ""),
        "date": norm_date(e.get("published") or e.get("updated") or ""),
        "author": e.get("author", ""),
        "body": html_to_md_with_images(html, e.get("link", ""), assets_dir, f"{name}_assets"),
        "url": e.get("link", ""),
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
            if site["type"] == "wp":
                a = wp_latest(site["api"], site["name"])
            else:
                a = substack_latest(site["feed"], site["name"])
        except Exception as e:
            print(f"  -> 失败: {e}")
            continue
        save(site["name"], a)
        print(f"  -> 最新: {a['title']} ({a['date']})")
    print(f"\n完成。输出目录: {OUT}")


if __name__ == "__main__":
    main()