"""Layered configuration. Later layers win; the whole tree is deep-merged:

    1. DEFAULTS below (code)
    2. files listed under `include:` in config/base.yaml (loaded first, in order)
    3. config/base.yaml
    4. config/<BILLING_ENV>.yaml  (production sets BILLING_ENV=prod)
    5. environment variables BILLING_<SECTION>_<KEY> (e.g. BILLING_VIP_MAX_DISCOUNT_PCT), never set in prod
"""
import os

import yaml

DEFAULTS = {"vip": {"max_discount_pct": 15}, "rounding": "half_even"}
ROOT = os.path.join(os.path.dirname(__file__), "..", "config")


def _merge(a, b):
    for k, v in b.items():
        a[k] = _merge(a.get(k, {}), v) if isinstance(v, dict) else v
    return a


def _load(name):
    with open(os.path.join(ROOT, name)) as fh:
        return yaml.safe_load(fh) or {}


def load(env=None):
    env = env or os.environ.get("BILLING_ENV", "dev")
    base = _load("base.yaml")
    cfg = _merge({}, DEFAULTS)
    for inc in base.pop("include", []):
        _merge(cfg, _load(inc))
    _merge(cfg, base)
    if os.path.exists(os.path.join(ROOT, env + ".yaml")):
        _merge(cfg, _load(env + ".yaml"))
    return cfg


_CFG = None


def get(path, default=None):
    global _CFG
    _CFG = _CFG or load()
    env_key = "BILLING_" + path.upper().replace(".", "_")
    if env_key in os.environ:
        return type(default)(os.environ[env_key]) if default is not None else os.environ[env_key]
    node = _CFG
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node
