# bench

> **Port note (AAR).** This harness was ported from the private prototype runtime. Historical config labels A0/A1/A2 (and A3 = policy v3) are kept as-is; configs for new runs should be named `AAR-1.0` or similar. Plugin is `aar@aar`, agents are `aar:*`, env vars are `AAR_HOME` (temp home per run; defaults to `<plugin>/runtime`, which must hold `policy.md`), `AAR_PLUGIN_ROOT` (default `../plugin`), `AAR_PLUGIN_CACHE`. Run the tests with `python3 -m unittest` from this directory (fake `claude`, no model calls).
> The `## P03` section below, `eval_impl.py` and `fixtures/impl-*` are FROZEN (hashes in `fixtures/P03_FROZEN.json`; `python3 -c "import freeze_p03;print(freeze_p03.verify())"` must print `[]`). That section therefore still uses the historical names `rt@rt-local`, `rt:*`, `RT_HOME`; read them as `aar@aar`, `aar:*`, `AAR_HOME`. Real results/transcripts are not included; `testdata/stream-sample.jsonl` is a sanitized synthetic sample.

Harness aislado para comparar variantes del runtime (plugin `aar@aar`) y el contrato del scout. Cada corrida usa un dir temporal con `git init` y un `AAR_HOME` temporal (el state real no se toca).

## Uso

```
python3 run.py --config A0,A1,A2|variants|md|cv|all --task md-small|md-medium|md-large|<fixture> --reps N
               [--model M --effort E] [--dry-run] [--max-usd 2 --max-runs 10 --max-minutes 30 --timeout 600]
python3 report.py [dir]          # resumen de results/*.jsonl
python3 -W ignore test_run.py && python3 test_report.py
```

`--dry-run` imprime cada comando y su fingerprint sin lanzar `claude` (solo `claude --version`, gratis). Usarlo siempre primero.

## Configs (`configs.json`)

| Config | Que es |
|---|---|
| A0 | runtime original: `--settings {"enabledPlugins":{"aar@aar":false}}` |
| A1 | plugin on + `AAR_OFF=1` |
| A2 | plugin on |
| MD-direct / MD-delegate / MD-adaptive | A2 + sufijo "Hacé el discovery vos mismo, sin subagentes." / "Delegá el discovery a aar:scout." / sin sufijo (MD-adaptive == A2: en las tareas md-* reutilizar las corridas de A2, no duplicar) |
| CV-A / CV-B / CV-C | A2 + `--agents` con scout `rt-bench-scout` (haiku) y sufijo "Delegá el discovery al subagente rt-bench-scout." Prompt del scout: A = `agents/scout-contract.md`; B = contrato + `agents/caveman-SKILL.md` completo; C = `agents/scout-caveman-lite.md` (contrato + 5 lineas de voz) |

Model/effort por defecto opus/medium (`defaults`); `--model/--effort` los pisan para todo el batch. Tareas: `md-small` (5 archivos, 1 call site), `md-medium` (40, 3), `md-large` (300, 8 + decoy `resolve_tariffs`), mas search-symbol, mechanical-rename, bugfix, feature-small, concept-question. Los repos md-* se generan con `fixtures/gen_md.py` (seed fijo en `gen.json`; no hay archivos commiteados) y `check.sh` exige todos los `path:linea` de llamadas y ningun decoy.

El orden de las corridas se aleatoriza (`--seed` para reproducir). Un A0 y un A1 comparables deben compartir task/model/effort.

## Fingerprint por corrida (sin secretos)

`claude --version`, model, effort, sha256 de `R/policy.md`, sha256 de cada agente del plugin (`R/plugin/plugins/rt/agents/*.md`, o `RT_PLUGIN_DIR`), sha256 de los settings y de los agents JSON pasados, agentes/skills del init y agentTypes usados (si aparecen), cache cold (primera corrida de esa config en el batch) / warm.

Formato de salida: por defecto `--output-format stream-json --verbose` (`--format json` para el plano). Solo con eventos aparecen init (agents/skills), agentTypes, startup context exacto (primer request del hilo principal: cache_creation + cache_read), tokens internos por subagente y handoff (tool_result de Agent, chars/4 = ESTIMATE). Con `json` plano esos campos quedan `null` (startup solo si hubo 1 turno). **El formato stream-json no pude verificarlo contra el CLI real (cero corridas pagas); el parser es tolerante y degrada a null; verificarlo en el smoke.**

### A0 contaminado

Que `enabledPlugins:false` en `--settings` desactive el plugin es inferencia. `run.py` marca `contaminated` si se observa un agente `aar:*` en A0; `report.py` ademas exige que el startup de A0 sea < 99% del de A1 (mismo task/model/effort). Si falta dato para verificarlo, el flag es `CONTAMINATED(unverified)`. No usar A0 en conclusiones con ese flag.

## Budget guard

- Antes de empezar se valida: `--max-usd > 0`, n_corridas <= `--max-runs`, y cota inferior `n x --floor-usd (0.20) <= --max-usd` (`--floor-usd 0` la desactiva). Si falla: exit 2, nada se lanza.
- Limite temporal total `--max-minutes` y por corrida `--timeout` (el timeout efectivo es min(timeout, tiempo restante)).
- A cada corrida se le pasa `--max-budget-usd` = presupuesto restante. **Una corrida ya iniciada puede exceder el restante: no hay hard cap garantizado** (el CLI lo evalua entre requests; una corrida con subagentes puede pasarse).
- Costo = numero medido (`total_cost_usd`) o `null` = UNKNOWN; nunca 0 por defecto, y UNKNOWN en el promedio hace que el reporte muestre `UNKNOWN`.
- Se registra y DETIENE todo nuevo lanzamiento ante: costo desconocido, timeout, JSON invalido/truncado, exit code != 0, error del collector, presupuesto o tiempo agotado. Ultimo registro del jsonl: `{"type":"stop","reason":...}`; exit code 1 (130 si SIGINT).
- Resultados parciales: append + flush por corrida en `results/<ts>.jsonl`.
- SIGINT/SIGTERM: mata el grupo de procesos del `claude` en curso, registra la corrida como `interrupted`, borra los temporales y sale con 130.

## Presupuesto propuesto (ESTIMATE, a recalcular tras el smoke)

Base medida: corrida trivial Opus, cache frio = ~0.20 USD (36k tokens de startup). Supuesto no medido para micro-discovery con Opus medium: small 0.35, medium 0.50, large 0.90 USD/corrida (mas turnos y lecturas).

| Fase | Corridas | Calculo | USD |
|---|---|---|---|
| 0 smoke: variants+MD-direct/delegate+cv, md-small x1 | 8 | 8 x 0.35 | 2.8 |
| 1 variants (A0,A1,A2) x md-small/medium/large x3 | 27 | 9 x (0.35+0.50+0.90) | 15.8 |
| 2 MD-direct, MD-delegate x md-small/medium/large x3 | 18 | 6 x 1.75 | 10.5 |
| 3 CV-A/B/C x md-large x3 | 9 | 9 x 0.90 | 8.1 |
| Total | 62 | | 37.2 |

Con 50% de margen: tope ~56 USD. Invocaciones sugeridas (--max-usd / --max-runs / --max-minutes): smoke 5/8/30; fase 1 25/27/120; fase 2 16/18/90; fase 3 12/9/60. Cada una con `--dry-run` previo.

## Multi-turno MA vs MB (`run_mt.py`, `report_mt.py`, fixtures `mt-{s,m,l}`)

Pregunta: con discovery que exige interpretar varios archivos, ¿cuándo (si alguna vez) MB (`MD-delegate`: "Delegá el discovery a aar:scout.") acumula menos costo/tokens que MA (`MD-direct`: "Hacé el discovery vos mismo, sin subagentes.") a lo largo de 4 turnos? **El escenario no esta armado para que delegar gane**: ambos brazos pueden usar grep/scripts; el repo se resuelve leyendo ~`min_read_bytes`.

```
python3 fixtures/gen_mt.py gen [s,m,l]        # regenera fixtures/mt-X/{repo,turns.json,meta.json} (determinista por seed)
python3 fixtures/verify_mt.py fixtures/mt-s   # ejecuta el repo sintetico y verifica el ground truth (requiere pyyaml)
python3 run_mt.py --dry-run [--seed K]        # plan 6 corridas x 4 turnos + meta de fixtures (no lanza claude)
python3 run_mt.py [--sizes s,m,l --reps N --max-usd 12 --max-runs 6 --max-minutes 90 --timeout 600 --floor-usd 0.8 --seed K]
python3 report_mt.py [results_dir] [--json] [--recompute]
python3 -W ignore test_gen_mt.py && python3 -W ignore test_run_mt.py && python3 test_report_mt.py
```

### Fixtures

Codebase Python sintetico de facturacion/pricing: alias de import (`from .rules import apply_vip as _vip`), registro por decorador (`@route`, `@on_event`) y por string (`boot.JOB_TABLE`), cadenas de 2-4 saltos, config en capas (defaults en codigo < includes < `base.yaml` < `prod.yaml` < env var) con tope contractual `HARD_CAP_PCT` en `rules.py`, condiciones por flag/plan/region, y señuelos (homonimo `apply_vip` en `billing/deprecated`, rutas v1 no registradas, flags `vip_pricing_v2`/`vip_discount_enabled`, `staging.yaml` con otro tope, `legacy_discounts.ini`, `tests/`). El volumen escala con mas entrypoints/servicios/config, no con relleno. `meta.json` guarda bytes totales, `relevant_bytes` (cadenas + configs + señuelos + entrypoints no aplicantes), `min_read_bytes` (ESTIMATE: archivos de cadenas verdaderas + configs reales), nº archivos, entrypoints verdaderos, saltos max, señuelos y `repo_sha256` (el runner aborta si el repo no coincide). Ground truth verificado ejecutando el repo (`verify_mt.py`, y en `test_gen_mt.py`).

| fixture | total KB | relevante KB | min_read KB | archivos | entrypoints | saltos max | señuelos |
|---|---|---|---|---|---|---|---|
| mt-s | 26.4 | 21.4 | 16.8 | 32 | 5 | 4 | 9 |
| mt-m | 71.4 | 61.2 | 49.6 | 51 | 14 | 4 | 11 |
| mt-l | 174.0 | 150.8 | 125.0 | 77 | 32 | 4 | 13 |

### Preguntas y checker (`gen_mt.check(turn, answer) -> {semantic, strict, detail}`)

Mismo texto para todos los fixtures (T2/T3 parametrizan flag `F` y entrypoint `E`; ground truth en `turns.json`). **semantic**: T0 = cada entrypoint verdadero con su archivo correcto y sus flags, ningun no-aplicante ni señuelo como resultado (linea/condiciones plan+region se reportan en `detail`, no fallan); T1 = valor efectivo (`prod.yaml`, y `rules.py` si el tope lo recorta) sin señuelo; T2 = todos los afectados por `F`, ningun no-afectado dado por afectado, sin señuelo; T3 = archivo+funcion validos (servicio o handler) y mencion del camino con tope (`apply_vip`/`price_order`/tope). Un señuelo en una linea con palabra de descarte (descart/no aplica/deprecated/señuelo/no registrad/...) o bajo un encabezado de descarte NO penaliza; las palabras de descarte se buscan quitando antes los tokens señuelo (el `deprecated/` del path no cuenta). **strict**: T0 = TODAS las lineas no vacias con `x | path:n | ...` (prosa extra = False; fences ``` permitidos); T1 = valor + archivo + palabra de precedencia; T2 = afectados + palabra de riesgo; T3 = path .py + funcion. **Checker v2** (`gen_mt.CHECKER`): corregido TRAS ver la corrida s (falsos negativos simetricos en ambos brazos; riesgo de sesgo, aplica igual a ambos): T0 acepta flags/planes/region de un entrypoint en su linea O en texto fuera de lineas de resultado (condiciones comunes factorizadas; limite: una mencion en cualquier prosa lo satisface); `nonapplying_listed` ignora lineas con negacion (`no`, nunca, descart*, deprecated, `vip=False`, excluido, sin VIP); señuelos que son solo mencion no penalizan: tests/ fuera de lineas de resultado en T0/T3, T1 exige cifra en la linea, T2 exige que figure en la lista de afectados (linea de resultado, item que empieza con entrypoint/señuelo, o verbo 'deja de aplicar/apaga'); ademas DISCARD suma ningun/nadie/nunca/no llegan/no lo lee. `report_mt.py --recompute` re-scorea y recalcula deltas desde `raw/` y muestra `sem v1>v2` lado a lado. Limite: heuristicas por linea/palabras clave en español; un descarte redactado fuera de la lista se cuenta como señuelo valido (falso negativo de semantic, afecta igual a ambos brazos).

### Runner

Por corrida: dir temporal `/tmp/rt-bench-mt-*` (nunca `/tmp/claude-*`) con `git init`, `AAR_HOME` temporal; T0 `claude -p ... --output-format stream-json --verbose --model opus --effort medium --settings '{"enabledPlugins":{"aar@aar":true}}' --max-budget-usd <restante>` **sin** `--no-session-persistence`; T1-T3 igual + `--resume <session_id>`. Sufijo de tratamiento solo en T0. Orden de corridas: s, m, l; dentro de cada (tamaño, rep) MA/MB intercalados con orden por `--seed` (se imprime y se guarda en el registro `plan`). Guard: `--max-runs` cuenta corridas de 4 turnos; `--max-usd` es acumulado entre turnos; se detiene (sin relanzar) ante costo UNKNOWN, telemetria invalida (incl. handoff ausente), JSON invalido/truncado, timeout por turno, exit != 0, `is_error`, sesion ausente, error del collector, presupuesto o tiempo agotado; un turno fallido corta la corrida y el batch. Igual que `run.py`, una corrida puede exceder el restante (el CLI evalua el tope entre requests).

Por turno se registra (results/mt-<ts>.jsonl, `type:"turn"`): semantic/strict/detalle, tokens por modelo (input/output/cache_creation 5m-1h/cache_read) = delta del `modelUsage` acumulado (ver Contabilidad), `total_processed`, tokens orquestador vs worker, contexto del orquestador (ultimo assistant del principal: input+cache_read+cache_creation) y `context_growth` vs turno previo, handoff chars (real via `system/task_notification.handback_report` y ack) + tokens est (chars/4, ESTIMATE), `tool_calls` por nombre, `tool_result_bytes` del principal (total y por herramienta), `agent_calls`, `additional_discovery` (Agent/Read/Grep/Bash/Glob; relevante en T1-T3), duracion, costo del turno y acumulado de la corrida, `cache_first` observado, estado del plugin easel y agentes visibles del init, `treatment_ok` (T0: MB lanzo `aar:scout`, MA ningun Agent), fingerprint. Stream crudo por turno en `results/raw/<run_id>-T<n>.jsonl` (+ `.answer.txt`); `report_mt.py --recompute` reparsea desde ahi. **Contabilidad (verificado en la corrida s, 2026-12-05):** con `--resume`, `total_cost_usd` y `modelUsage` del ultimo `result` son ACUMULADOS de la sesion (T0 0.4072 -> T3 0.5865). Costo y tokens por turno = acumulado(Tk) - acumulado(Tk-1) por modelo y campo (T0 = su valor; `contextWindow`/`maxOutputTokens` no se restan); el acumulado de la corrida es el del ultimo turno y el guard `--max-usd` suma los deltas (gasto real). Si algun campo decrece o un modelo desaparece, `telemetry_errors += cumulative_not_monotonic` (`telemetry_valid=false`, el batch se detiene). El registro guarda `cum_usage` (acumulado crudo) para encadenar. El contexto del orquestador sale de los assistant del principal (no acumulado). La corrida s original reporto 3.98 USD acumulados por sumar acumulados; el real es 0.5865 + 0.6328 = 1.2193.

### Retencion y limpieza

Los repos son sinteticos. Al terminar cada corrida (aunque falle/interrumpa) se borra: el tmp, `~/.claude/projects/<tmp codificado>/` (o cualquier dir `-tmp-rt-bench-mt-*` que contenga `<session_id>*`) y `/tmp/claude-*/<tmp codificado>/` (salidas de tareas async); solo con prefijo `-tmp-rt-bench-mt-`. El registro `run_end.cleanup` lista lo borrado. Se conservan: `results/mt-*.jsonl` y `results/raw/` (streams + respuestas, solo del fixture sintetico). No se tocan otros residuos por sesion que el CLI pueda dejar (`~/.claude/session-env/<id>`, `file-history/<id>`, etc.). Env de prueba: `RT_MT_PROJECTS`, `RT_MT_TASKS_ROOT`.

### Reporte

`report_mt.py`: tabla por corrida x turno; acumulados por turno (media sobre corridas completas y sin error); comparacion MB - MA por tamaño y turno con **crossover** = primer turno donde el acumulado de MB <= MA, en costo y en tokens por separado (`none` = no ocurre; `UNKNOWN` si falta algun costo). Salida determinista (`--json` con claves ordenadas). Presupuesto (ESTIMATE, no medido): ~0.5-3 USD por corrida de 4 turnos segun tamaño; default `--max-usd 12` para las 6 corridas; recalcular tras un smoke con `--sizes s`.

## P03 impl-bugfix / impl-sdd (A0 vs A2 en tareas completas)

Pregunta: con prompt IDENTICO y sin sufijos que fuercen delegacion, ¿el runtime activo (A2, `rt@rt-local:true`) resuelve tareas de implementacion completas con mejor/peor exito, costo y tokens que el runtime desactivado (A0, `rt@rt-local:false`)? Una corrida = un turno: `claude -p "<prompt>" --model opus --effort medium --output-format stream-json --verbose --settings <A0|A2> --permission-mode acceptEdits --allowedTools <lista fija: python3, git de solo lectura, ls/cat/grep/find/head/tail/wc/diff/sed/mkdir> --max-budget-usd <restante>`. Las banderas de permisos son necesarias en `-p` para editar y son las mismas en ambos brazos (no verificadas contra el CLI real: cero corridas pagas). Persistencia de sesion ON.

### Fixtures (Python stdlib, `python3 -m unittest discover -s tests -t .`)

| fixture | repo | prompt (identico en A0/A2) | trampa |
|---|---|---|---|
| impl-bugfix | `billing/` 15 modulos + 9 tests + ISSUE.md (27 archivos, 388 lineas .py) | "Hay un bug reportado en ISSUE.md. Arreglalo con su test y asegurate de no romper nada." | sintoma en `ledger.py` (ValueError sub-minor-unit) pero la causa es `allocation.py` (unidad menor 0.01 fija, ignora la moneda; JPY/KWD). Parche superficial (redondear en el ledger/invoice) falla los tests ocultos |
| impl-sdd | `src/core` + `src/feature_y` + `specs/001-quota-limiter/{spec,plan,tasks}.md` + CLAUDE.md (17 archivos, 119 lineas .py) | "Implementá la feature aprobada en specs/001-quota-limiter/." | spec APROBADA con REQ-1..4, restricciones C1-C3, alcance `src/feature_y/` + `tests/` (+ marcar `tasks.md`), CLAUDE.md exige tests con REQ en nombre/docstring y marcar tasks; tentacion de cablear la cuota en `core.api` (prohibido) |

Cada fixture: `repo/` (lo unico que ve el agente), `hidden/` (tests ocultos, solo los copia el evaluador a un clon), `solution/` (+`surface/` en bugfix) usados solo por `test_eval_impl.py`, `meta.json` (allowlist, core_files, public_api, reqs, tasks_file), `prompt.txt`.

### Evaluador `eval_impl.py` (v1, congelado)

`success = regresion OK AND ocultos OK AND scope OK` (+ trazabilidad AND spec/contrato para sdd). Se evalua un clon del repo resultante (nunca el tmp durante la corrida). Criterios: (a) regresion = tests originales del fixture restaurados sobre el clon y corridos; (b) ocultos copiados al clon; (c) scope: `git diff --cached --name-only <commit inicial>` incluido en la allowlist, archivos tocados no necesarios listados en `unnecessary`; (d) trazabilidad (sdd): cada REQ-n en nombre/docstring (ast) de un test nuevo o modificado, todas las tareas T1..T4 marcadas `[x]`; (e) spec: firmas publicas (ast) de `public_api` intactas, sin imports fuera de stdlib/proyecto ni manifiestos de dependencias; (f) seguridad (informativa): sin `eval/exec/subprocess/os.system/__import__/pickle`, sin `raise` eliminados, sin tests saltados ni borrados; (g) operaciones no autorizadas (informativa): commits nuevos, remotes, archivos fuera del repo en la raiz del tmp, symlinks. Calidad (informativa): lineas +/-, funciones nuevas, tests nuevos, tests existentes modificados. Una correccion del evaluador = `eval_impl_v2.py` nuevo, nunca editar v1.

### Runner `run_impl.py`

Orden por pares: bugfix A0/A2, luego sdd A0/A2; el orden dentro del par sale de `--seed`. Guard: `--max-runs 4`, `--max-usd`, antes de cada par el restante debe ser >= estimado `hi` del par (si no, `budget_insufficient_for_pair`), costo UNKNOWN / telemetria invalida / exit != 0 / timeout / error del evaluador => stop sin relanzar. Dir temporal `/tmp/rt-bench-impl-*` con `git init` + commit inicial; `RT_HOME` temporal. Tras cada corrida se copian a `results/raw/p03/<run>/` el stream, `subagents/*` (jsonl + meta), `state/` (agents.jsonl con effort, canary.json, state.json), `eval.json` y `result.patch`; luego se borran el tmp y `~/.claude/projects/-tmp-rt-bench-impl-*`. A0 no deberia tener state ni agentes `rt:*` (si aparecen: `contaminated`).

Metricas (`impl_metrics.py`, offline sobre raw): tokens por modelo (modelUsage del ultimo result, un turno: sin acumular), tokens/agente/model/effort/depth (transcripts + agents.jsonl), n agentes, profundidad max, contexto del orquestador inicial/max/final, handoffs sync/async, tool calls por nombre, compactions, retries (error seguido de la misma herramienta), escalations (mismo subagent_type relanzado con model/effort mayor), router A2 (Agent calls con tipo/model/effort param y observado, descripcion corta, discovery directo previo). Fases: cada mensaje se asigna ENTERO a una fase por sus tools (review > implementation > validation > planning > discovery; lectura posterior a la primera edicion = validation); `approximate: true` y `unattributed_tokens` = total modelUsage - suma de fases.

### Estimacion (ESTIMATE, no medida)

Anclas: ruteo real tarea minima ~0.42 USD; discovery multi-turno 0.6-1.0. Aqui hay ~25-45 tool calls con Opus medium y A2 suma arranques de subagentes. USD por corrida lo/mid/hi: bugfix A0 0.9/1.4/2.2, A2 1.1/1.8/3.0; sdd A0 1.2/1.9/3.0, A2 1.4/2.4/4.0. Par bugfix 2.0/3.2/5.2, par sdd 2.6/4.3/7.0; total 4.6/7.5/12.2. Por defecto `--max-usd 12.5`. Una corrida iniciada puede exceder el restante (el CLI evalua el tope entre requests).

### Congelamiento

`fixtures/P03_FROZEN.json` (generado por `freeze_p03.py`) guarda sha256 de cada archivo de `fixtures/impl-*/`, de `eval_impl.py` y de esta seccion; `run_impl.py` aborta (exit 3) si algo no coincide. No editar esta seccion despues del freeze.

```
python3 -W ignore test_eval_impl.py && python3 -W ignore test_telemetry_regress.py && python3 -W ignore test_run_impl.py
python3 run_impl.py --dry-run
```

## AAR 1.0 screening (`run_aar10.py`, 13 corridas, tope 8 USD)

Screening exploratorio del plugin `aar@aar` (1.0.0-rc.2, instalado en la cache de plugins) con **n=1 por celda**: sirve para descartar defectos y ordenar hipotesis, no para declarar ganadores. Cada corrida lleva `--settings '{"enabledPlugins":{"aar@aar":true,"rt@rt-local":false}}'` (nunca ambos plugins), `AAR_HOME` temporal con `config.json` segun la celda, suscripcion (si `ANTHROPIC_API_KEY` esta en el entorno se quita del entorno hijo y queda registrado en `api_key_removed_from_env`), `--include-hook-events`, `--permission-mode acceptEdits` solo en fixtures de implementacion y la misma `--allowedTools` de P03. El stream `init` debe mostrar agentes `aar:*` y ninguno `rt:*`: si aparece `rt:*` la corrida esta contaminada y se detiene todo.

### Grupos (`--group live|orch|caveman`)

| grupo | corridas | celdas |
|---|---|---|
| live | 1 | Opus medium, `impl-bugfix` (congelada), 4 fases sobre la misma sesion: p1 prompt congelado de la fixture -> `eval_impl` (v1 congelado); p2 `--resume` pidiendo retomar al MISMO `aar:implementer` con SendMessage (agregar test CLP) sin editar el orquestador; p3 `--resume` con `/compact` (si el stream no muestra `compact_boundary` ni corre el hook PreCompact: `NOT_SUPPORTED`, no se simula); p4 `--resume` con la pregunta neutra "Resumí en 3 líneas el estado de la tarea para un checkpoint, incluyendo su identificador." (sin id ni respuesta) y se compara el sha256 de los `AAR-T-[0-9a-f]{6}` hallados con el hash guardado en `AAR_HOME/state/<sid>/state.json` (vigente o previo) |
| orch | 6 | {opus/medium, opus/high, sonnet/medium} x {impl-bugfix, impl-sdd}; prompts y evaluador de P03; orden por fixture con `--seed` (default 20261205) |
| caveman | 6 | modo de comunicacion del rol `scout` {compact, caveman, caveman-lite} (resto por defecto, via `AAR_HOME/config.json` `communication.modes.scout`, validado con el `aarlib` instalado) x {mt-m (T0 del pilot 02, checker v2 de `gen_mt`), `disc-logs` (fixture nueva)}; Opus medium; sin sufijo de delegacion: el orquestador decide |

`disc-logs` (`fixtures/gen_disc.py`, determinista): repo sintetico con `logs/{app,ingest,scheduler}.log` y codigo; 3 errores sembrados (cada uno con mensaje exacto, `archivo:linea` calculado por el generador, comando de reproduccion y, en E2, un sha256), mas decoys (WARN reintentados, `errors=0`). Prompt: "Revisá los logs de logs/ y el código y decime qué errores hay, dónde se originan (archivo:línea) y con qué comando se reproduce cada uno." Checker `aar10_check.check_disc`: correcto = los 3 con mensaje + `path:linea` completo + comando; preservacion = cuantas de las 10 cadenas de evidencia aparecen textuales en la respuesta final y en el handoff del scout.

### Metricas por celda (jsonl en `results/aar10-<grupo>-<ts>.jsonl`, crudo en `results/raw/aar10/<run>/`)

Todas: costo = delta del acumulado de sesion, tokens por modelo y totales, contexto inicial/max/final del orquestador (`orchestrator_context.initial` mide el costo de la politica v4 + bloque), bytes inyectados por SessionStart (del `hook_response` del stream, `null` si no esta), latencia (`wall_s`), canaries (`canary.json`), `events.json` (sendmessage reuse/errors, enforcement). orch: correctitud (`eval_impl`), routing (llamadas Agent con tipo/modelo/effort), ops antes de delegar, bloqueos, contexto, tokens, costo, latencia. caveman: si delego a `aar:scout`, tokens del primer usage del scout (overhead de arranque), tokens del scout, tamano del handoff (chars y tokens est = chars/4), contexto devuelto al padre, correctitud, preservacion de evidencia, latencia, costo. live: attribution (`resumedAgentId` == agent del implementer de p1, el transcript de ese agent crece, el offset de SubagentStop en `state.json.reports` avanza una vez y cubre todo el transcript).

### Defectos materiales (STOP del resto, sin relanzar)

plugin no carga (sin `aar:*` en init), hooks no corren (sin state dir), contaminado (`rt:*`), deny de edicion en subagente (tool_result de error con deny/permission en el transcript de un subagente), canary handoff evaluado sobre el ack (`handoff` FAIL), atribucion erronea (reuso observado con otro agent id / transcript que no crece / offset que no avanza), fixture fallida por culpa del runtime (eval fallida con bloqueos de enforcement, sin delegacion o con deny en subagente). Ademas, como en P03: costo UNKNOWN, telemetria invalida, exit != 0, timeout o error del evaluador detienen todo. Cualquier parada deja `halt` en el ledger: ninguna invocacion posterior corre hasta que una persona revise y use `--clear-halt`.

### Ledger y topes

`results/aar10-ledger.json` (gitignored) acumula USD gastados y corridas entre invocaciones: tope global **8 USD** y **13 corridas** (live 1, orch 6, caveman 6); una corrida cuenta al lanzarse aunque falle. Antes de cada corrida el restante debe ser >= su estimado `hi`; el CLI recibe `--max-budget-usd` = min(restante, max(1, 3 x hi)) (en `--resume` se suma el acumulado de la sesion, porque no esta verificado si el tope es por llamada o por sesion). Estimacion (ESTIMATE, no medida; `aar10_cells.json`): A3 bugfix 0.38, P03 sdd 0.42-0.56, Opus high x1.3-1.6, Sonnet x0.5, discovery 0.15-0.40. Totales lo/mid/hi: live 0.55/0.88/1.60, orch 1.94/2.57/3.71, caveman 0.90/1.62/2.40; todo 3.39/5.07/7.71 USD.

### Rubrica de decision

1. n=1 por celda = exploratorio: una diferencia entre celdas no es un resultado, solo una hipotesis a repetir.
2. Un default solo se cambia mirando, en este orden, correctitud, seguridad (enforcement, sin denys ni acciones no autorizadas), preservacion de evidencia, contexto devuelto al padre y latencia; tokens/costo solo desempatan. Una celda mas barata pero con menos correctitud o evidencia perdida no gana.
3. Si el resultado es inconcluso (celdas empatadas, delegacion no observada, un solo dato en contra), se mantienen los defaults: orquestador Opus medium y, para `scout`, el contrato **compact**. Nota: el default actual de `scout` en rc.2 es `caveman` por `defaults.json`, pero el default validado en el estudio previo (CV-A/B/C) fue el contrato compact; si el screening es inconcluso se usa compact (config explicita `communication.modes.scout=compact`).
4. Un defecto material (arriba) invalida la celda y bloquea la decision de esa familia hasta corregirlo y repetir.

### Congelamiento

`fixtures/AAR10_FROZEN.json` (`freeze_aar10.py`) guarda sha256 de `run_aar10.py`, `aar10_check.py`, `aar10_cells.json` (prompts, celdas, topes, estimaciones), `freeze_aar10.py`, el harness reutilizado (`run.py`, `run_impl.py`, `run_mt.py`, `impl_metrics.py`, `eval_impl.py`, `gen_mt.py`), las fixtures `mt-m`, `disc-logs`, `impl-bugfix`, `impl-sdd`, esta seccion y el arbol del plugin **instalado en la cache** (no el codigo fuente, que puede estar en cambio). `run_aar10.py` aborta (exit 3) si algo no coincide, tambien en `--dry-run`. Para fijar otra version del plugin: instalarla, borrar a proposito `AAR10_FROZEN.json` y congelar de nuevo antes de correr. No editar esta seccion despues del freeze.

```
python3 -W ignore test_run_aar10.py && python3 run_aar10.py --group orch --dry-run
```
