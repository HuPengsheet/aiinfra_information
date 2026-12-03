"""HTTP 客户端：线程内复用 Session，5xx/超时重试。"""

import os
import threading
import time

import requests

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
TIMEOUT = 25
RETRIES = 3

_local = threading.local()


def session():
    """每线程复用一个 Session：省掉每次请求的 TCP/TLS 握手和 DNS。"""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT})
        adapter = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _local.session = s
    return s


def fetch(url, **kwargs):
    """带重试的 GET。4xx 直接抛错（重试也没用），5xx/超时重试。"""
    last = None
    for attempt in range(RETRIES):
        try:
            r = session().get(url, timeout=TIMEOUT, **kwargs)
            if r.status_code == 429:
                # 站点限流，等一会儿再试；Retry-After 优先
                last = RuntimeError("HTTP 429")
                wait = r.headers.get("Retry-After")
                time.sleep(min(int(wait) if (wait or "").isdigit() else 2 ** attempt, 15))
                continue
            if r.status_code >= 500:
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except requests.HTTPError as e:
            raise RuntimeError(f"{url} -> {e}") from e
        except Exception as e:  # 超时 / 连接重置 / 5xx
            last = e
    raise RuntimeError(f"{url} -> 重试 {RETRIES} 次仍失败: {last}")


def github_headers(accept="application/vnd.github+json"):
    """GitHub API 请求头。配了 GITHUB_TOKEN 就走 5000 次/小时。"""
    h = {"Accept": accept, "User-Agent": USER_AGENT}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h
