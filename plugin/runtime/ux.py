"""aar ux: backend of the /aar:* skills. JSON out, en/es strings, curated settings. Stdlib only."""
import argparse
import importlib
import json
import os
import sys

import aarlib as A

STR = {}


def _s(key, en, es):
    STR[key] = {"en": en, "es": es}


# menu entries and groups
_s("m.optimize", "Optimize context", "Optimizar contexto")
_s("m.config", "Runtime settings", "Ajustes del runtime")
_s("m.skills", "Skills and plugins", "Skills y plugins")
_s("m.metrics", "Efficiency dashboard", "Panel de eficiencia")
_s("m.context", "Context lifecycle", "Ciclo de vida del contexto")
_s("m.learn", "Operational learning", "Aprendizaje operativo")
_s("m.statusline", "Statusline", "Barra de estado")
_s("m.doctor", "Diagnostics", "Diagnóstico")
_s("m.restore", "Backup and restore", "Respaldo y restauración")
_s("m.help", "Help", "Ayuda")
_s("m.exit", "Exit", "Salir")
_s("g.optimize", "Optimize & context", "Optimizar y contexto")
_s("g.settings", "Settings & statusline", "Ajustes y barra")
_s("g.insights", "Insights", "Métricas y diagnóstico")
_s("g.more", "More...", "Más...")
_s("m.back", "Back", "Volver")
_s("q.main", "What do you want to do with AAR?", "¿Qué querés hacer con AAR?")
_s("q.sub", "Choose an action", "Elegí una acción")
_s("h.main", "AAR", "AAR")
_s("h.sub", "Action", "Acción")
_s("d.optimize", "Find unused skills/plugins and disable them reversibly", "Detectar skills/plugins sin uso y desactivarlos de forma reversible")
_s("d.config", "Curated AAR options with purpose and risk", "Opciones de AAR con propósito y riesgo")
_s("d.skills", "Inspect skills and plugins and their context cost", "Ver skills y plugins y su costo de contexto")
_s("d.metrics", "Tokens, cost and subagent usage", "Tokens, costo y uso de subagentes")
_s("d.context", "Context health, snooze and handoff", "Salud del contexto, posponer y traspaso")
_s("d.learn", "Per-project observed facts (opt-in)", "Hechos observados por proyecto (opt-in)")
_s("d.statusline", "Install or remove the AAR statusline", "Instalar o quitar la barra de AAR")
_s("d.doctor", "Install and context diagnostics", "Diagnóstico de instalación y contexto")
_s("d.restore", "Undo a previous optimization", "Deshacer una optimización previa")
_s("d.help", "What each command does", "Qué hace cada comando")
_s("d.exit", "Close the menu", "Cerrar el menú")
_s("d.group", "Open this group", "Abrir este grupo")
# settings purposes / risks
for _k, (_pe, _ps, _re, _rs) in {
    "profile": ("Model/effort/cache-TTL profile for projects", "Perfil de modelo/esfuerzo/TTL de caché", "Applied only via `aar profile apply` preview", "Solo se aplica con la vista previa de `aar profile apply`"),
    "search_coach.mode": ("Advice to use budgeted search", "Consejos de búsqueda con presupuesto", "off removes the advice", "off quita los consejos"),
    "loop_guard.mode": ("Warn on repeated identical tool calls", "Avisar ante llamadas repetidas idénticas", "off removes the warning", "off quita el aviso"),
    "loop_guard.threshold": ("Repeats before the loop warning", "Repeticiones antes del aviso de bucle", "Low values warn too often", "Valores bajos avisan demasiado"),
    "cache.cold_notice": ("Notice when the prompt cache went cold", "Aviso cuando la caché del prompt se enfrió", "None; informational", "Ninguno; informativo"),
    "abs_tokens.monitor": ("Context tokens where monitoring starts", "Tokens de contexto donde empieza el monitoreo", "Must stay below warning", "Debe ser menor que warning"),
    "abs_tokens.warning": ("Context tokens for the warning level", "Tokens de contexto del nivel de advertencia", "Must be between monitor and critical", "Debe estar entre monitor y critical"),
    "abs_tokens.critical": ("Context tokens for the critical level", "Tokens de contexto del nivel crítico", "Must stay above warning", "Debe ser mayor que warning"),
    "lifecycle.cooldown_turns": ("Turns between lifecycle notices", "Turnos entre avisos del ciclo de vida", "Low values interrupt more", "Valores bajos interrumpen más"),
    "lifecycle.cooldown_minutes": ("Minutes between lifecycle notices", "Minutos entre avisos del ciclo de vida", "Low values interrupt more", "Valores bajos interrumpen más"),
    "lifecycle.snooze_minutes": ("Default snooze for lifecycle notices", "Posposición por defecto de los avisos", "Long snooze hides real exhaustion warnings", "Posponer mucho oculta avisos de agotamiento"),
    "retention_days": ("Days AAR keeps its own state", "Días que AAR conserva su estado", "Shorter loses history sooner", "Menos días pierde historial antes"),
    "output_filter.enabled": ("Compact long tool output (experimental)", "Compactar salidas largas (experimental)", "Can hide output; raw stays recoverable", "Puede ocultar salida; el original es recuperable"),
    "ux.lang": ("Language of menus: auto, en, es", "Idioma de los menús: auto, en, es", "None", "Ninguno"),
}.items():
    _s("p." + _k, _pe, _ps)
    _s("r." + _k, _re, _rs)
_s("e.uncurated", "Key not available here: {k}", "Clave no disponible acá: {k}")
_s("e.missing", "Module {m} is not available in this install", "El módulo {m} no está disponible en esta instalación")
_s("ro.learn", "Read-only here: use /aar:learn", "Solo lectura acá: usá /aar:learn")
_s("ro.comm", "Read-only here (per-role output style)", "Solo lectura acá (estilo de salida por rol)")
_s("ro.sl.on", "AAR statusline installed; manage it with /aar:statusline", "Barra de AAR instalada; gestionala con /aar:statusline")
_s("ro.sl.off", "AAR statusline not installed; use /aar:statusline", "Barra de AAR no instalada; usá /aar:statusline")
_s("ro.local", "Local model/effort/TTL profile: preview with `aar profile apply`", "Perfil local de modelo/esfuerzo/TTL: vista previa con `aar profile apply`")

MENU = [{"id": i, "label_key": "m." + i, "skill": i, "group": g} for g, ids in (
    ("optimize", ("optimize", "context", "restore")), ("settings", ("config", "skills", "statusline")),
    ("insights", ("metrics", "learn", "doctor")), ("more", ("help", "exit"))) for i in ids]
MENU.sort(key=lambda e: ["optimize", "config", "skills", "metrics", "context", "learn", "statusline", "doctor", "restore", "help", "exit"].index(e["id"]))
GROUPS = ("optimize", "settings", "insights", "more")


def T(key, lang):
    return STR[key][lang if lang in ("en", "es") else "en"]


def lang(arg=None):
    if arg in ("en", "es"):
        return arg
    cfg, _ = A.load_config()
    c = (cfg.get("ux") or {}).get("lang", "auto")
    if c in ("en", "es"):
        return c
    return "es" if (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").lower().startswith("es") else "en"


def menu(lg):
    def opt(i, lk, dk):
        return {"id": i, "label": T(lk, lg), "description": T(dk, lg)}
    pages = [{"question": T("q.main", lg), "header": T("h.main", lg), "options": [opt("g:" + g, "g." + g, "d.group") for g in GROUPS]}]
    for g in GROUPS:
        o = [opt(e["id"], e["label_key"], "d." + e["id"]) for e in MENU if e["group"] == g]
        pages.append({"question": T("q.sub", lg), "header": T("h.sub", lg), "group": g, "options": o + [opt("back", "m.back", "d.group")]})
    return {"lang": lg, "pages": pages}


def _c(key, typ, default, choices=None, rng=None, experimental=False):
    return {"key": key, "type": typ, "choices": choices, "range": rng, "default": default, "scope": "aar-config", "experimental": experimental}


SETTINGS = [
    _c("profile", "choice", "balanced", ["balanced", "economy", "precision"]),
    _c("search_coach.mode", "choice", "advisory", ["advisory", "off"]),
    _c("loop_guard.mode", "choice", "advisory", ["advisory", "off", "record"]),
    _c("loop_guard.threshold", "int", 3, rng=[2, 10]),
    _c("cache.cold_notice", "bool", True),
    _c("abs_tokens.monitor", "int", 150000, rng=[1000, 10_000_000]),
    _c("abs_tokens.warning", "int", 250000, rng=[1000, 10_000_000]),
    _c("abs_tokens.critical", "int", 400000, rng=[1000, 10_000_000]),
    _c("lifecycle.cooldown_turns", "int", 6, rng=[1, 50]),
    _c("lifecycle.cooldown_minutes", "int", 20, rng=[1, 240]),
    _c("lifecycle.snooze_minutes", "int", 30, rng=[5, 480]),
    _c("retention_days", "int", 14, rng=[1, 365]),
    _c("output_filter.enabled", "bool", False, experimental=True),
    _c("ux.lang", "choice", "auto", ["auto", "en", "es"]),
]


def settings(lg):
    cfg, _ = A.load_config()
    out = []
    for s in SETTINGS:
        d = dict(s, current=_get(cfg, s["key"]), purpose=T("p." + s["key"], lg), risk=T("r." + s["key"], lg))
        out.append(d)
    return out


def _get(d, key):
    for k in key.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def _readonly(lg):
    cfg, _ = A.load_config()
    import aar
    sl = aar.statusline_state()[0]
    return [{"key": "communication.modes", "current": _get(cfg, "communication.modes"), "note": T("ro.comm", lg)},
            {"key": "statusline", "current": bool(sl), "note": T("ro.sl.on" if sl else "ro.sl.off", lg)},
            {"key": "learn.enabled", "current": _get(cfg, "learn.enabled"), "note": T("ro.learn", lg)},
            {"key": "profile.local", "current": None, "note": T("ro.local", lg)}]


def settings_set(key, raw, lg):
    s = next((x for x in SETTINGS if x["key"] == key), None)
    if not s:
        return 2, T("e.uncurated", lg).format(k=key)
    if s["type"] == "int":  # curated range is narrower than the engine's
        try:
            n = int(raw)
        except ValueError:
            return 2, f"ERROR {key}: must be an integer, got {raw!r}"
        if not s["range"][0] <= n <= s["range"][1]:
            return 2, f"ERROR {key}: out of range {s['range']}, got {n}"
    elif s["type"] == "choice" and raw not in s["choices"]:
        return 2, f"ERROR {key}: must be one of {', '.join(s['choices'])}, got {raw!r}"
    import aar  # lazy: aar imports ux only on demand
    return aar.config_set(key, raw)


def _emit(obj, as_json):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=1))
        return
    if "pages" in obj:
        for pg in obj["pages"]:
            print(pg["question"])
            for o in pg["options"]:
                print(f"  {o['id']:<12} {o['label']} - {o['description']}")
    else:
        for s in obj["settings"]:
            print(f"{s['key']} = {s['current']!r} (default {s['default']!r}) - {s['purpose']}; risk: {s['risk']}")
        for r in obj["readonly"]:
            print(f"{r['key']}: {r['note']}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # dispatch: optimize/restore pass the full argv to ux_optimize.main; lifecycle gets argv[1:]
    if argv[:1] in (["optimize"], ["restore"], ["lifecycle"]):
        name = "lifecycle" if argv[0] == "lifecycle" else "ux_optimize"
        try:
            mod = importlib.import_module(name)
        except ImportError as e:
            if e.name != name:  # an ImportError inside an existing backend is a real bug
                raise
            print(T("e.missing", lang(None)).format(m=name), file=sys.stderr)
            return 2
        return mod.main(argv if name == "ux_optimize" else argv[1:])  # ux_optimize.main gets "optimize ..."/"restore ..."
    ap = argparse.ArgumentParser(prog="aar ux", description="interactive UX backend")
    ap.add_argument("sub", choices=["menu", "settings"])
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--lang", choices=["en", "es"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_intermixed_args(argv)
    lg = lang(a.lang)
    if a.sub == "menu":
        _emit(menu(lg), a.json)
        return 0
    if a.rest[:1] == ["set"]:
        if len(a.rest) != 3:
            print("usage: aar ux settings set KEY VALUE", file=sys.stderr)
            return 2
        rc, msg = settings_set(a.rest[1], a.rest[2], lg)
        print(msg, file=sys.stderr if rc else sys.stdout)
        return rc
    _emit({"lang": lg, "settings": settings(lg), "readonly": _readonly(lg)}, a.json)
    return 0
