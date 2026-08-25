#!/usr/bin/env python3
"""图片抓取公共工具，供三个爬虫脚本复用。

- download_images_from_html : 第二/三类用，从 HTML 正文下载 <img> 并替换为占位符。
- restore_tokens            : 把占位符还原成 markdown 图片引用。
- copy_images_from_repo     : 第一类用，把 markdown 里的相对路径图片从本地仓库复制出来。
"""

import os
import re
import shutil
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 25
VALID_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico", ".tiff"}
TOKEN_RE = re.compile(r"@@IMG_(\d+)@@")


def guess_ext(url=""):
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    return ext if ext in VALID_EXT else ".png"


def fresh_dir(d):
    """清空并重建目录，避免上一次运行的旧图片残留。"""
    if os.path.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d, exist_ok=True)


def download(url, dest):
    try:
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        with open(dest, "wb") as f:
            f.write(r.content)
        return True
    except Exception:
        return False


def img_src(img):
    """取 <img> 的图片地址，兼容 lazy-load(srcset/data-src)。"""
    src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
    if not src:
        s = img.get("srcset") or img.get("data-srcset") or ""
        if s:
            src = s.split(",")[0].strip().split(" ")[0]
    return src.strip()


_INLINE_TEXT_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "blockquote", "figcaption"}
_UNWRAP_TAGS = {"figure", "picture", "a", "span", "source"}
_IMAGE_DIV_HINTS = ("image", "img", "caption", "captioned", "figure", "media", "illustration")


def _hoist(soup, p_tag):
    """把图片占位段落从纯图片包装层（figure/a/div.image-* 等）里提出来。

    trafilatura 会把 <figure>、图片链接、image 类 div 整块当图片丢弃，
    因此需要把占位符提升到正文文本容器中，它才会被保留下来。
    """
    node = p_tag
    while node.parent is not None and node.parent.name not in ("body", "html", "[document]"):
        parent = node.parent
        if parent.name in _UNWRAP_TAGS or (
            parent.name == "div"
            and any(h in " ".join(parent.get("class", [])).lower() for h in _IMAGE_DIV_HINTS)
        ):
            parent.unwrap()
        else:
            break


def download_images_from_html(html, base_url, assets_dir):
    """下载 HTML 正文里全部 <img>，替换为 @@IMG_n@@，返回 (新html, {token: 本地文件名})。"""
    soup = BeautifulSoup(html, "lxml")
    fresh_dir(assets_dir)
    mapping = {}
    n = 0
    for img in soup.find_all("img"):
        src = img_src(img)
        if not src or src.startswith("data:"):
            continue
        if img.find_parent(("nav", "header", "footer", "script", "style")) is not None:
            continue  # 跳过导航/页眉/页脚的装饰图，只取正文图片
        abs_url = urljoin(base_url, src)
        n += 1
        local = f"img_{n:03d}{guess_ext(abs_url)}"
        if download(abs_url, os.path.join(assets_dir, local)):
            token = f"@@IMG_{n}@@"
            mapping[token] = local
            if img.parent is not None and img.parent.name in _INLINE_TEXT_TAGS:
                # 段内图片：裸 token，trafilatura 会保留纯文本
                img.replace_with(token)
            else:
                # 块级图片：包成独立段落，再从图片包装层提出
                p_tag = soup.new_tag("p")
                p_tag.string = token
                img.replace_with(p_tag)
                _hoist(soup, p_tag)
    return str(soup), mapping


def restore_tokens(md_text, mapping, assets_basename):
    for token, local in mapping.items():
        md_text = md_text.replace(token, f"![{local}]({assets_basename}/{local})")
    return md_text


def copy_images_from_repo(md_text, repo_dir, md_relpath, assets_dir, assets_basename):
    """第一类：把 markdown 里的相对路径图片从本地仓库复制到 assets_dir，引用改为本地相对路径。"""
    fresh_dir(assets_dir)
    md_dir = os.path.dirname(md_relpath)
    n = 0

    def handle(src):
        nonlocal n
        src = src.strip()
        if not src or src.startswith(("data:", "http://", "https://", "mailto:", "#")):
            return None
        stripped = src.lstrip("/")
        candidates = []
        if src.startswith("/"):
            # 站点根相对路径：Next.js 在 public/、Hugo 在 static/、也可能在仓库根
            candidates += [
                os.path.join(repo_dir, "public", stripped),
                os.path.join(repo_dir, "static", stripped),
                os.path.join(repo_dir, stripped),
            ]
        # 相对 md 所在目录
        candidates.append(os.path.normpath(os.path.join(repo_dir, md_dir, src)))
        local_file = next((c for c in candidates if os.path.isfile(c)), None)
        if local_file is None:
            return None
        n += 1
        local = f"img_{n:03d}{os.path.splitext(local_file)[1]}"
        shutil.copy(local_file, os.path.join(assets_dir, local))
        return local

    def repl_img(m):
        name = handle(m.group(1))
        return f"![{name}]({assets_basename}/{name})" if name else m.group(0)

    def repl_md(m):
        name = handle(m.group(2))
        return f"![{m.group(1)}]({assets_basename}/{name})" if name else m.group(0)

    # <img src="...">
    md_text = re.sub(r'<img\b[^>]*\bsrc="([^"]+)"[^>]*>', repl_img, md_text)
    # ![alt](...)
    md_text = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', repl_md, md_text)
    return md_text