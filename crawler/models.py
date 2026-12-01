"""抓取结果的统一数据结构。"""

from dataclasses import dataclass


@dataclass
class Article:
    """一篇已抓全的文章。date 统一为 'YYYY-MM-DD' 字符串。"""

    site: str
    key: str        # 去重用的稳定标识：仓库路径 / 文章 URL
    title: str
    date: str
    author: str
    url: str
    body: str = ""
