"""增量状态：记录每个站点已经抓过的条目，避免重复落盘。"""

import json
import os
import threading

from .config import STATE

_lock = threading.Lock()


def load_state():
    if not os.path.isfile(STATE):
        return {}
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def seen_keys(site):
    return set(load_state().get(site, []))


def mark_seen(site, keys, keep=500):
    """记录已抓条目。只保留最近 keep 条，避免状态文件无限增长。"""
    with _lock:
        st = load_state()
        merged = list(dict.fromkeys(list(keys) + st.get(site, [])))[:keep]
        st[site] = merged
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
