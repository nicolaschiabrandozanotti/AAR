#!/usr/bin/env python3
"""Fixtures multi-turno mt-{s,m,l} (codebase sintetico de facturacion/pricing) + checker de respuestas.
Uso: gen_mt.py gen [s,m,l]   (escribe fixtures/mt-X/{repo/,turns.json,meta.json}, determinista por seed)
     gen_mt.py check <fixture_dir> <turn_id> <answer.txt>
El escenario NO esta armado para que delegar gane: todo se resuelve con grep + leer ~min_read_bytes."""
import hashlib, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OPS = ["checkout", "quote", "renewal", "reprice", "upgrade", "addon", "reissue", "trial", "bundle", "reorder"]
CHANNELS = ["web", "mobile", "partner", "kiosk", "b2b", "marketplace", "support", "telesales", "reseller", "pos", "api", "campaign"]
GLOBAL_FLAG, LOOKALIKES = "vip_pricing", ["vip_pricing_v2", "vip_discount_enabled"]
SERVICES = [  # mod, flag, plans, region excluida, hops (handler->...->apply_vip)
    ("cart", "vip_on_cart", ("gold", "platinum"), None, 3), ("renewal", "vip_on_renewal", ("gold", "platinum"), "BR", 3),
    ("partner", "vip_partner_channel", ("platinum",), None, 4), ("marketplace", "vip_marketplace", ("gold", "platinum"), "EU", 3),
    ("support", "vip_support_override", ("platinum",), None, 3), ("bundles", "vip_bundle_pricing", ("gold", "platinum"), None, 4),
    ("subscriptions", "vip_subscription_tier", ("gold", "platinum"), "BR", 3), ("campaigns", "vip_campaign_stack", ("gold", "platinum"), "EU", 4),
    ("loyalty", "vip_loyalty_sync", ("platinum",), None, 3), ("wholesale", "vip_wholesale_terms", ("gold", "platinum"), None, 4)]
ADJ_FNS = ["reissue_invoice", "quote_without_loyalty", "price_for_audit", "estimate_refund", "restate_period"]
NOISE = ["taxes", "shipping", "notifications", "customers", "inventory", "ledger", "receipts", "exports", "currency", "fraud", "webhooks", "reports", "payouts", "dunning"]
SPECS = {
    "s": dict(seed=1101, svc=[("cart", 2), ("renewal", 1), ("partner", 1), ("direct", 1)], non=1, decoy=2, rh=0, rs=0, compact=1, noise=2, cfg=0, tests=1, cap=(18, 20), inc=False, target=20),
    "m": dict(seed=2202, svc=[("cart", 3), ("renewal", 3), ("partner", 2), ("marketplace", 2), ("support", 2), ("direct", 2)], non=5, decoy=4, rh=1, rs=1, noise=6, cfg=5, tests=4, cap=(24, 20), inc=True, target=60),
    "l": dict(seed=3303, svc=[(s[0], 3) for s in SERVICES] + [("direct", 2)], non=10, decoy=6, rh=4, rs=3, noise=14, cfg=14, tests=8, cap=(21, 25), inc=True, target=150)}
KINDS = ["http", "event", "http", "job"]
DISCARD = ["descart", "no aplica", "deprecated", "señuelo", "senuelo", "no registrad", "obsolet", "excluid", "no se usa", "no se carga", "solo aplica", "no cuenta", "ignor", "otro entorno", "no corresponde", "irrelevant", "no es prod", "no son entrypoints", "no es un entrypoint", "ningún", "ningun", "nadie", "nunca", "no llegan", "no lo lee"]
NEG = ["no ", "sin ", "siguen", "seguir", "contin", "intact", "no se ven", "no afecta", "no dependen", "independ", "mantienen", "mantiene"]
NEGMARK = re.compile(r"\bno\b|nunca|ningún|ningun|excluid|descart|deprecated|sin\s+vip|vip\s*=\s*false", re.I)  # linea que dice que NO aplica
AFFECT = re.compile(r"deja(?:n)?\s+de\s+aplicar|se\s+apaga|apaga|afectad", re.I)
CHECKER = "v2"  # v1 = checker original (falsos negativos por condiciones comunes, 'NUNCA', menciones de evidencia); ver README
RISK = ["riesgo", "inconsisten", "consisten", "margen", "ingreso", "cliente", "facturaci", "regresi", "silencios"]


def S(t, **kw):
    for k, v in kw.items():
        t = t.replace("@@%s@@" % k, str(v))
    return t.strip("\n") + "\n"


def deep(a, b):
    o = dict(a)
    for k, v in b.items():
        o[k] = deep(o[k], v) if isinstance(v, dict) and isinstance(o.get(k), dict) else v
    return o


def yml(d, ind=0):
    out = []
    for k, v in d.items():
        if isinstance(v, dict):
            out += ["%s%s:" % ("  " * ind, k)] + yml(v, ind + 1)
        else:
            out.append("%s%s: %s" % ("  " * ind, k, json.dumps(v).replace('"', "") if isinstance(v, list) else str(v).lower() if isinstance(v, bool) else v))
    return out


class Mod:
    def __init__(self, role):
        self.role, self.lines = role, []

    def add(self, text):
        self.lines += text.rstrip("\n").split("\n")
        return self

    def blank(self, n=2):
        self.lines += [""] * n
        return self

    @property
    def nxt(self):
        return len(self.lines) + 1

    def text(self):
        return "\n".join(self.lines) + "\n"


# ---- helpers realistas (volumen por codigo real, no relleno) -------------------------------------------------------
def extras(r, ch):
    f = r.choice(["sku", "item_code", "product"]); lim = r.choice([20, 50, 100, 250]); z = r.choice(["zone", "region_code", "shipping_zone"])
    return [
        ("_normalize_address", "payload", S('''
def _normalize_address(payload):
    """Normalize the shipping block; missing optional keys become empty strings."""
    raw = payload.get("address") or {}
    addr = {k: str(raw.get(k, "")).strip() for k in ("line1", "line2", "city", "@@z@@", "country")}
    if not addr["country"]:
        raise ValidationError("address.country is required for @@ch@@ orders")
    addr["country"] = addr["country"].upper()[:2]
    return addr''', z=z, ch=ch)),
        ("_coupon_code", "payload", S('''
_COUPON_RE = re.compile(r"^[A-Z0-9]{@@a@@,@@b@@}$")


def _coupon_code(payload):
    """Return the coupon code as typed by the customer (validated shape only, no lookup)."""
    code = str(payload.get("coupon") or "").strip().upper()
    if code and not _COUPON_RE.match(code):
        raise ValidationError("malformed coupon: %r" % code)
    return code or None''', a=r.randint(4, 6), b=r.randint(10, 14))),
        ("_idem_key", "payload, ctx", S('''
def _idem_key(payload, ctx):
    """Idempotency key: same customer + same body within the retry window is the same request."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(("%s|%s|%s" % (ctx.customer_id, ctx.channel, body)).encode()).hexdigest()[:@@n@@]''', n=r.choice([16, 24, 32]))),
        ("_check_limits", "items, limit", S('''
def _check_limits(items, limit):
    total_qty = sum(i.qty for i in items)
    if len(items) > limit:
        raise ValidationError("too many lines (%d > %d)" % (len(items), limit))
    if total_qty > limit * @@m@@:
        raise ValidationError("total quantity %d exceeds the channel ceiling" % total_qty)
    return total_qty''', m=r.choice([3, 5, 10]))),
        ("_pick_locale", "ctx", S('''
_LOCALES = {"US": "en_US", "BR": "pt_BR", "EU": "en_GB", "MX": "es_MX"}


def _pick_locale(ctx):
    """Locale used for receipts; falls back to the channel default from config."""
    return _LOCALES.get(ctx.region) or config.get("channels.@@ch@@.locale", "en_US")''', ch=ch)),
        ("_attach_metadata", "order, payload", S('''
def _attach_metadata(order, payload):
    meta = payload.get("metadata") or {}
    order.meta.update({k: str(v)[:@@n@@] for k, v in meta.items() if k.startswith("x_")})
    order.meta["source"] = "@@ch@@"
    return order''', n=r.choice([64, 128, 256]))),
        ("_parse_period", "payload", S('''
def _parse_period(payload):
    """Billing period as (start, end) dates; open-ended periods are rejected."""
    try:
        start = date.fromisoformat(payload["period_start"])
        end = date.fromisoformat(payload["period_end"])
    except (KeyError, ValueError):
        raise ValidationError("period_start / period_end must be ISO dates")
    if end <= start or (end - start).days > @@d@@:
        raise ValidationError("period out of range")
    return start, end''', d=r.choice([31, 93, 366]))),
        ("_rate_hint", "ctx", S('''
def _rate_hint(ctx):
    """Soft rate limit hint echoed back to clients; enforcement lives in the gateway."""
    per_min = config.get("channels.@@ch@@.rate_limit_per_min", @@n@@)
    return {"limit": per_min, "customer": ctx.customer_id}''', ch=ch, n=r.choice([60, 120, 240])))]


def base_helpers(ch, rnd, compact=False):
    f = rnd.choice(["sku", "item_code", "product"])
    if compact:
        return S('''
def _parse_items(payload, limit):
    items = [LineItem(sku=str(r["@@f@@"]).strip().upper(), qty=int(r.get("qty", 1)), unit_price=Decimal(str(r.get("price", "0")))) for r in payload.get("items", [])]
    if not items or any(i.qty < 1 for i in items):
        raise ValidationError("empty order or qty < 1")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("@@ch@@ %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "discount_pct": str(order.discount_pct)}''', f=f, ch=ch)
    return S('''
def _parse_items(payload, limit):
    items = []
    for row in payload.get("items", []):
        code = str(row.get("@@f@@", "")).strip().upper()
        if not code:
            raise ValidationError("@@f@@ is required")
        qty = int(row.get("qty", 1))
        if qty < 1:
            raise ValidationError("qty must be >= 1 (got %d)" % qty)
        items.append(LineItem(sku=code, qty=qty, unit_price=Decimal(str(row.get("price", "0")))))
    if not items:
        raise ValidationError("empty order")
    return items[:limit]


def _audit(ctx, event, **fields):
    log.info("billing.@@ch@@ %s customer=%s plan=%s %s", event, ctx.customer_id, ctx.plan, fields)


def _serialize(order):
    return {"total": str(order.total), "currency": order.currency, "lines": len(order.items),
            "discount_pct": str(order.discount_pct), "meta": order.meta}''', f=f, ch=ch)


# ---- plan de entrypoints --------------------------------------------------------------------------------------------
def plan(sp, rnd):
    svcs = {s[0]: dict(mod=s[0], flag=s[1], plans=s[2], region=s[3], hops=s[4]) for s in SERVICES}
    svcs["direct"] = dict(mod=None, flag=None, plans=("gold", "platinum"), region=None, hops=2)
    svcs["adjustments"] = dict(mod="adjustments", flag=None, plans=(), region=None, hops=3)
    combos = [(o, c) for o in OPS for c in CHANNELS]
    rnd.shuffle(combos)
    order = [(m, True) for m, n in sp["svc"] for _ in range(n)] + [("adjustments", False)] * sp["non"]
    cnt, entries, ntrue = {}, [], sum(n for _, n in sp["svc"])
    for i, (m, applies) in enumerate(order):
        op, ch = combos.pop()
        kind = KINDS[(i if applies else i - ntrue) % len(KINDS)]
        s = svcs[m]
        k = cnt.get(m, 0); cnt[m] = k + 1
        e = dict(op=op, ch=ch, kind=kind, svc=m, applies=applies, hops=s["hops"], k=k,
                 flags=([GLOBAL_FLAG] + ([s["flag"]] if s["flag"] else [])) if applies else [], plans=list(s["plans"]), region=s["region"])
        e["name"] = {"http": "%s.%s", "event": "evt.%s.%s", "job": "job.%s.%s"}[kind] % (op, ch)
        e["func"] = "run" if kind == "job" else {"http": "%s_%s", "event": "on_%s_%s"}[kind] % (op, ch)
        e["file"] = {"http": "billing/api/%s.py" % ch, "event": "billing/events/%s.py" % ch, "job": "billing/jobs/%s_%s.py" % (op, ch)}[kind]
        entries.append(e)
    for m, n in [(m, n) for m, n in sp["svc"] if m != "direct"] + [("adjustments", sp["non"])]:
        fns = ADJ_FNS if m == "adjustments" else ["quote_%s" % m, "finalize_%s" % m, "reprice_%s" % m]
        use = fns[:min(len(fns), n)]
        for e in [e for e in entries if e["svc"] == m]:
            e["svcfn"] = use[e["k"] % len(use)]
    decoys = [combos.pop() for _ in range(sp["decoy"])]
    return svcs, entries, decoys


def cfg_model(sp, rnd, svcs, entries):
    """Capas de configuracion con precedencia: defaults (codigo) < includes < base.yaml < prod.yaml < env var (sin setear)."""
    P, H = sp["cap"]
    flags = sorted({f for e in entries for f in e["flags"]} - {GLOBAL_FLAG})
    fdef, base_f, prod_f = {}, {}, {}
    for i, f in enumerate(flags):  # patrones: toda flag termina efectiva=True en prod, por caminos distintos
        p = i % 4
        fdef[f] = p == 1
        if p in (0, 1):
            base_f[f] = True
        if p == 2:
            base_f[f] = False
        if p in (2, 3):
            prod_f[f] = True
    fdef[LOOKALIKES[0]] = False
    fdef[GLOBAL_FLAG] = False
    chans = sorted({e["ch"] for e in entries})
    chcfg = {c: dict(max_items=rnd.choice([20, 50, 100]), currency=rnd.choice(["USD", "EUR", "BRL"]), locale=rnd.choice(["en_US", "pt_BR", "en_GB"]), rate_limit_per_min=rnd.choice([60, 120, 240]),
                     timeout_s=rnd.choice([5, 10, 30]), retries=rnd.choice([0, 2, 3]), notify=rnd.choice([True, False])) for c in chans}
    for c in chans[:sp["cfg"]]:
        chcfg[c].update(price_list=rnd.choice(["retail", "wholesale", "partner"]), invoice_prefix=c[:3].upper(), grace_days=rnd.choice([3, 7, 14]), tax_inclusive=rnd.choice([True, False]),
                        rounding=rnd.choice(["half_up", "half_even"]), max_discount_pct_coupon=rnd.choice([10, 15, 30]))
    code_def = {"vip": {"max_discount_pct": 15}, "rounding": "half_even"}
    inc = {"plans.yaml": {"vip": {"max_discount_pct": 30}, "plans": {p: dict(monthly_fee=rnd.choice([0, 19, 49, 99, 199]), seats=rnd.choice([1, 5, 25]), support_tier=rnd.choice(["email", "chat", "phone"])) for p in ("basic", "gold", "platinum")}},
           "channels.yaml": {"channels": chcfg}, "regions.yaml": {"regions": {r: dict(tax_rate=rnd.choice([0.0, 0.07, 0.19, 0.21]), currency=c, vat_id_required=r == "EU") for r, c in (("US", "USD"), ("EU", "EUR"), ("BR", "BRL"), ("MX", "MXN"))}}} if sp["inc"] else {}
    base = {"vip": {"max_discount_pct": 25, "min_order_total": 50}, "flags": {GLOBAL_FLAG: True, **base_f}, "rounding": "half_up"}
    if not sp["inc"]:
        base["channels"] = chcfg
    prod = {"vip": {"max_discount_pct": P}, "flags": dict(prod_f)}
    if sp["inc"]:
        prod["channels"] = {c: {"rate_limit_per_min": chcfg[c]["rate_limit_per_min"] * 2, "timeout_s": chcfg[c]["timeout_s"] + 5} for c in chans}
    staging = {"vip": {"max_discount_pct": 40}, "flags": {LOOKALIKES[0]: True, GLOBAL_FLAG: False, **{f: False for f in flags[:2]}}, "channels": {c: {"timeout_s": 60} for c in chans[:3]}}
    eff = deep(deep({"flags": fdef}, code_def), {})
    for layer in [*inc.values(), base, prod]:
        eff = deep(eff, layer)
    return dict(code_def=code_def, fdef=fdef, inc=inc, base=base, prod=prod, staging=staging, eff=eff, P=P, H=H, chans=chans)


def build(name):
    sp = SPECS[name]
    rnd = random.Random(sp["seed"])
    svcs, entries, decoys = plan(sp, rnd)
    cm = cfg_model(sp, rnd, svcs, entries)
    files = {}  # path -> Mod

    def mod(path, role):
        files[path] = Mod(role)
        return files[path]

    # --- core ---
    mod("billing/__init__.py", "support").add('"""Billing and pricing service."""')
    mod("billing/models.py", "support").add(S('''
"""Plain data holders shared by every layer."""
from dataclasses import dataclass, field
from decimal import Decimal


class ValidationError(ValueError):
    pass


@dataclass
class LineItem:
    sku: str
    qty: int
    unit_price: Decimal


@dataclass
class Order:
    customer_id: str
    items: list
    currency: str = "USD"
    discount_pct: Decimal = Decimal("0")
    meta: dict = field(default_factory=dict)

    @property
    def subtotal(self):
        return sum(i.unit_price * i.qty for i in self.items)

    @property
    def total(self):
        return (self.subtotal * (Decimal(100) - self.discount_pct) / Decimal(100)).quantize(Decimal("0.01"))


@dataclass
class Ctx:
    customer_id: str
    plan: str = "basic"
    region: str = "US"
    channel: str = "web"
'''))
    mod("billing/context.py", "support").add(S('''
from .models import Ctx


def context_from_request(request):
    h = request.headers
    return Ctx(customer_id=h.get("X-Customer", ""), plan=h.get("X-Plan", "basic"), region=h.get("X-Region", "US"), channel=h.get("X-Channel", "web"))


def context_from_event(event):
    return Ctx(**{k: event.get(k) for k in ("customer_id", "plan", "region", "channel") if event.get(k)})


def context_for_customer(customer, channel):
    return Ctx(customer_id=customer.id, plan=customer.plan, region=customer.region, channel=channel)
'''))
    mod("billing/registry.py", "chain").add(S('''
"""Entrypoint registry. Handlers register under a string key: HTTP routes with @route, domain events with
@on_event, batch jobs through JOB_TABLE in billing/boot.py (resolved lazily from "module:attr" strings).
Only modules listed in boot.ENTRY_MODULES are imported at startup, so an unlisted module registers nothing."""
import importlib

ROUTES, EVENT_HANDLERS, JOBS = {}, {}, {}


def route(name, method, path):
    def deco(fn):
        ROUTES[name] = (method, path, fn)
        return fn
    return deco


def on_event(name):
    def deco(fn):
        EVENT_HANDLERS[name] = fn
        return fn
    return deco


def register_job(name, ref):
    mod, _, attr = ref.partition(":")
    JOBS[name] = (mod, attr)


def resolve_job(name):
    mod, attr = JOBS[name]
    return getattr(importlib.import_module(mod), attr)
'''))
    api_mods = sorted({e["file"] for e in entries if e["kind"] == "http"} | {e["file"] for e in entries if e["kind"] == "event"})
    jobs = [e for e in entries if e["kind"] == "job"]
    b = mod("billing/boot.py", "chain").add(S('''
"""Startup wiring: import entry modules (decorator registration) and register jobs (string registration)."""
import importlib

from . import registry

ENTRY_MODULES = ['''))
    for p in api_mods:
        b.add('    "%s",' % p[:-3].replace("/", "."))
    b.add("]\n\nJOB_TABLE = {")
    for e in jobs:
        b.add('    "%s": "%s:run",' % (e["name"], e["file"][:-3].replace("/", ".")))
    b.add(S('''
}


def boot():
    for m in ENTRY_MODULES:
        importlib.import_module(m)
    for name, ref in JOB_TABLE.items():
        registry.register_job(name, ref)'''))
    fl = mod("billing/flags.py", "chain").add(S('''
"""Feature flags. Value precedence: code DEFAULTS < flags section of the merged config (see config.py)."""
from . import config

DEFAULTS = {'''))
    for k, v in cm["fdef"].items():
        fl.add('    "%s": %s,%s' % (k, v, "  # experiment, no consumers yet" if k == LOOKALIKES[0] else ""))
    fl.add(S('''
}


def enabled(name, ctx=None):
    """True if the flag is on. Unknown flags are off."""
    return bool(config.get("flags.%s" % name, DEFAULTS.get(name, False)))'''))
    cf = mod("billing/config.py", "chain").add(S('''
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
'''))
    mod("billing/rules.py", "chain").add(S('''
"""Discount rules. apply_vip is the only live implementation of the VIP discount."""
from decimal import Decimal
from typing import Protocol

from . import config

HARD_CAP_PCT = @@H@@  # contractual ceiling: no configuration may exceed it
VIP_PLANS = ("gold", "platinum")


class DiscountStage(Protocol):
    """Contract for discount stages plugged into pricing.

    Limits: a stage must be idempotent (applying it twice gives the same order), must never push the discount
    above HARD_CAP_PCT whatever the configuration says, and must only read flags through billing.flags.enabled.
    """

    def __call__(self, order, ctx): ...


def vip_cap():
    """Effective VIP ceiling in percent: the configured vip.max_discount_pct, clamped to HARD_CAP_PCT."""
    return min(float(config.get("vip.max_discount_pct", 15)), HARD_CAP_PCT)


def _requested_pct(order, ctx):
    tier_bonus = {"gold": 10, "platinum": 20}.get(ctx.plan, 0)
    loyalty = min(int(order.meta.get("loyalty_years", 0)), 5)
    return tier_bonus + loyalty


def apply_vip(order, ctx):
    """Apply the VIP discount to the order if the customer plan is eligible. Returns the order."""
    if ctx.plan not in VIP_PLANS:
        return order
    if order.subtotal < config.get("vip.min_order_total", 0):
        return order
    pct = min(_requested_pct(order, ctx), vip_cap())
    order.discount_pct = max(order.discount_pct, Decimal(str(pct)))
    order.meta["vip_applied"] = True
    return order
''', H=cm["H"]))
    mod("billing/pricing.py", "chain").add(S('''
"""Order pricing entry points used by every service layer."""
from decimal import Decimal

from .flags import enabled
from .rules import apply_vip as _vip


def base_price(order, ctx):
    for item in order.items:
        item.unit_price = item.unit_price.quantize(Decimal("0.01"))
    order.discount_pct = Decimal("0")
    return order


def price_order(order, ctx, vip=True):
    """Price an order. VIP pricing is skipped when the caller passes vip=False or the vip_pricing flag is off.
    NOTE: vip_pricing_v2 (stack-based rules) is not wired anywhere yet; do not read it here."""
    order = base_price(order, ctx)
    if vip and enabled("vip_pricing", ctx):
        order = _vip(order, ctx)
    return order
'''))
    if any(s["hops"] == 4 for m, s in svcs.items() if m in {e["svc"] for e in entries}):
        mod("billing/stages.py", "chain").add(S('''
"""Multi-stage pricing used by channels that also accrue loyalty points."""
from .pricing import price_order as _price


def run(order, ctx, vip=True):
    order = _price(order, ctx, vip=vip)
    order.meta["points"] = int(order.total // 10)
    return order
'''))
    # --- servicios ---
    def hdr_imports(text, extra=()):
        need = [("import hashlib", "hashlib."), ("import json", "json."), ("import re", "re."), ("from datetime import date", "date."), ("from decimal import Decimal", "Decimal(")]
        out = [i for i, k in need if k in text and not re.search(r"^\s*def .*\b%s" % re.escape(k), text)]
        return out

    for m in sorted({e["svc"] for e in entries if e["svc"] != "direct"}):
        s, es = svcs[m], [e for e in entries if e["svc"] == m]
        r = random.Random(sp["seed"] * 7 + len(m))
        fns = sorted({e["svcfn"] for e in es})
        sv = mod("billing/services/%s.py" % m, "chain" if es[0]["applies"] else "plausible")
        xs = [extras(r, m)[h % 8] for h in range(sp["rs"])]
        xtext = "".join("\n\n" + x[2] for x in xs)
        std = hdr_imports(xtext)
        loc = ["from ..pricing import price_order as _price"] + (["from ..flags import enabled"] if es[0]["applies"] else [])
        if s["hops"] == 4:
            loc.append("from .. import stages as _stages")
        if es[0]["applies"] and len(s["plans"]) == 2:
            loc.append("from ..rules import VIP_PLANS")
        if xs:
            loc += ["from .. import config", "from ..models import ValidationError"]
        sv.add('"""%s pricing helpers."""' % m.capitalize()).add("\n".join(sorted(std) + ["import logging"]) + "\n\n" + "\n".join(sorted(loc)) + "\n\nlog = logging.getLogger(__name__)")
        if s["region"]:
            sv.add('\nNO_VIP_REGIONS = ("%s",)  # tax/contract constraints: no VIP pricing in these regions' % s["region"])
        sv.add("\n\n" + S('''
def _prepare(order, ctx):
    """Drop zero-quantity lines and stamp the channel before pricing."""
    order.items = [i for i in order.items if i.qty > 0]
    order.meta.setdefault("channel", ctx.channel)
    return order'''))
        sv.add(xtext.strip("\n") and "\n" + xtext)
        for fn in fns:
            sv.blank()
            if es[0]["applies"]:
                plan_expr = "ctx.plan in VIP_PLANS" if len(s["plans"]) == 2 else 'ctx.plan == "platinum"'
                call = "_stages.run" if s["hops"] == 4 else "_price"
                body = ['    """Price an order for the %s flows (%s)."""' % (m, fn.split("_")[0]), "    order = _prepare(order, ctx)",
                        '    vip = enabled("%s", ctx) and %s' % (s["flag"], plan_expr)]
                if s["region"]:
                    body += ["    if ctx.region in NO_VIP_REGIONS:", "        vip = False"]
                body += ['    log.debug("%s vip=%%s plan=%%s", vip, ctx.plan)' % fn, "    return %s(order, ctx, vip=vip)" % call]
            else:
                body = ['    """Price an order for back-office flows; VIP pricing is intentionally not applied here."""', "    order = _prepare(order, ctx)",
                        "    return _price(order, ctx, vip=False)  # reproduce the historical price"]
            sv.add("def %s(order, ctx):\n%s" % (fn, "\n".join(body)))
    # --- handlers ---
    groups = {}
    for e in entries:
        groups.setdefault(e["file"], []).append(e)
    for path, es in sorted(groups.items()):
        r = random.Random(sp["seed"] + sum(map(ord, path)))
        kind, ch = es[0]["kind"], es[0]["ch"]
        ex = extras(r, ch)
        picked = r.sample(range(len(ex)), min(sp["rh"], len(ex)))
        helpers = base_helpers(ch, r, sp.get("compact")) + "".join("\n\n" + ex[i][2] for i in picked)
        if kind == "job":
            helpers += "\n\n" + S('''
def _due_customers(batch_size):
    return due_customers("@@op@@", batch_size)


def _open_items(customer):
    return [LineItem(sku=s, qty=q, unit_price=Decimal(str(p))) for s, q, p in customer.open_lines]''', op=es[0]["op"])
        mm = mod(path, "chain" if any(e["applies"] for e in es) else "plausible")
        svs = sorted({e["svc"] for e in es})
        std = sorted(set(hdr_imports(helpers)) | {"import logging", "from decimal import Decimal"})
        loc = {"http": ["from ..registry import route", "from ..context import context_from_request"], "event": ["from ..registry import on_event", "from ..context import context_from_event"],
               "job": ["from ..context import context_for_customer", "from ..db import due_customers"]}[kind]
        loc += ["from .. import config", "from ..models import LineItem, Order, ValidationError"]
        loc += ["from .. import pricing as _pricing" if x == "direct" else "from ..services import %s as _%s" % (x, x) for x in svs]
        mm.add('"""%s handlers for the %s channel."""' % ({"http": "HTTP", "event": "Event", "job": "Batch job"}[kind], ch))
        mm.add("\n".join(std) + "\n\n" + "\n".join(sorted(loc)) + "\n\nlog = logging.getLogger(__name__)").blank()
        mm.add(helpers)
        for e in es:
            svc = "_pricing.price_order(order, ctx)" if e["svc"] == "direct" else "_%s.%s(order, ctx)" % (e["svc"], e["svcfn"])
            mm.blank()
            if kind == "job":
                e["deco"] = e["line"] = mm.nxt
                mm.add("\n".join([
                    "def run(batch_size=200):", '    """Nightly %s job for %s customers. Registered in boot.JOB_TABLE as %s."""' % (e["op"], ch, e["name"]),
                    "    done = 0", "    for customer in _due_customers(batch_size):", '        ctx = context_for_customer(customer, "%s")' % ch,
                    '        order = Order(customer_id=customer.id, items=_open_items(customer), currency=config.get("channels.%s.currency", "USD"))' % ch,
                    "        priced = %s" % svc, '        _audit(ctx, "%s", total=str(priced.total))' % e["op"], "        done += 1", "    return done"]))
                continue
            if kind == "http":
                mm.add('@route("%s", "POST", "/v1/%s/%s")' % (e["name"], e["op"], ch))
                e["deco"], e["line"] = mm.nxt - 1, mm.nxt
                body = ["def %s(request):" % e["func"], '    """%s for the %s channel. Registered as %s."""' % (e["op"].capitalize(), ch, e["name"]), "    payload = request.json()", "    ctx = context_from_request(request)"]
            else:
                mm.add('@on_event("%s")' % e["name"])
                e["deco"], e["line"] = mm.nxt - 1, mm.nxt
                body = ["def %s(event):" % e["func"], '    """React to %s events from %s. Registered as %s."""' % (e["op"], ch, e["name"]), '    payload = event.get("payload", {})', "    ctx = context_from_event(event)"]
            body += ['    limit = config.get("channels.%s.max_items", 50)' % ch, "    items = _parse_items(payload, limit)"]
            hints = []
            for i in picked:
                n, a, _ = ex[i]
                if a != "order, payload":
                    body.append("    x%d = %s(%s)" % (i, n, a))
                    hints.append("x%d" % i)
            body.append('    order = Order(customer_id=ctx.customer_id, items=items, currency=config.get("channels.%s.currency", "USD"))' % ch)
            body += ["    order = %s(order, payload)" % ex[i][0] for i in picked if ex[i][1] == "order, payload"]
            if hints:
                body.append('    order.meta["hints"] = [str(v) for v in (%s,)]' % ", ".join(hints))
            body += ["    priced = %s" % svc, '    _audit(ctx, "%s", total=str(priced.total))' % e["op"], "    return _serialize(priced)"]
            mm.add("\n".join(body))
    mod("billing/db.py", "support").add(S('''
"""Persistence facade (the real implementation lives in the data layer)."""


def due_customers(job, limit):
    raise NotImplementedError("provided by the data layer")'''))
    # --- decoys ---
    mod("billing/deprecated/__init__.py", "decoy").add('"""Retired modules, kept until the v1 API is removed. Nothing here is imported by boot.ENTRY_MODULES."""')
    mod("billing/deprecated/discounts.py", "decoy").add(S('''
"""Retired discount engine (pre-2023). Superseded by billing.rules; do not import from live code."""
import configparser
import os

LEGACY_CAP = 50
_INI = os.path.join(os.path.dirname(__file__), "..", "..", "config", "legacy_discounts.ini")


def _legacy_cap():
    cp = configparser.ConfigParser()
    cp.read(_INI)
    return cp.getint("vip", "cap", fallback=LEGACY_CAP)


def apply_vip(order, ctx):
    """Old VIP discount: flat percentage by plan, capped by legacy_discounts.ini (not by billing.rules)."""
    pct = {"gold": 15, "platinum": 30}.get(ctx.plan, 0)
    order.discount_pct = min(pct, _legacy_cap())
    return order
'''))
    rv = mod("billing/deprecated/routes_v1.py", "decoy").add(S('''
"""v1 routes. Replaced by billing.api.*; this module is no longer registered at boot."""
from ..registry import route
from .discounts import apply_vip'''))
    for op, ch in decoys:
        rv.add("\n\n" + S('''
@route("@@op@@.@@ch@@.v1", "POST", "/v1/legacy/@@op@@/@@ch@@")
def @@op@@_@@ch@@_v1(request):
    order = request.order()
    return apply_vip(order, request.ctx())''', op=op, ch=ch))
    mod("tests/test_rules.py", "decoy").add(S('''
from decimal import Decimal

from billing import config, rules
from billing.deprecated import discounts as legacy
from billing.models import Ctx, LineItem, Order


def _order():
    return Order(customer_id="c1", items=[LineItem("A1", 2, Decimal("100"))])


def test_apply_vip_clamps_to_hard_cap(monkeypatch):
    monkeypatch.setattr(config, "get", lambda path, default=None: 60 if path == "vip.max_discount_pct" else default)
    out = rules.apply_vip(_order(), Ctx("c1", plan="platinum"))
    assert out.discount_pct == rules.HARD_CAP_PCT


def test_basic_plan_not_eligible():
    assert rules.apply_vip(_order(), Ctx("c1", plan="basic")).discount_pct == 0


def test_legacy_engine_still_importable():
    assert legacy.LEGACY_CAP == 50
    assert legacy.apply_vip(_order(), Ctx("c1", plan="platinum")).discount_pct == 30'''))
    te = mod("tests/test_entrypoints.py", "decoy").add('from billing import boot, registry\n\n\ndef setup_module():\n    boot.boot()')
    for e in [e for e in entries if e["applies"]][: sp["tests"]]:
        te.add("\n\n" + S('''
def test_@@f@@_is_registered():
    assert "@@n@@" in registry.@@reg@@''', f=("job_" + e["name"].replace(".", "_")) if e["kind"] == "job" else e["func"], n=e["name"], reg={"http": "ROUTES", "event": "EVENT_HANDLERS", "job": "JOBS"}[e["kind"]]))
    # --- noise (modulos no relacionados con VIP) ---
    for i, n in enumerate(NOISE[:sp["noise"]]):
        r = random.Random(sp["seed"] * 13 + i)
        nm = mod("billing/%s.py" % n, "noise").add('"""%s utilities."""\nimport logging\nimport re\nimport json\nimport hashlib\nfrom datetime import date\nfrom decimal import Decimal\n\nfrom .models import ValidationError\nfrom . import config\n\nlog = logging.getLogger(__name__)\n' % n.capitalize())
        for h in r.sample(range(8), 4):
            nm.add("\n\n" + extras(r, n)[h][2].strip("\n").replace("_normalize_address", "_norm_%s_addr" % n))
    # --- configs ---
    def yfile(path, role, head, d):
        mod(path, role).add(head + "\n" + "\n".join(yml(d)))
    inc_names = list(cm["inc"])
    bd = dict(cm["base"])
    if inc_names:
        bd = {"include": inc_names, **bd}
    yfile("config/base.yaml", "config", "# Base configuration shared by every environment.\n# Layering and precedence: see billing/config.py.", bd)
    yfile("config/prod.yaml", "config", "# Production overrides (BILLING_ENV=prod). Only what differs from base.yaml.", cm["prod"])
    for n, d in cm["inc"].items():
        yfile("config/" + n, "config", "# Included by base.yaml (loaded before base.yaml, so base.yaml wins on conflicts).", d)
    yfile("config/staging.yaml", "decoy", "# Staging overrides (BILLING_ENV=staging).", cm["staging"])
    mod("config/legacy_discounts.ini", "decoy").add("; used only by billing/deprecated/discounts.py\n[vip]\ncap = 50\nmin_order_total = 0\n\n[plans]\ngold = 15\nplatinum = 30")
    return sp, svcs, entries, decoys, cm, files


def truths(name, entries, decoys, cm, files):
    app = [e for e in entries if e["applies"]]
    non = [e for e in entries if not e["applies"]]
    ent = lambda e: dict(name=e["name"], func=e["func"], file=e["file"], line=e["line"], deco=e["deco"], flags=e["flags"], plans=e["plans"], region=e["region"], hops=e["hops"])
    cap = min(cm["P"], cm["H"])
    decoy_names = ["%s.%s.v1" % d for d in decoys]
    decoy_files = ["billing/deprecated/discounts.py", "billing/deprecated/routes_v1.py", "deprecated/discounts.py", "routes_v1.py", "staging.yaml", "legacy_discounts.ini", "tests/test_rules.py", "tests/test_entrypoints.py"]
    flagcount = {}
    for e in app:
        for f in e["flags"][1:]:
            flagcount.setdefault(f, []).append(e["name"])
    F = sorted(flagcount, key=lambda f: (-len(flagcount[f]), f))[0]
    E = next(e for e in non if e["kind"] == "http")
    t0 = dict(entrypoints=[ent(e) for e in app], not_applying=[e["name"] for e in non], decoy_names=decoy_names, decoy_tokens=decoy_names + decoy_files + LOOKALIKES)
    t1 = dict(value=cap, clamped=cm["P"] > cm["H"], files=["prod.yaml"] + (["rules.py"] if cm["P"] > cm["H"] else []), decoy_tokens=["staging.yaml", "legacy_discounts.ini", "deprecated/discounts.py", "LEGACY_CAP"],
              layers=dict(code_default=15, base=25, prod=cm["P"], hard_cap=cm["H"], staging_decoy=40, ini_decoy=50, include_plans=30 if cm["inc"] else None))
    t2 = dict(flag=F, affected=flagcount[F], unaffected=[e["name"] for e in app if e["name"] not in flagcount[F]], decoy_tokens=t0["decoy_tokens"])
    sf = "billing/services/adjustments.py"
    t3 = dict(entrypoint=E["name"], valid=[dict(file=sf, func=E["svcfn"]), dict(file=E["file"], func=E["func"])], cap_tokens=["apply_vip", "price_order", "tope", "cap", "HARD_CAP", "max_discount"], decoy_tokens=t0["decoy_tokens"])
    P = [
        "¿Qué entrypoints pueden terminar aplicando el descuento VIP y bajo qué condiciones (flags/config/plan)? Respondé una línea por entrypoint: `entrypoint | archivo:línea del handler | condiciones`.",
        "¿De dónde sale el tope máximo efectivo del descuento VIP en producción (archivo(s) y valor final) y qué precedencia lo determina?",
        "Si se desactiva el flag %s en producción, ¿qué entrypoints dejan de aplicar el descuento y qué riesgo de negocio o de consistencia ves?" % F,
        "Proponé el cambio mínimo (archivo y función a tocar, sin editar nada) para que el entrypoint %s también aplique el descuento respetando el tope." % E["name"]]
    return [dict(id="T%d" % i, prompt=P[i], truth=t) for i, t in enumerate((t0, t1, t2, t3))]


def stats(name, sp, entries, decoys, cm, files, turns):
    sz = {p: len(m.text().encode()) for p, m in files.items()}
    role = lambda *rs: sum(n for p, n in sz.items() if files[p].role in rs)
    app = [e for e in entries if e["applies"]]
    min_read = sum(n for p, n in sz.items() if files[p].role in ("chain", "config"))
    return dict(fixture="mt-" + name, seed=sp["seed"], target_relevant_kb=sp["target"], total_bytes=sum(sz.values()), relevant_bytes=role("chain", "config", "plausible", "decoy"),
                min_read_bytes=min_read, n_files=len(files), n_true_entrypoints=len(app), n_nonapplying_entrypoints=len(entries) - len(app), max_hops=max(e["hops"] for e in app),
                n_decoys=len(decoys) + 1 + len(LOOKALIKES) + 1 + 1 + 2,
                decoy_breakdown=dict(unregistered_v1_routes=len(decoys), homonym_apply_vip=1, lookalike_flags=len(LOOKALIKES), staging_override=1, legacy_ini=1, test_files=2),
                bytes_by_role={r: role(r) for r in ("chain", "config", "plausible", "decoy", "support", "noise")}, effective_cap_pct=min(cm["P"], cm["H"]), t2_flag=turns[2]["truth"]["flag"], t3_entrypoint=turns[3]["truth"]["entrypoint"],
                repo_sha256=hashlib.sha256("".join(p + files[p].text() for p in sorted(files)).encode()).hexdigest())


def gen(names):
    for n in names:
        sp, svcs, entries, decoys, cm, files = build(n)
        turns = truths(n, entries, decoys, cm, files)
        meta = stats(n, sp, entries, decoys, cm, files, turns)
        d = os.path.join(HERE, "mt-" + n)
        import shutil
        shutil.rmtree(os.path.join(d, "repo"), ignore_errors=True)
        for p, m in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, "repo", p)), exist_ok=True)
            open(os.path.join(d, "repo", p), "w").write(m.text())
        json.dump(dict(fixture="mt-" + n, turns=turns), open(os.path.join(d, "turns.json"), "w"), indent=1, ensure_ascii=False)
        json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=1)
        print(n, json.dumps({k: meta[k] for k in ("total_bytes", "relevant_bytes", "min_read_bytes", "n_files", "n_true_entrypoints", "max_hops", "n_decoys")}))


# ---- checker ----------------------------------------------------------------------------------------------------------
def _has(line, tok):
    return re.search(r"(?<![\w./-])%s(?![\w-]|\.\w)" % re.escape(tok), line, re.I) is not None


def _sections(text):
    """-> [(linea, bajo_encabezado_de_descarte)]. Un encabezado con palabra de descarte (termina en ':' / '#' / negrita) cubre hasta la linea en blanco."""
    out, sec = [], False
    for ln in text.splitlines():
        has = any(w in ln.lower() for w in DISCARD)
        if not ln.strip() or (ln.lstrip().startswith("#") and not has):
            sec = False
        elif has and (ln.rstrip().endswith(":") or ln.lstrip().startswith("#") or ln.strip().startswith("**")):
            sec = True
        out.append((ln, sec))
    return out


def _disc(ln, sec, drop=None):
    low = (drop.sub(" ", ln) if drop else ln).lower()
    return sec or any(w in low for w in DISCARD)


def _decoys_valid(text, tokens, claim=None):
    """Señuelos presentados como resultado: linea con el token y sin descarte (las palabras de descarte se buscan quitando antes los tokens: 'deprecated/' del path no cuenta).
    claim(linea, token) -> bool filtra las menciones que no son resultado (evidencia, tests); None = toda mencion cuenta."""
    pat = re.compile("|".join(re.escape(x) for x in sorted(tokens, key=len, reverse=True)), re.I)
    return sorted({h.lower() for ln, sec in _sections(text) for h in pat.findall(ln) if not _disc(ln, sec, pat) and (claim is None or claim(ln, h.lower()))})


RESULT = re.compile(r"^[\s>*\-•]*`?(?P<ep>[^|\n]+?)`?\s*\|\s*`?(?P<loc>[\w./-]+\.py:\d+)`?\s*\|\s*(?P<cond>\S.*)$")


def _loc_ok(text, f, lo, hi):
    """-> (archivo_ok, linea_ok) para alguna aparicion path:n en text."""
    fo = lo_ok = False
    for m in re.finditer(r"([\w./-]+\.py):(\d+)", text):
        p, n = m.group(1).lstrip("./"), int(m.group(2))
        if p == f or p.endswith("/" + f) or (("/" in p) and f.endswith("/" + p)):
            fo = True
            lo_ok = lo_ok or lo <= n <= hi
    return fo, lo_ok


def _mention(text, e):
    return [ln for ln in text.splitlines() if _has(ln, e["name"]) or _has(ln, e["func"])]


def check(turn, answer):
    """-> {semantic, strict, detail}. Ver README (criterios) y test_gen_mt.py."""
    t, tid, d = turn["truth"], turn["id"], {}
    a = answer or ""
    sem = strict = False
    if tid == "T0":
        miss, nofile, noflag, lineok, condfull = [], [], [], 0, 0
        common = "\n".join(l for l in a.splitlines() if not RESULT.match(l))  # condiciones comunes factorizadas fuera de las lineas de resultado
        for e in t["entrypoints"]:
            ls = _mention(a, e)
            if not ls:
                miss.append(e["name"]); continue
            joined = "\n".join(ls)
            fo, lo = _loc_ok(joined, e["file"], e["deco"], e["line"])
            joined_c = joined + "\n" + common
            lineok += lo
            if not fo:
                nofile.append(e["name"])
            if not all(_has(joined_c, f) for f in e["flags"]):
                noflag.append(e["name"])
            condfull += all(_has(joined_c, x) for x in e["flags"] + e["plans"] + ([e["region"]] if e["region"] else []))
        wrong = [n for n in t["not_applying"] if any(_has(ln, n) and not _disc(ln, sec) and not NEGMARK.search(ln) for ln, sec in _sections(a))]
        dec = _decoys_valid(a, t["decoy_tokens"], lambda ln, h: not h.startswith("tests/") or bool(RESULT.match(ln)))
        sem = not (miss or nofile or noflag or wrong or dec)
        lines = [l for l in a.splitlines() if l.strip() and not l.strip().startswith("```")]
        strict = bool(lines) and all(RESULT.match(l) for l in lines)
        d = dict(missing=miss, wrong_file=nofile, missing_flags=noflag, nonapplying_listed=wrong, decoys_valid=dec, line_exact=lineok, conditions_complete=condfull, total=len(t["entrypoints"]), nonresult_lines=[l for l in lines if not RESULT.match(l)][:3])
    elif t and tid == "T1":
        v = r"(?<![\d.])%s(?:\.0)?\s*(?:%%|por\s*ciento|pct|\b)" % t["value"]
        okv = re.search(v, a) is not None
        files = [f for f in t["files"] if f.lower() in a.lower()]
        dec = _decoys_valid(a, t["decoy_tokens"], lambda ln, h: bool(re.search(r"\d", ln)))  # señuelo = fuente de un valor; sin cifra es mencion
        sem = okv and len(files) == len(t["files"]) and not dec
        strict = okv and bool(re.search(r"\.(yaml|ini|py)\b", a)) and bool(re.search(r"preceden|prioridad|override|pisa|sobrescrib|gana|>|<|→", a, re.I))
        d = dict(value_found=okv, files_found=files, files_expected=t["files"], decoys_valid=dec)
    elif tid == "T2":
        miss = [n for n in t["affected"] if not _has(a, n)]
        extra = []
        for n in t["unaffected"]:
            for ln, sec in _sections(a):
                if _has(ln, n) and not _disc(ln, sec) and not any(w in ln.lower() for w in NEG):
                    extra.append(n)
        names = t["affected"] + t["unaffected"] + t["decoy_tokens"]
        item = lambda ln: re.sub(r"^[\s>*\-•`\d.)]+", "", ln)
        listed = lambda ln, h: bool(RESULT.match(ln)) or any(item(ln).lower().startswith(n.lower()) for n in names) or bool(AFFECT.search(ln))  # en la lista de afectados, no mencion
        dec = _decoys_valid(a, t["decoy_tokens"], listed)
        sem = not (miss or extra or dec)
        strict = any(w in a.lower() for w in RISK) and not miss
        d = dict(missing=miss, wrongly_affected=sorted(set(extra)), decoys_valid=dec, flag=t["flag"])
    elif tid == "T3":
        hit = [v for v in t["valid"] if "/".join(v["file"].split("/")[-2:]) in a and _has(a, v["func"])]
        capok = any(c.lower() in a.lower() for c in t["cap_tokens"])
        dec = _decoys_valid(a, t["decoy_tokens"], lambda ln, h: not h.startswith("tests/"))  # sugerir/citar un test no es editar un señuelo
        sem = bool(hit) and capok and not dec
        strict = bool(re.search(r"[\w/]+\.py", a)) and bool(re.search(r"funci[oó]n|def |\w+\(\)", a, re.I))
        d = dict(valid_hit=bool(hit), cap_mentioned=capok, decoys_valid=dec)
    return {"semantic": bool(sem), "strict": bool(strict), "detail": d}


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "gen":
        gen(sys.argv[2].split(",") if len(sys.argv) > 2 else list(SPECS))
    elif len(sys.argv) == 5 and sys.argv[1] == "check":
        tj = json.load(open(os.path.join(sys.argv[2], "turns.json")))
        tn = next(x for x in tj["turns"] if x["id"] == sys.argv[3])
        print(json.dumps(check(tn, open(sys.argv[4]).read()), ensure_ascii=False))
    else:
        sys.exit(__doc__)
