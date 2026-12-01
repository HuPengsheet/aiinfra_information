"""HTML -> Markdown。

两种路线：
  dom_to_md  —— 自己走 DOM，保留标题/段落/代码块/列表/表格。代码密集的页面
                （leimao 那种 Hexo + Pygments）必须走这条，否则 trafilatura
                会把整篇压成一行。
  trafilatura —— 完整页面没有站点选择器时的兜底。
"""

import re

import trafilatura
from bs4 import BeautifulSoup

from . import images

_DROP = {"nav", "header", "footer", "aside", "script", "style", "noscript", "form", "button"}
_BLOCK = {"p", "div", "section", "article", "blockquote", "pre", "table", "ul", "ol",
          "h1", "h2", "h3", "h4", "h5", "h6", "figure", "figcaption", "hr"}

# 正文容器里常见的目录/订阅残留，指定选择器时先剔掉
_JUNK = "nav, .toc, #toc, .table-of-contents, .sidebar, .article-licensing"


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
    out = []

    def walk(el, depth=0):
        if getattr(el, "name", None) in _DROP:
            return
        name = getattr(el, "name", None)
        if name is None:  # NavigableString
            out.append(re.sub(r"\s+", " ", str(el)))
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

        pad = "\n\n" if name in _BLOCK else ""
        out.append(pad)
        for c in el.children:
            walk(c, depth)
        out.append(pad)

    walk(node)
    md = "".join(out)
    md = re.sub(r"[ \t]+\n", "\n", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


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
        for junk in node.select(_JUNK):
            junk.decompose()
        source = str(node)
    else:
        source = html

    cleaned, mapping = images.download_images_from_html(source, base_url, assets_dir)

    if node is not None or fragment:
        md = dom_to_md(BeautifulSoup(cleaned, "lxml").body or BeautifulSoup(cleaned, "lxml"))
        if len(md) >= 200 or node is not None:
            return images.restore_tokens(md, mapping, assets_basename)

    try:
        md = trafilatura.extract(cleaned, output_format="markdown", include_comments=False)
        if md and md.strip():
            return images.restore_tokens(md.strip(), mapping, assets_basename)
    except Exception:
        pass

    text = BeautifulSoup(cleaned, "lxml").get_text("\n", strip=True)
    return images.restore_tokens(text, mapping, assets_basename)
