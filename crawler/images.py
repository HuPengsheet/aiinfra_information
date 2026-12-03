"""图片下载。

三个入口：
  download_images_from_html  从正文 HTML 里取 <img>，并发下载并替换成占位符
  download_images_from_repo  github 类型用，按仓库相对路径从 raw 下载
  copy_images_from_repo      clone 类型用，从本地仓库复制
"""

import os
import posixpath
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import http

IMAGE_WORKERS = 8
RAW = "https://raw.githubusercontent.com"
VALID_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico", ".tiff"}

_INLINE_TEXT_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "blockquote", "figcaption"}
_UNWRAP_TAGS = {"figure", "picture", "a", "span", "source"}
_IMAGE_DIV_HINTS = ("image", "img", "caption", "captioned", "figure", "media", "illustration")


def guess_ext(url=""):
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    return ext if ext in VALID_EXT else ".png"


def fresh_dir(d):
    """清空并重建目录，避免上一次运行的旧图片残留。"""
    if os.path.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d, exist_ok=True)


def download(url, dest, referer=None):
    headers = {"User-Agent": http.USER_AGENT}
    if referer:
        headers["Referer"] = referer
    try:
        r = http.session().get(url, headers=headers, timeout=http.TIMEOUT)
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
        srcset = img.get("srcset") or img.get("data-srcset") or ""
        if srcset:
            src = srcset.split(",")[0].strip().split(" ")[0]
    return src.strip()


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
    """下载正文里全部 <img>，替换为 @@IMG_n@@，返回 (新 html, {token: 本地文件名})。"""
    soup = BeautifulSoup(html, "lxml")
    fresh_dir(assets_dir)

    jobs = []  # (序号, img 节点, 绝对地址, 本地文件名)
    for img in soup.find_all("img"):
        src = img_src(img)
        if not src or src.startswith("data:"):
            continue
        if img.find_parent(("nav", "header", "footer", "script", "style")) is not None:
            continue  # 跳过导航/页眉/页脚的装饰图，只取正文图片
        abs_url = urljoin(base_url, src)
        n = len(jobs) + 1
        jobs.append((n, img, abs_url, f"img_{n:03d}{guess_ext(abs_url)}"))

    def grab(job):
        return job[0], download(job[2], os.path.join(assets_dir, job[3]), referer=base_url)

    with ThreadPoolExecutor(max_workers=IMAGE_WORKERS) as pool:
        ok = dict(pool.map(grab, jobs))

    mapping = {}
    for n, img, _abs_url, local in jobs:
        if not ok.get(n):
            continue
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
        repl = f"![{local}]({assets_basename}/{local})"
        # trafilatura 会把占位符里的下划线转义成 \_（如 @@IMG\_6@@）
        md_text = md_text.replace(token.replace("_", r"\_"), repl).replace(token, repl)
    return md_text


def _rewrite_markdown_images(md_text, resolve):
    """把 ![](src) 和 <img src> 统一替换成 ![](assets_basename/本地文件)。"""

    def repl_img(m):
        name = resolve(m.group(1))
        return f"![{name}](__BASENAME__/{name})" if name else m.group(0)

    def repl_md(m):
        name = resolve(m.group(2))
        return f"![{m.group(1)}](__BASENAME__/{name})" if name else m.group(0)

    md_text = re.sub(r'<img\b[^>]*\bsrc="([^"]+)"[^>]*>', repl_img, md_text)
    return re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", repl_md, md_text)


def _github_repo_path(src, repo, branch):
    """把 GitHub 的绝对 raw/blob 地址换成仓库内路径；其它外链返回 None。"""
    for prefix in (f"{RAW}/{repo}/{branch}/",
                   f"https://github.com/{repo}/raw/{branch}/",
                   f"https://github.com/{repo}/blob/{branch}/"):
        if src.startswith(prefix):
            return "/" + src[len(prefix):]
    return None


def download_images_from_repo(md_text, repo, branch, md_path, assets_dir, assets_basename):
    """github 类型：相对路径图片从 GitHub raw 下载。

    站点用两种写法：`/assets/img/x.png`（站根相对）和 `../assets/x.png`（相对 md 目录）。
    也有直接写 `https://github.com/<repo>/raw/<branch>/...` 绝对地址的（如 TRT-LLM 的
    tech_blog），一并下载到本地，其余外链保持原样。
    """
    fresh_dir(assets_dir)
    md_dir = posixpath.dirname(md_path)
    counter = [0]

    def resolve(src):
        src = src.strip()
        if not src or src.startswith(("data:", "mailto:", "#")):
            return None
        if src.startswith(("http://", "https://")):
            src = _github_repo_path(src, repo, branch)
            if not src:
                return None
        stripped = src.lstrip("/").split("#")[0].split("?")[0]
        candidates = [stripped] if src.startswith("/") else []
        candidates.append(posixpath.normpath(posixpath.join(md_dir, stripped)))
        for cand in candidates:
            if cand.startswith(".."):
                continue
            counter[0] += 1
            local = f"img_{counter[0]:03d}{os.path.splitext(cand)[1] or '.png'}"
            url = f"{RAW}/{repo}/{branch}/{cand}"
            if download(url, os.path.join(assets_dir, local), referer=f"https://github.com/{repo}"):
                return local
            counter[0] -= 1
        return None

    return _rewrite_markdown_images(md_text, resolve).replace("__BASENAME__", assets_basename)


def copy_images_from_repo(md_text, repo_dir, md_relpath, assets_dir, assets_basename):
    """clone 类型：相对路径图片从本地仓库复制。"""
    fresh_dir(assets_dir)
    md_dir = os.path.dirname(md_relpath)
    counter = [0]

    def resolve(src):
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
        candidates.append(os.path.normpath(os.path.join(repo_dir, md_dir, src)))
        local_file = next((c for c in candidates if os.path.isfile(c)), None)
        if local_file is None:
            return None
        counter[0] += 1
        local = f"img_{counter[0]:03d}{os.path.splitext(local_file)[1]}"
        shutil.copy(local_file, os.path.join(assets_dir, local))
        return local

    return _rewrite_markdown_images(md_text, resolve).replace("__BASENAME__", assets_basename)
