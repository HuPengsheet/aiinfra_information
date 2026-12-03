"""日期、标题、文件名的规范化。"""

import re
from datetime import datetime

from dateutil import parser as date_parser


def to_datetime(d):
    """把各种来源的日期（字符串 / datetime / feedparser 的 struct_time）统一成 naive datetime。"""
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.replace(tzinfo=None)
    if hasattr(d, "timetuple") and not isinstance(d, str):
        # date 对象或 feedparser 的 *_parsed 元组
        try:
            return datetime(*d[:6]) if isinstance(d, tuple) else datetime(d.year, d.month, d.day)
        except Exception:
            return None
    if isinstance(d, str):
        s = d.strip()
        if not s:
            return None
        try:
            return date_parser.parse(s).replace(tzinfo=None)
        except Exception:
            m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
            if not m:
                return None
            try:
                return datetime(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                return None
    return None


def norm_date(d):
    """统一成 'YYYY-MM-DD'，解析不了返回空串。"""
    dt = to_datetime(d)
    return dt.strftime("%Y-%m-%d") if dt else ""


def clean_title(t):
    """去掉「标题 - 站点名」的尾巴和「栏目: 标题」的前缀。"""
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
    """标题 -> 文件名。保留中文，其余非字母数字压成一个连字符。"""
    s = re.sub(r"[^\w一-鿿]+", "-", (t or "").lower()).strip("-")
    return s[:maxlen].rstrip("-") or "untitled"


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def keyword_hit(keywords, *blobs):
    """关键词过滤。keywords 为空时恒为 True；否则任一关键词出现在任一文本里即命中。"""
    if not keywords:
        return True
    haystack = " ".join(str(b or "") for b in blobs).lower()
    return any(str(k).lower() in haystack for k in keywords)

