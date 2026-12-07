<div align="center">

<img src="docs/assets/banner-es.svg" alt="Adaptive Agent Runtime — Menos contexto. Mejor delegación." width="100%">

# Adaptive Agent Runtime

**Orquestación eficiente para agentes de código — actualmente para Claude Code.**

<a href="https://github.com/nicolaschiabrandozanotti/AAR/releases/tag/v1.3.1"><img alt="release: v1.3.1" src="https://img.shields.io/badge/release-v1.3.1-3579b8?style=for-the-badge"></a>
<a href="LICENSE"><img alt="license: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-397a65?style=for-the-badge"></a>
<a href="docs/compatibility.md"><img alt="Python: stdlib" src="https://img.shields.io/badge/Python-stdlib-397a65?style=for-the-badge"></a>
<a href="docs/compatibility.md"><img alt="platform: Linux tested" src="https://img.shields.io/badge/platform-Linux%20tested-466080?style=for-the-badge"></a>
<a href="README.md"><img alt="language: English" src="https://img.shields.io/badge/language-English-a45c32?style=for-the-badge"></a>

[Inicio rápido](#inicio-rápido) · [Control Center](#nuevo-en-v130-control-center) · [Capacidades](#capacidades) · [Ecosistema opcional](#ecosistema-opcional) · [Evidencia](#evidencia) · [Seguridad y limitaciones](#seguridad-y-limitaciones)

</div>

AAR mantiene la sesión principal enfocada en decisiones, delega según alcance y riesgo, y ofrece herramientas locales para recuperar, comprimir e inspeccionar información. Busca reducir trabajo innecesario **sin reemplazar tu metodología de ingeniería ni debilitar la seguridad**. No promete ahorros universales.

## Inicio rápido

Requisitos: Claude Code 2.1.337 (única versión probada), Python 3.9+ (ejecución probada en 3.12/3.13) y shell tipo POSIX. Linux probado; macOS, Windows nativo y WSL experimentales.


```bash
claude plugin marketplace add nicolaschiabrandozanotti/AAR
claude plugin install aar@aar
```

Reiniciá Claude Code y verificá la instalación. El marketplace de GitHub sigue HEAD; para fijar una versión, recomendamos el artefacto con checksum verificado. La instalación remota desde marketplace todavía no tiene smoke operacional.

```bash
claude plugin list
python3 ~/.claude/plugins/data/aar-aar/bin/aar doctor
```

<p>
<a href="https://github.com/nicolaschiabrandozanotti/AAR/releases/tag/v1.3.1"><img alt="descargar: v1.3.1" src="https://img.shields.io/badge/descargar-v1.3.1-3579b8?style=for-the-badge"></a>
<a href="docs/install.md"><img alt="guía: instalación / rollback" src="https://img.shields.io/badge/gu%C3%ADa-instalaci%C3%B3n%20%2F%20rollback-466080?style=for-the-badge"></a>
</p>

No requiere API key adicional, paquetes Python ni servicios externos. AAR usa tu acceso existente a Claude Code. Para usar el CLI fuera de Claude Code después de la primera sesión, usá el shim Python anterior o agregalo al PATH/alias de tu shell; en este README, `aar` representa ese comando.

## Nuevo en v1.3.0: Control Center

Después de reiniciar Claude Code, escribí `/aar:menu`. Los 13 comandos nuevos son de invocación manual y sus descripciones no se cargan al iniciar. Los menús usan AskUserQuestion en el modo interactivo y ofrecen un menú de texto sin mutaciones cuando esa herramienta no está disponible.

<p align="center"><img src="docs/assets/control-center-es.svg" alt="Ilustración del menú de AAR y selección múltiple del optimizador" width="100%"></p>

*Recreación ilustrativa basada en la prueba interactiva de RC.3; no es una captura ni una medición de ahorro real.*

| Comando | Función |
|---|---|
| `/aar:menu` | Menú principal; indica el comando que sigue. |
| `/aar:optimize` | Escaneo, selección múltiple, estimación, preview y confirmación. |
| `/aar:skills` · `/aar:plugins` | Optimizador filtrado por componente. |
| `/aar:config` · `/aar:statusline` | Ajustes seleccionados y barra de estado. |
| `/aar:metrics` · `/aar:doctor` | Métricas locales y diagnósticos. |
| `/aar:context` · `/aar:handoff` | Salud, posponer avisos y preparar continuidad. |
| `/aar:learn` | Inspeccionar y gestionar aprendizaje opt-in. |
| `/aar:restore` · `/aar:help` | Restaurar una optimización y consultar ayuda. |

El optimizador distingue RECOMMENDED, CANDIDATE, PROTECTED, IN_USE y UNKNOWN. Con menos de cinco sesiones, los componentes sin uso observado son candidatos manuales, no recomendaciones automáticas. La estimación corresponde a tokens de descripciones (caracteres/4), no al contexto completo, costo ni cuota. El preview no cambia los ajustes del proyecto; guarda un plan local ligado a un token. Aplicar requiere confirmación explícita y está sujeto a permisos nativos. La restauración recupera el archivo de ajustes locales completo; revisá posibles cambios posteriores. En worktrees se usa el checkout principal. Las skills individuales de plugins y la gestión de MCP no están soportadas.

El Lifecycle Manager está activo por defecto, de forma advisory: considera contexto, compactaciones, canaries, agentes activos y checkpoints; deduplica avisos y permite posponerlos. Nunca ejecuta `/clear` ni `/compact`. La statusline separa cobertura de canaries, incumplimientos de formato y fallos de salud del contexto.

**Validación:** menú nativo, navegación, interfaz de selección múltiple, clasificación y estimaciones individuales observados en RC.3 por el mantenedor con Claude Code 2.1.337. Aplicación y restauración mediante AskUserQuestion no se completaron en esa prueba; cuentan con pruebas deterministas. La detección de tarea terminada no está implementada. Consultá [la guía interactiva](docs/interactive-ux.md) y el [CHANGELOG](CHANGELOG.md).

### Parche v1.3.1: fiabilidad operacional

Basado en sesiones reales de desarrollo. Corrige la deduplicación y clasificación de mensajes a agentes (reanudados, encolados, errores y desconocidos), distingue continuaciones de posibles correcciones, mejora la resolución de sesiones y worktrees y muestra UNKNOWN/NO DATA cuando faltan métricas. Las operaciones que escriben requieren un identificador de sesión explícito o el identificador de entorno validado.

La política advisory recomienda respetar el effort predeterminado del rol y perfil, elevándolo cuando el riesgo o la complejidad técnica lo justifican. Conserva los controles de calidad y seguridad. No hay ahorros de tokens, costo ni cuota medidos para este parche.

**Cambio de CLI:** `aar metrics` sin flags ya no selecciona el transcript global más reciente. Si hay varias sesiones candidatas y no se puede identificar la actual, indicá `--session ID`. Los rangos explícitos `--today`, `--week` y `--all` se mantienen. Los mensajes encolados no confirman entrega; la métrica de correcciones con evidencia sigue siendo heurística.

[Detalles y compatibilidad](CHANGELOG.md#131---2026-12-07).

## Capacidades

| Capacidad | Qué hace |
|---|---|
| **Orquestación** | Política de ruteo, propiedad temprana, reutilización de agentes y entregas compactas. |
| **Contexto y caché** | Diagnósticos, avisos de caché frío, canaries y checkpoints; no ejecuta /clear automáticamente. |
| **Recuperación** | `aar q` ofrece nueve modos, presupuestos, paginación y omisiones explícitas. |
| **Serialización** | `aar fmt` selecciona Raw, JSON compacto o un subconjunto TOON con round-trip. |
| **Perfiles de contexto** | `aar ctx` permite planificar, aplicar explícitamente y restaurar ajustes por proyecto. |
| **Observabilidad** | Métricas locales, estado opcional en la statusline y paquetes de evidencia. |

<p align="center"><img src="docs/assets/routing-es.svg" alt="Diagrama de ruteo adaptativo" width="100%"></p>

La sesión principal puede resolver pedidos simples directamente; la exploración amplia y la implementación usan la ruta mínima suficiente. El modelo y effort se declaran en cada agente; no se garantiza una selección óptima para toda tarea.

<details>
<summary><strong>Conocé los seis agentes por rol</strong></summary>

| Agente | Model | Effort | Responsabilidad |
|---|---|---|---|
| `aar:scout` | Haiku | low | Exploración de solo lectura |
| `aar:researcher` | Haiku | medium | Investigación con fuentes |
| `aar:worker` | Haiku | medium | Cambios mecánicos y acotados |
| `aar:implementer` | Sonnet | medium | Implementación, pruebas y entrega |
| `aar:reviewer` | Sonnet | high | Revisión independiente |
| `aar:auditor` | Opus | high | Auditoría crítica y arquitectura |

</details>

### Herramientas que podés usar

<p align="center"><img src="docs/assets/terminal-es.svg" alt="Terminal ilustrativa con comandos AAR" width="100%"></p>

*Ilustración, no captura de una sesión real.*


```bash
aar q grep TODO
aar fmt data.json
aar doctor context --startup
aar doctor cache
aar metrics --efficiency
```

El backend de búsqueda por defecto es git grep / Python; `rg` es experimental y opt-in. Search Coach y Loop Guard avisan por defecto, no reescriben comandos obligatoriamente. La adopción autónoma de `aar q` todavía no está demostrada.

### Perfiles opcionales por proyecto


```bash
aar ctx inventory
aar ctx plan -o plan.json
aar ctx apply plan.json   # dry run
aar ctx apply plan.json --yes
aar ctx restore
```

Revisá el plan antes de aplicarlo. Los cambios afectan los ajustes locales del proyecto, con backups; no elimines controles de seguridad ni gates necesarios. Aplicá entre sesiones. Los perfiles de modelo/effort/TTL y el aprendizaje operacional siguen experimentales.

## Ecosistema opcional

AAR funciona solo. Instalá únicamente los complementos que necesitás; son proyectos independientes, no dependencias obligatorias ni combinaciones validadas universalmente.

| Complemento | Qué aporta |
|---|---|
| [**Ponytail**](https://github.com/DietrichGebert/ponytail) | Minimalismo de implementación y statusline; AAR puede envolver la existente. |
| [**Concise**](https://github.com/o4f6bgpac3/concise) | Estilo de comunicación breve. Alternativa a modos de compresión superpuestos. |
| [**Superpowers**](https://github.com/obra/superpowers) | Diseño, planificación, TDD, revisiones y disciplina de ingeniería. |
| [**Caveman**](https://github.com/JuliusBrussee/caveman) | Modo compacto incluido parcialmente en AAR; no requiere otra instalación. |
| [**ripgrep**](https://github.com/BurntSushi/ripgrep) | Backend experimental de búsqueda; instalalo según el sistema operativo. |

<details>
<summary><strong>Comandos de instalación opcionales</strong></summary>

#### [Ponytail](https://github.com/DietrichGebert/ponytail)


```bash
claude plugin marketplace add DietrichGebert/ponytail
claude plugin install ponytail@ponytail
```

#### [Concise](https://github.com/o4f6bgpac3/concise)


```bash
claude plugin marketplace add o4f6bgpac3/concise
claude plugin install concise@concise
```

#### [Superpowers](https://github.com/obra/superpowers)


```bash
claude plugin marketplace add obra/superpowers
claude plugin install superpowers@superpowers-dev
```

#### [Caveman](https://github.com/JuliusBrussee/caveman)


```bash
aar config set communication.modes.scout caveman
```

Ponytail puede requerir Node.js; seguí sus requisitos oficiales. Los comandos de Superpowers de arriba usan su marketplace de desarrollo; su README también documenta el marketplace oficial. Revisá las instrucciones actuales de cada proyecto. Instalá ripgrep desde su [guía oficial](https://github.com/BurntSushi/ripgrep#installation).

</details>

### Conservá tu statusline existente


```bash
aar statusline install --wrap           # preview
aar statusline install --wrap --apply   # apply
aar statusline uninstall                # restore previous
```

Usá el wrapper para conservar una statusline existente como Ponytail. Sin statusline previa, usá `aar statusline install --apply`. Concise y Caveman pueden superponerse; empezá por los handoffs compactos de AAR en vez de acumular modos. Superpowers y las reglas SDD/TDD del proyecto siguen gobernando las fases y quality gates.

## Evidencia

<p align="center"><img src="docs/assets/benchmarks-es.svg" alt="Dos experimentos aislados: 75,6% menos tokens iniciales; 80,4% menos bytes serializados" width="100%"></p>

| Experimento | Cambio observado | Alcance |
|---|---|---|
| S6 | 32,190 → 7,853 tokens de prompt | Un prompt Haiku sin herramientas nativas; principalmente conectores. |
| S5′d | 38,935 → 7,638 bytes | Un fixture de wrapper/serialización del RC, no tokens; no compara la salida persistida nativa. |
| TOON | 240/240 | Fixtures oficiales del subconjunto declarado; 324 fuera del alcance. |

Son resultados históricos aislados, no ahorros end-to-end. El codificador cambió después de RC.1; no se regeneró el benchmark de tamaños. Delegar puede agregar costo y latencia. Los estimados a precio de lista de API no son consumo de cuota de suscripción.

**No afirmamos ahorros universales de tokens, costo ni cuota.**

[Benchmarks completos](docs/benchmarks.md) · [Smokes operacionales](docs/smoke-1.2.md) · [Conformidad TOON](docs/serialization.md)

## Seguridad y limitaciones

> [!IMPORTANT]
> AAR es un guardrail heurístico, no un sandbox. Los permisos y el sandbox nativos de Claude Code son la frontera de seguridad. **Nunca agregues allowlists amplias de comandos AAR** (incluidos `aar run` y `aar q`); los wrappers y la recuperación pueden quedar fuera de reglas deny/ask sobre comandos internos o Read. Mantené `aar run` deshabilitado salvo que entiendas y aceptes explícitamente la limitación. No uses permisos amplios en repositorios no confiables.

| Ajuste | Predeterminado |
|---|---|
| `profile` | balanced |
| `loop_guard.mode` / `search_coach.mode` | advisory |
| Lifecycle Manager | activo, advisory |
| `run.enabled` | false |
| `output_filter.enabled` | false |
| `learn.enabled` | false |

AAR no envía telemetría externa. El estado local y las salidas guardadas opcionalmente pueden contener datos sensibles; la purga es oportunista, no garantiza eliminación programada. Los canaries son señales heurísticas, no pruebas de salud del contexto. v1.2.0 tuvo un fallo intermitente sin causa identificada (1 de 15 corridas); durante el desarrollo de v1.3.0 se reportó otro fallo no reproducido en corridas limpias. En v1.3.1 se reportaron 625 tests aprobados, 7 omitidos y ninguno fallido, además de un archivo con 8 tests cuyo conteo no se imprime y que terminó con código 0. La terminación de procesos del wrapper tiene límites conocidos; consultá Seguridad. Solo Claude Code está soportado como host.

[Leé la política de seguridad](SECURITY.md) · [Compatibilidad](docs/compatibility.md)

## Mantenimiento


```bash
claude plugin marketplace update aar
claude plugin update aar@aar
```

Para instalaciones fijadas, usá el instalador de artefactos en lugar de seguir HEAD del marketplace. Reiniciá tras actualizar. Si instalaste la statusline, restaurala antes de eliminar el plugin.


```bash
aar statusline uninstall
claude plugin uninstall aar@aar
```

Consultá la [guía de instalación](docs/install.md) para backups, cambio de versión, rollback y retención de datos.

## Documentación

| Guía | Guía |
|---|---|
| [Instalación y rollback](docs/install.md) | [Arquitectura](docs/architecture.md) |
| [Control Center](docs/interactive-ux.md) | [Comandos y límites](docs/interactive-ux.md#limitations) |
| [Configuración](docs/configuration.md) | [Optimización activa](docs/active-optimization.md) |
| [Resolución de problemas](docs/troubleshooting.md) | [Compatibilidad](docs/compatibility.md) |
| [Seguridad](SECURITY.md) | [Changelog](CHANGELOG.md) |
| [Referencia detallada de v1.2.0](https://github.com/nicolaschiabrandozanotti/AAR/blob/v1.2.0/README.md) | [Licencia y créditos](NOTICE) |

Se aceptan contribuciones: pruebas multiplataforma, comparaciones reproducibles de workloads, documentación e integraciones más seguras. Reportá vulnerabilidades de forma privada según SECURITY.md. Apache-2.0; créditos de terceros en NOTICE.

<div align="center">

<img src="docs/assets/logo.svg" width="76" alt="AAR logo">

**Eficiencia por diseño. Evidencia antes que promesas.**

[GitHub](https://github.com/nicolaschiabrandozanotti/AAR) · [Releases](https://github.com/nicolaschiabrandozanotti/AAR/releases) · [English](README.md)

</div>
