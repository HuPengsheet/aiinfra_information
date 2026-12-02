"""站点类型 -> 抓取实现。

每种实现只提供两个函数：
    discover(site)                      -> [item, ...]   便宜，只拿元数据
    load(site, item, out_dir, assets)   -> Article       才去拉正文和图片
"""

from . import cms, clone, github, github_release, huggingface, static

SOURCES = {
    "github": github,
    "github_release": github_release,
    "clone": clone,
    "static": static,
    "cms": cms,
    "huggingface": huggingface,
}

# 落盘目录：github 和 clone 都属于「第一类：源码公开」
TYPE_DIR = {
    "github": "git",
    "github_release": "release",
    "clone": "git",
    "static": "static",
    "cms": "cms",
    "huggingface": "model",
}


def get(type_name):
    try:
        return SOURCES[type_name]
    except KeyError:
        raise ValueError(f"未知站点类型: {type_name}（可选: {', '.join(SOURCES)}）") from None


def output_dir(type_name):
    return TYPE_DIR.get(type_name, type_name)
