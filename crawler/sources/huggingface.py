"""Hugging Face 组织模型发布追踪：按 createdAt 发现最新模型卡（README.md）。

适合追踪官网无 RSS / 前端 SPA 的国内大模型团队（DeepSeek、Qwen、智谱 GLM、
Kimi、MiniMax、ByteDance Seed、StepFun 等）的新模型发布与技术说明。

配置项：
  org / orgs     Hugging Face 组织名（单个或列表）
  limit          最多发现多少条候选（默认 5）
  exclude_regex  可选正则，跳过命中的模型名（如量化派生版本）
"""

import os
import posixpath
import re
from datetime import datetime

import yaml

from .. import http, images, text
from ..models import Article

API = "https://huggingface.co/api/models"
HF = "https://huggingface.co"


def _parse_frontmatter(md):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", md, re.DOTALL)
    if not m:
        return {}, md
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), md[m.end():]


def _download_hf_images(md_text, model_id, assets_dir, assets_basename):
    """下载模型卡里的相对路径图片。没有图片时不创建空目录。"""
    counter = [0]
    created = [False]

    def resolve(src):
        src = src.strip()
        if not src or src.startswith(("data:", "http://", "https://", "mailto:", "#")):
            return None
        cand = posixpath.normpath(src.lstrip("/").split("#")[0].split("?")[0])
        if cand.startswith(".."):
            return None
        if not created[0]:
            images.fresh_dir(assets_dir)
            created[0] = True
        counter[0] += 1
        ext = os.path.splitext(cand)[1].lower()
        local = f"img_{counter[0]:03d}{ext if ext in images.VALID_EXT else '.png'}"
        url = f"{HF}/{model_id}/resolve/main/{cand}"
        if images.download(url, os.path.join(assets_dir, local), referer=f"{HF}/{model_id}"):
            return local
        counter[0] -= 1
        return None

    return images._rewrite_markdown_images(md_text, resolve).replace("__BASENAME__", assets_basename)


def discover(site):
    orgs = site.get("orgs") or [site["org"]]
    limit = site.get("limit", 5)
    fetch_limit = max(limit * 3, 15)
    exclude_rx = re.compile(site["exclude_regex"], re.I) if site.get("exclude_regex") else None

    items = []
    for org in orgs:
        r = http.fetch(
            API,
            params={
                "author": org,
                "sort": "createdAt",
                "direction": -1,
                "limit": fetch_limit,
            },
        )
        models = r.json()
        if not isinstance(models, list):
            continue
        for m in models:
            model_id = m.get("id") or ""
            if not model_id:
                continue
            if exclude_rx and exclude_rx.search(model_id):
                continue
            dt = text.to_datetime(m.get("createdAt") or m.get("lastModified"))
            items.append({
                "key": model_id,
                "model_id": model_id,
                "url": f"{HF}/{model_id}",
                "title": model_id.split("/", 1)[-1],
                "date": dt,
                "author": org,
                "_meta": m,
            })

    items.sort(key=lambda i: (i["date"] or datetime.min, i["key"]), reverse=True)
    return items[:limit]


def load(site, item, out_dir, assets_basename):
    model_id = item["model_id"]
    readme_url = f"{HF}/{model_id}/raw/main/README.md"
    body = ""
    try:
        raw_md = http.fetch(readme_url).text
        _, body = _parse_frontmatter(raw_md)
        body = _download_hf_images(
            body.strip(), model_id,
            os.path.join(out_dir, assets_basename), assets_basename,
        )
    except Exception:
        pass

    if not body:
        m = item.get("_meta") or {}
        tags = ", ".join(m.get("tags") or [])
        body = (
            f"# {model_id}\n\n"
            f"- 模型主页：{item['url']}\n"
            f"- 任务类型：{m.get('pipeline_tag') or 'N/A'}\n"
            f"- 标签：{tags or 'N/A'}\n"
        )

    return Article(
        site=site["name"],
        key=item["key"],
        title=item["title"],
        date=text.norm_date(item["date"]),
        author=item.get("author", ""),
        url=item["url"],
        body=body,
    )
