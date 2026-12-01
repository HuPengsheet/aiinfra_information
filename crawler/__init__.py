"""AI Infra 博客抓取器。

对外的稳定接口只有两处：

    crawler.config.load_sites()        读取 sites.yaml
    crawler.sources.get(type).discover(site) / .load(site, item, ...)

调度、增量过滤、写盘都由仓库根目录的 run.py 负责。
"""

from . import config, images, markdown, models, sources, state, text  # noqa: F401

__all__ = ["config", "images", "markdown", "models", "sources", "state", "text"]
