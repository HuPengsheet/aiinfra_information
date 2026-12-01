"""路径常量和站点配置。"""

import os

import yaml

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(BASE, "sites.yaml")
CACHE = os.path.join(BASE, ".cache")
STATE = os.path.join(BASE, ".state", "seen.json")
OUT = os.path.join(BASE, "output")


def load_sites():
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)["sites"]
