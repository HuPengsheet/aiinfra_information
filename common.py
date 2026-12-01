#!/usr/bin/env python3
"""三个爬虫共用的部分：配置加载、日期/标题处理、状态记录、HTML 转 Markdown。

三个 crawler_typeN_*.py 都只实现两件事：
  discover(site)       -> 按站点列出候选条目（只读元数据，便宜）
  load(site, item)     -> 拉正文、下载图片，返回 Article
由 run.py 负责并发调度、增量过滤和写盘。
"""

import json
import os
import re
import threading

import requests
import trafilatura
import yaml
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

import image_utils

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "sites.yaml")
CACHE = os.path.join(BASE, ".cache")
STATE = os.path.join(BASE, ".state", "seen.json")
OUT = os.path.join(BASE, "output")

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 25
RETRIES = 3

_state_lock = threading.Lock()
_local = threading.local()


def session():
    """每线程复用一个 Session：省掉每次请求的 TCP/TLS 握手和 DNS。"""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(UA)
        s.mount("https://", requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0))
        s.mount("http://", requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0))
        _local.session = s
    return s


class Article:
    def __init__(self, site, key, title, date, author, url, body=""):
        self.site = site
        self.key = key
        self.title = title
        self.date = date
        self.author = author
        self.url = url
        self.body = body


def load_sites():
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)["sites"]


# ---------------- 网络 ----------------

def fetch(url, **kwargs):
    """带重试的 GET。4xx 直接抛错（重试也没用），5xx/超时重试。"""
    last = None
    for attempt in range(RETRIES):
        try:
            r = session().get(url, timeout=TIMEOUT, **kwargs)
            if r.status_code >= 500:
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except requests.HTTPError as e:
            raise RuntimeError(f"{url} -> {e}") from e
        except Exception as e:  # 超时 / 连接重置 / 5xx
            last = e
    raise RuntimeError(f"{url} -> 重试 {RETRIES} 次仍失败: {last}")


# ---------------- 日期 / 标题 ----------------

def to_datetime(d):
    if d is None:
        return None
    if hasattr(d, "timetuple") and not isinstance(d, str):
        # date / datetime / struct_time（feedparser 的 *_parsed）
        try:
            from datetime import datetime
            return datetime(*d[:6]) if isinstance(d, tuple) else datetime(d.year, d.month, d.day)
        except Exception:
            pass
    if isinstance(d, str):
        s = d.strip()
        if not s:
            return None
        try:
            dt = date_parser.parse(s)
        except Exception:
            m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
            if not m:
                return None
            try:
                from datetime import datetime
                return datetime(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                return None
        return dt.replace(tzinfo=None)
    return None


def norm_date(d):
    dt = to_datetime(d)
    return dt.strftime("%Y-%m-%d") if dt else ""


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


def slugify(t, maxlen=60):
    s = re.sub(r"[^\w一-鿿]+", "-", (t or "").lower()).strip("-")
    return (s[:maxlen].rstrip("-") or "untitled")


# ---------------- HTML -> Markdown ----------------

_DROP = {"nav", "header", "footer", "aside", "script", "style", "noscript", "form", "button"}
_BLOCK = {"p", "div", "section", "article", "blockquote", "pre", "table", "ul", "ol",
          "h1", "h2", "h3", "h4", "h5", "h6", "figure", "figcaption", "hr"}


def _code_block_text(el):
    """取高亮块里的源码。Pygments/Rouge 把行号放 td.gutter，正文在 td.code pre。"""
    node = el.select_one("td.code pre") or el.select_one("pre")
    if node is not None:
        return node.get_text()
    lines = el.select("span.line")
    if lines:
        return "\n".join(line.get_text() for line in lines)
    return el.get_text()


def dom_to_md(node):
    """把正文 DOM 直接渲染成 Markdown。

    trafilatura 对代码块密集的页面会退化成「一行纯文本」，还会把侧边目录混进正文；
    指定 content 选择器时改用这个渲染器，保留标题、段落、代码块、列表和表格。
    """
    out = []

    def walk(el, depth=0):
        if getattr(el, "name", None) in _DROP:
            return
        name = getattr(el, "name", None)
        if name is None:  # NavigableString
            text = re.sub(r"\s+", " ", str(el))
            out.append(text)
            return

        classes = " ".join(el.get("class", []) if hasattr(el, "get") else [])
        if "highlight" in classes or name == "pre":
            code = _code_block_text(el)
            if not code.strip():
                return
            m = re.search(r"(?:language-|highlight-)(\w+)", classes)
            out.append(f"\n```{m.group(1) if m else ''}\n{code.strip(chr(10))}\n```\n\n")
            return
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            out.append(f'\n{"#" * int(name[1])} {el.get_text(" ", strip=True)}\n\n')
            return
        if name == "li":
            out.append("\n" + "  " * depth + "- ")
            for c in el.children:
                walk(c, depth + 1)
            out.append("\n")
            return
        if name == "tr":
            if el.find("td", class_="gutter") or (el.find("pre") and not el.find("th")):
                # 代码高亮表格（行号 + 源码），按代码块处理
                out.append("\n```\n" + _code_block_text(el).strip("\n") + "\n```\n\n")
                return
            cells = [c.get_text(" ", strip=True).replace("|", "\\|") for c in el.find_all(["td", "th"])]
            if cells:
                out.append("\n| " + " | ".join(cells) + " |")
                if el.find("th"):
                    out.append("\n|" + "---|" * len(cells))
            return
        if name == "br":
            out.append("\n")
            return

        lead = "\n\n" if name in _BLOCK else ""
        trail = "\n\n" if name in _BLOCK else ""
        out.append(lead)
        for c in el.children:
            walk(c, depth)
        out.append(trail)

    walk(node)
    md = "".join(out)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def html_to_md(html, base_url, assets_dir, assets_basename, selector=None, fragment=False):
    """下载正文图片、抽取 Markdown，并把占位符还原成本地图片引用。

    fragment=True 表示 html 是正文片段（feed content / WP API 的 rendered 字段），
    这时直接用 DOM 渲染器，避免 trafilatura 把行内 <code> 拆成独立段落。
    """
    if not html:
        return ""
    soup = BeautifulSoup(html, "lxml")
    node = soup.select_one(selector) if selector else None
    if node is not None:
        # 站点自带正文选择器：先剔掉目录/导航，再用 DOM 渲染器
        for junk in node.select("nav, .toc, #toc, .table-of-contents, .sidebar, .article-licensing"):
            junk.decompose()
        source = str(node)
    else:
        source = html

    new_html, mapping = image_utils.download_images_from_html(source, base_url, assets_dir)

    if node is not None or fragment:
        md = dom_to_md(BeautifulSoup(new_html, "lxml").body or BeautifulSoup(new_html, "lxml"))
        if len(md) >= 200 or node is not None:
            return image_utils.restore_tokens(md, mapping, assets_basename)

    try:
        md = trafilatura.extract(new_html, output_format="markdown", include_comments=False)
        if md and md.strip():
            return image_utils.restore_tokens(md.strip(), mapping, assets_basename)
    except Exception:
        pass
    text = BeautifulSoup(new_html, "lxml").get_text("\n", strip=True)
    return image_utils.restore_tokens(text, mapping, assets_basename)


# ---------------- 增量状态 ----------------

def load_state():
    if not os.path.isfile(STATE):
        return {}
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def mark_seen(site, keys, keep=500):
    """记录已抓条目。只保留最近 keep 条，避免状态文件无限增长。"""
    with _state_lock:
        st = load_state()
        cur = st.get(site, [])
        merged = list(dict.fromkeys(list(keys) + cur))[:keep]
        st[site] = merged
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
