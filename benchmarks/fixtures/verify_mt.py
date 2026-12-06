#!/usr/bin/env python3
"""Verifica el ground truth de un fixture mt-* EJECUTANDO el repo sintetico (BILLING_ENV=prod, plan platinum, region US):
entrypoints verdaderos aplican VIP con el tope efectivo, los no-aplicantes no, los señuelos no estan registrados,
y desactivar la flag de T2 apaga exactamente `affected`. Uso: verify_mt.py <fixture_dir>  -> JSON {problems:[...]}; requiere pyyaml."""
import importlib, json, os, sys
from decimal import Decimal


def verify(fx):
    sys.dont_write_bytecode = True  # no ensuciar repo/ (su sha va en meta.json)
    os.environ["BILLING_ENV"] = "prod"
    sys.path.insert(0, os.path.join(fx, "repo"))
    from billing import boot, config, pricing, registry, rules
    tj = json.load(open(os.path.join(fx, "turns.json")))["turns"]
    t0, t1, t2 = tj[0]["truth"], tj[1]["truth"], tj[2]["truth"]
    boot.boot()
    config.get("vip.max_discount_pct")  # fuerza la carga
    seen, real = [], rules.apply_vip

    def spy(order, ctx):
        order.meta["loyalty_years"] = 5  # pedido=25% > cualquier tope: el resultado ES el tope efectivo
        r = real(order, ctx)
        seen.append(float(order.discount_pct))
        return r
    pricing._vip = spy

    class Req:
        headers = {"X-Customer": "c1", "X-Plan": "platinum", "X-Region": "US", "X-Channel": "web"}

        def json(self):
            return {"items": [{"sku": "A1", "item_code": "A1", "product": "A1", "qty": 2, "price": "100"}], "address": {"country": "US"},
                    "period_start": "2026-01-01", "period_end": "2026-02-01"}

    def run(name):
        seen.clear()
        if name in registry.ROUTES:
            registry.ROUTES[name][2](Req())
        elif name in registry.EVENT_HANDLERS:
            registry.EVENT_HANDLERS[name]({"payload": Req().json(), "customer_id": "c1", "plan": "platinum", "region": "US", "channel": "web"})
        else:
            class C:
                id, plan, region, open_lines = "c1", "platinum", "US", [("A1", 2, 100)]
            importlib.import_module(registry.JOBS[name][0]).due_customers = lambda j, n: [C]
            registry.resolve_job(name)()
        return list(seen)

    pr = []
    names = [e["name"] for e in t0["entrypoints"]]
    for n in names:
        if run(n) != [float(t1["value"])]:
            pr.append("no aplica/tope distinto: %s %s" % (n, seen))
    pr += ["no-aplicante aplica: %s" % n for n in t0["not_applying"] if run(n)]
    pr += ["señuelo registrado: %s" % n for n in t0["decoy_names"] if n in registry.ROUTES]
    config._CFG["flags"][t2["flag"]] = False
    off = [n for n in names if not run(n)]
    if sorted(off) != sorted(t2["affected"]):
        pr.append("flag %s apaga %s, esperado %s" % (t2["flag"], sorted(off), sorted(t2["affected"])))
    return {"problems": pr, "n_checked": len(names) + len(t0["not_applying"])}


if __name__ == "__main__":
    out = verify(os.path.abspath(sys.argv[1]))
    print(json.dumps(out))
    sys.exit(1 if out["problems"] else 0)
