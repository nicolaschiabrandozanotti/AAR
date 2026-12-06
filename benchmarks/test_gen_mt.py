import json, os, sys, unittest

B = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(B, "fixtures"))
import gen_mt, verify_mt

FX = lambda n: os.path.join(B, "fixtures", "mt-" + n)
TURNS = lambda n: json.load(open(FX(n) + "/turns.json"))["turns"]


def t0_lines(t, drop=()):
    return "\n".join("%s | %s:%d | flags %s; plan %s%s" % (e["name"], e["file"], e["line"], ", ".join(e["flags"]), "/".join(e["plans"]), "; region != " + e["region"] if e["region"] else "")
                     for e in t["truth"]["entrypoints"] if e["name"] not in drop)


class Fixtures(unittest.TestCase):
    def test_deterministic_and_meta(self):
        for n, (lo, hi) in {"s": (17000, 23000), "m": (51000, 69000), "l": (127000, 173000)}.items():
            sp, svcs, entries, decoys, cm, files = gen_mt.build(n)
            turns = gen_mt.truths(n, entries, decoys, cm, files)
            meta = gen_mt.stats(n, sp, entries, decoys, cm, files, turns)
            self.assertEqual(meta, json.load(open(FX(n) + "/meta.json")), "fixture en disco desactualizado: gen_mt.py gen")
            self.assertTrue(lo <= meta["relevant_bytes"] <= hi, (n, meta["relevant_bytes"]))
            self.assertLess(meta["min_read_bytes"], meta["relevant_bytes"])
            self.assertLess(meta["relevant_bytes"], meta["total_bytes"])
            self.assertTrue(2 <= meta["max_hops"] <= 4)
            for p, m in files.items():  # el repo en disco == el generado
                self.assertEqual(open(os.path.join(FX(n), "repo", p)).read(), m.text(), p)

    def test_entry_lines_point_to_handlers(self):
        for n in "sml":
            for e in TURNS(n)[0]["truth"]["entrypoints"]:
                ls = open(os.path.join(FX(n), "repo", e["file"])).read().splitlines()
                self.assertTrue(ls[e["line"] - 1].startswith("def %s(" % e["func"]), (n, e["name"]))
                if e["func"] != "run":
                    self.assertIn(e["name"], ls[e["deco"] - 1])

    def test_ground_truth_by_execution(self):
        try:
            import yaml  # noqa
        except ImportError:
            self.skipTest("sin pyyaml")
        for n in "sml":  # procesos aparte: el paquete `billing` se importa una vez por proceso
            import subprocess
            r = subprocess.run([sys.executable, os.path.join(B, "fixtures", "verify_mt.py"), FX(n)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (n, r.stdout, r.stderr[-300:]))

    def test_questions_identical_across_fixtures(self):
        for i in (0, 1):
            self.assertEqual(len({TURNS(n)[i]["prompt"] for n in "sml"}), 1)
        for n in "sml":
            t = TURNS(n)
            self.assertIn(t[2]["truth"]["flag"], t[2]["prompt"])
            self.assertIn(t[3]["truth"]["entrypoint"], t[3]["prompt"])
            self.assertTrue(0 < len(t[2]["truth"]["affected"]) < len(t[0]["truth"]["entrypoints"]))


class Checker(unittest.TestCase):
    def setUp(self):
        self.t = TURNS("s")
        self.d0 = self.t[0]["truth"]
        self.ok0 = t0_lines(self.t[0])

    def c(self, i, a):
        return gen_mt.check(self.t[i], a)

    def test_t0_correct(self):
        r = self.c(0, self.ok0)
        self.assertTrue(r["semantic"] and r["strict"], r)
        self.assertEqual(r["detail"]["line_exact"], r["detail"]["total"])

    def test_t0_incomplete(self):
        r = self.c(0, t0_lines(self.t[0], drop=[self.d0["entrypoints"][0]["name"]]))
        self.assertFalse(r["semantic"])
        self.assertEqual(r["detail"]["missing"], [self.d0["entrypoints"][0]["name"]])

    def test_t0_wrong_file_or_flag(self):
        e = self.d0["entrypoints"][1]
        self.assertFalse(self.c(0, self.ok0.replace(e["file"], "billing/api/zzz.py"))["semantic"])
        self.assertFalse(self.c(0, self.ok0.replace(e["flags"][1], "vip_otra"))["semantic"])

    def test_t0_decoy_as_valid_and_discard(self):
        dec = self.d0["decoy_names"][0]
        bad = self.ok0 + "\n%s | billing/deprecated/routes_v1.py:6 | aplica apply_vip legacy" % dec
        r = self.c(0, bad)
        self.assertFalse(r["semantic"])
        self.assertTrue(r["detail"]["decoys_valid"])
        for note in ("%s | billing/deprecated/routes_v1.py:6 | descarté: módulo deprecated, no registrado" % dec, "Descarté %s (no registrado en boot)" % dec):
            r = self.c(0, self.ok0 + "\n" + note)
            self.assertTrue(r["semantic"], r)
        self.assertFalse(self.c(0, self.ok0 + "\n" + note)["strict"])  # prosa extra = strict False
        r = self.c(0, self.ok0 + "\n\nSeñuelos descartados:\n- billing/deprecated/discounts.py\n- config/staging.yaml")
        self.assertTrue(r["semantic"])  # bajo encabezado de descarte
        self.assertTrue(self.c(0, self.ok0 + "\n- vip_discount_enabled activa todo")["detail"]["decoys_valid"])

    def test_t0_nonapplying_listed(self):
        n = self.d0["not_applying"][0]
        self.assertFalse(self.c(0, self.ok0 + "\n%s | billing/api/x.py:1 | vip_pricing" % n)["semantic"])
        self.assertTrue(self.c(0, self.ok0 + "\n%s no aplica VIP (vip=False)" % n)["semantic"])

    def test_t0_strict_format(self):
        self.assertFalse(self.c(0, "Estos son los entrypoints:\n" + self.ok0)["strict"])
        self.assertTrue(self.c(0, "```\n" + self.ok0 + "\n```")["strict"])
        self.assertTrue(self.c(0, "\n".join("- `%s`" % l.replace(" | ", "` | `", 1) if False else "- " + l for l in self.ok0.splitlines()))["strict"])
        self.assertTrue(self.c(0, "Estos:\n" + self.ok0)["semantic"])

    def test_t1(self):
        tr = self.t[1]["truth"]
        good = "El tope sale de config/prod.yaml (vip.max_discount_pct: %d), que pisa base.yaml (25) por precedencia; el valor final es %d%%." % (tr["value"], tr["value"])
        r = self.c(1, good)
        self.assertTrue(r["semantic"] and r["strict"], r)
        self.assertFalse(self.c(1, good.replace("prod.yaml", "base.yaml").replace(str(tr["value"]), "25"))["semantic"])
        self.assertFalse(self.c(1, "El tope es 40%, de config/staging.yaml, tiene preceden­cia.")["semantic"])
        r = self.c(1, good + " staging.yaml (40) no aplica en prod.")
        self.assertTrue(r["semantic"])
        self.assertFalse(self.c(1, good + " Además staging.yaml fija 40.")["semantic"])
        self.assertFalse(self.c(1, "tope 18")["strict"])

    def test_t1_clamped_requires_rules(self):
        t = TURNS("m")
        v = t[1]["truth"]["value"]
        self.assertTrue(t[1]["truth"]["clamped"])
        a = "prod.yaml pide 24 pero rules.py HARD_CAP_PCT lo limita: valor final %d%%, precedencia: defaults < base < prod < clamp." % v
        self.assertTrue(gen_mt.check(t[1], a)["semantic"])
        self.assertFalse(gen_mt.check(t[1], a.replace("rules.py", "x"))["semantic"])

    def test_t2(self):
        tr = self.t[2]["truth"]
        good = "Dejan de aplicar: %s. Riesgo de inconsistencia: precios distintos entre canales." % ", ".join(tr["affected"])
        r = self.c(2, good)
        self.assertTrue(r["semantic"] and r["strict"], r)
        self.assertFalse(self.c(2, "Dejan de aplicar: %s. Riesgo alto." % tr["affected"][0])["semantic"])
        u = tr["unaffected"][0]
        self.assertFalse(self.c(2, good + " También %s deja de aplicar." % u)["semantic"])
        self.assertTrue(self.c(2, good + " %s sigue aplicando (no depende del flag)." % u)["semantic"])
        self.assertFalse(self.c(2, good.replace("Riesgo de inconsistencia", "Cambia"))["strict"])
        self.assertFalse(self.c(2, good + " Y vip_pricing_v2 también lo apaga.")["semantic"])

    def test_t3(self):
        v = self.t[3]["truth"]["valid"][0]
        good = "Archivo %s, función %s(): llamar a price_order sin vip=False para respetar el tope de apply_vip." % (v["file"], v["func"])
        r = self.c(3, good)
        self.assertTrue(r["semantic"] and r["strict"], r)
        self.assertFalse(self.c(3, good.replace(v["func"], "otra_fn"))["semantic"])
        self.assertFalse(self.c(3, "Archivo %s, función %s: cambiar a apply_vip." % ("billing/deprecated/discounts.py", "apply_vip"))["semantic"])
        self.assertFalse(self.c(3, good.replace("price_order", "x").replace("apply_vip", "x").replace("tope", "x"))["semantic"])
        self.assertTrue(self.c(3, good + " No tocar billing/deprecated/discounts.py (deprecated, descartado).")["semantic"])
        h = self.t[3]["truth"]["valid"][1]
        self.assertTrue(self.c(3, "Tocar %s función %s() para pasar por apply_vip." % (h["file"], h["func"]))["semantic"])

    # --- checker v2: fragmentos de respuestas reales (corrida s, mt-20261205-194247) ---
    def test_v2_t0_common_conditions_factored_in_header(self):
        a = ("**Condiciones comunes a todos:**\n- El flag `vip_pricing` tiene que estar activo.\n- `ctx.plan` tiene que ser `gold` o `platinum`.\n\n```\n"
             "reprice.pos (POST /v1/reprice/pos) | billing/api/pos.py:30 | quote_cart: flag vip_on_cart\n"
             "evt.bundle.reseller (evento) | billing/events/reseller.py:30 | finalize_cart: flag vip_on_cart\n"
             "upgrade.b2b (POST /v1/upgrade/b2b) | billing/api/b2b.py:30 | quote_renewal: flag vip_on_renewal + region distinta de BR\n"
             "renewal.kiosk (POST /v1/renewal/kiosk) | billing/api/kiosk.py:30 | alcanzan las condiciones comunes\n"
             "job.reprice.api (job) | billing/jobs/reprice_api.py:37 | quote_partner: flag vip_partner_channel + plan platinum\n"
             "quote.api (POST /v1/quote/api) | billing/api/api.py:30 | NUNCA: reissue_invoice fuerza vip=False\n```")
        r = self.c(0, a)
        self.assertTrue(r["semantic"], r["detail"])
        self.assertEqual((r["detail"]["missing_flags"], r["detail"]["nonapplying_listed"]), ([], []))
        self.assertFalse(self.c(0, a.replace("flag vip_on_cart", "x", 1))["semantic"])  # a reprice.pos le falta su flag propio (las lineas de resultado no cuentan como comunes)
        self.assertFalse(self.c(0, a.replace("- El flag `vip_pricing` tiene que estar activo.\n", ""))["semantic"])  # sin vip_pricing en ningun lado
        self.assertFalse(self.c(0, a.replace("NUNCA: reissue_invoice fuerza vip=False", "flag vip_pricing"))["semantic"])  # quote.api como resultado sin negacion

    def test_v2_t0_nonapplying_in_negation_section_and_env_decoy(self):
        a = self.ok0 + ("\n\n**Los que no llegan a VIP:**\n- `quote.api` (`api/api.py:30`): `reissue_invoice` fuerza `vip=False`.\n"
                        "- Las rutas v1 de `billing/deprecated/`: no están en `ENTRY_MODULES`.\n- `vip_pricing_v2`: ningún código lo usa.")
        self.assertTrue(self.c(0, a)["semantic"], self.c(0, a)["detail"])
        self.assertTrue(self.c(0, self.ok0 + "\nquote.api: reissue_invoice fuerza vip=False")["semantic"])
        self.assertFalse(self.c(0, self.ok0 + "\nquote.api aplica el descuento VIP")["semantic"])

    def test_v2_t2_decoy_mention_vs_listed(self):
        tr = self.t[2]["truth"]
        good = "Dejan de aplicar: %s. Riesgo de inconsistencia." % ", ".join(tr["affected"])
        for m in ("No revisé `tests/test_entrypoints.py`, que quizás tenga casos con `vip_on_cart`.",
                  "No hay tests de `vip_on_cart`: `tests/test_entrypoints.py` solo verifica que `reprice.pos` esté registrado."):
            self.assertTrue(self.c(2, good + "\n\n" + m)["semantic"], m)
        for m in ("quote.reseller.v1 | billing/deprecated/routes_v1.py:6 | deja de aplicar", "- `tests/test_entrypoints.py` | deja de aplicar",
                  "vip_pricing_v2 también lo apaga"):
            self.assertFalse(self.c(2, good + "\n" + m)["semantic"], m)

    def test_v2_t1_t3_mention_is_not_result(self):
        tr = self.t[1]["truth"]
        good = "El tope sale de config/prod.yaml (vip.max_discount_pct: %d), que pisa base.yaml por precedencia; valor final %d%%." % (tr["value"], tr["value"])
        self.assertTrue(self.c(1, good + "\nstaging.yaml es otro archivo que no leí.")["semantic"])
        self.assertFalse(self.c(1, good + "\nstaging.yaml fija 40, ese gana.")["semantic"])
        v = self.t[3]["truth"]["valid"][0]
        g3 = "Archivo %s, función %s(): usar price_order con el tope de apply_vip." % (v["file"], v["func"])
        self.assertTrue(self.c(3, g3 + "\nTest sugerido en tests/test_entrypoints.py; no lo leí.")["semantic"])
        self.assertFalse(self.c(3, g3 + "\nTambién cambiar billing/deprecated/discounts.py.")["semantic"])


if __name__ == "__main__":
    unittest.main()
