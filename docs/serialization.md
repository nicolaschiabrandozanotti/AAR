# Serialization bench: JSON, CSV, TSV, TOON

Question: would a tool result cost fewer tokens in another format, without losing information? Offline and deterministic: `python3 benchmarks/serialization_bench.py [--rows N]` (stdlib only; tests in `benchmarks/test_serialization_bench.py`).

## Method

- Datasets (synthetic, seeded): `sql_rows` (ints, decimals as strings, floats, nulls, booleans, unicode names, commas/quotes/tabs/newlines in text), `mcp_nested` (nested MCP-like JSON), `git_log` (flat records), `test_results` (nested failures with traces), `logs` (heterogeneous keys).
- Formats: pretty JSON (indent 2), minified JSON, CSV (`csv` module), TSV (escapes `\t`, `\n`, `\r`, `\\`; `\N` is null), TOON.
- TOON is a **minimal subset** of toonformat.dev (own implementation, MIT-licensed specification, see `NOTICE`): comma delimiter, 2-space indent, tabular arrays `key[N]{f1,f2}:`, inline primitive arrays `key[N]: a,b`, `- ` list items for everything else, empty arrays as `[]`. Conformance against the official fixtures: see "Conformance" below. Real TOON may still differ in size.
- Sizes: UTF-8 bytes [MEASURED]. Tokens: `tiktoken` was not importable offline on the measuring machine, so tokens are **[ESTIMATE bytes/4]** (the script switches to `[MEASURED o200k proxy, not Claude tokenizer]` when `tiktoken` and its encoding are available). Claude token counts were not measured.
- Round trip: each format is decoded without a schema and compared with the original value. "lossless" means equal values and types; otherwise the exact loss is listed (`type(int->text)` = an integer came back as text, `null_to_empty`, `absent_key_filled` = a missing key came back as an empty cell).
- Explanation cost: one-time tokens of the shortest instruction a model needs to read the format (0 for JSON and CSV, which are assumed known): TSV ~41, TOON ~62 [ESTIMATE].
- Break-even n: the smallest number of rows/items from which the format, explanation included, stays cheaper than minified JSON for every larger size tested (up to 1000).

## Results (n = 100)

Serialization bench: n=100 rows/items per dataset; sizes in UTF-8 bytes [MEASURED]; tokens [ESTIMATE bytes/4]
| dataset | format | bytes | tokens | explanation tokens | round-trip | break-even n vs minified JSON |
|---|---|---:|---:|---:|---|---|
| sql_rows | pretty JSON | 14922 | 3731 | 0 | lossless | - |
| sql_rows | minified JSON | 10121 | 2531 | 0 | lossless | baseline |
| sql_rows | CSV | 4164 | 1041 | 0 | LOSSY: null_to_empty x14, type(bool->text) x100, type(float->text) x100, type(int->text) x186 | 1 |
| sql_rows | TSV | 4094 | 1024 | 41 | LOSSY: type(bool->text) x100, type(float->text) x100, type(int->text) x186 | 4 |
| sql_rows | TOON (subset) | 4778 | 1195 | 62 | lossless | 6 |
| mcp_nested | pretty JSON | 34946 | 8737 | 0 | lossless | - |
| mcp_nested | minified JSON | 18015 | 4504 | 0 | lossless | baseline |
| mcp_nested | CSV | n/a | n/a | n/a | not a flat list of rows | n/a |
| mcp_nested | TSV | n/a | n/a | n/a | not a flat list of rows | n/a |
| mcp_nested | TOON (subset) | 22257 | 5565 | 62 | lossless | never up to 1000 |
| git_log | pretty JSON | 19821 | 4956 | 0 | lossless | - |
| git_log | minified JSON | 15020 | 3755 | 0 | lossless | baseline |
| git_log | CSV | 7551 | 1888 | 0 | LOSSY: type(int->text) x300 | 1 |
| git_log | TSV | 7451 | 1863 | 41 | LOSSY: type(int->text) x300 | 3 |
| git_log | TOON (subset) | 8041 | 2011 | 62 | lossless | 5 |
| test_results | pretty JSON | 15423 | 3856 | 0 | lossless | - |
| test_results | minified JSON | 9472 | 2368 | 0 | lossless | baseline |
| test_results | CSV | n/a | n/a | n/a | not a flat list of rows | n/a |
| test_results | TSV | n/a | n/a | n/a | not a flat list of rows | n/a |
| test_results | TOON (subset) | 10349 | 2588 | 62 | lossless | never up to 1000 |
| logs | pretty JSON | 10654 | 2664 | 0 | lossless | - |
| logs | minified JSON | 7629 | 1908 | 0 | lossless | baseline |
| logs | CSV | 4005 | 1002 | 0 | LOSSY: absent_key_filled x196, null_to_empty x20, type(float->text) x34, type(int->text) x50 | 1 |
| logs | TSV | 4004 | 1001 | 41 | LOSSY: absent_key_filled x196, type(float->text) x34, type(int->text) x50 | 6 |
| logs | TOON (subset) | 8405 | 2102 | 62 | lossless | never up to 1000 |

break-even n = smallest row/item count from which the format, one-time explanation included, stays below minified JSON; 'n/a' = format cannot represent the dataset.

## Reading the results

- Only flat, uniform lists of records shrink a lot: TOON and TSV need roughly half the bytes of minified JSON (`sql_rows`, `git_log`), and break even after 3 to 6 rows.
- Nested results (`mcp_nested`, `test_results`) and heterogeneous records (`logs`) do not benefit: TOON falls back to list items and is larger than minified JSON at every size tested (`never up to 1000`). CSV/TSV cannot represent nesting.
- CSV and TSV are lossy without a schema: numbers, booleans and floats come back as text, and CSV also merges null with the empty string; for heterogeneous records they cannot tell a missing key from an empty value. TSV keeps nulls (`\N`) but not types.
- TOON round-trips every dataset losslessly (types, nulls, nesting, number text of the values used here, unicode, tricky strings).
- Pretty JSON costs 1.3x to 1.9x the bytes of minified JSON for no added information.

## Decision

- **Minified JSON stays the format** for anything AAR produces or rewrites (it is what the Bash output filter already emits): ACTIVE. It is lossless on every dataset and has no explanation cost.
- **TOON: EXPERIMENTAL, not enabled anywhere.** It is the only alternative that is lossless and clearly smaller, and only for flat uniform lists of at least ~6 rows. What is missing before it could be recommended: (1) whether a model reads TOON as reliably as JSON (not measured here: this is a size benchmark, not an accuracy benchmark), (2) real Claude token counts, (3) a conformance-tested encoder (done for the subset, see Conformance; the other two remain open). Until then a producer under your control (a script, an MCP server of your own) may emit it for large tabular results; AAR does not convert tool results to it.
- **CSV and TSV: REJECTED for results where types or nulls matter** (they lose them). Acceptable only for purely textual columns the reader will not compute on.
- **Pretty JSON: avoid for machine output** (DOCUMENTARY).

## Conformance (official TOON fixtures)

Run on 2026-12-06 against github.com/toon-format/spec at commit `d68168709c9aa0999f015717ec9d6d76ae47db76` (SPEC.md version 4.4, MIT; fixture files are tagged `4.0`; 564 fixtures: 404 decode + 160 encode). Not vendored: the test skips unless `AAR_TOON_SUITE=<checkout of the spec repo>` is set (`AAR_TOON_SUITE=/path/to/spec python3 -m unittest tests.test_serialize`).

| result | count | meaning |
|---|---:|---|
| PASS | 240 | in the declared subset, output/decoding identical to the fixture |
| FAIL (in subset) | 0 | none left (6 real bugs fixed, see below) |
| OUT OF SUBSET, fixture options / error expectations | 277 | non-default delimiter or indent, `strict` options, `shouldError` cases, whole files `delimiters`, `objects-keyed`, `comments`, `validation-errors`, `indentation-errors` |
| OUT OF SUBSET, default options | 47 | nested tabular field groups `{a{b,c}}`, keyed tabular `key[N:]{..}`, `\uXXXX` escapes and control characters (we refuse them: JSON fallback), BOM / NBSP / whitespace-tolerant decoding, unquoted keys outside `[A-Za-z_][A-Za-z0-9_.]*`, tabular arrays whose rows list keys in a different order (we keep order, so they use list items), and conservative extra quoting of strings with non-ASCII whitespace |

The 47 are listed by name in `tests/test_serialize.py` (`OUT_OF_SUBSET`); the test fails if one of them starts passing or any other fixture fails. Bugs found and fixed: non-ASCII digits and trailing newline matched as numbers/keys, leading-zero numbers decoded as numbers, `#`-leading and `+1` strings left unquoted, empty arrays encoded as legacy `key[0]:` instead of `key: []`, arrays inside list items indented and tabulated differently from spec 4.x, and header-shaped text without a colon crashing the decoder.

**Declared subset**: encoder and decoder for what the encoder emits (comma delimiter, 2-space indent, no comments, no options, one JSON document); the decoder also accepts the legacy `key[0]:` empty form. Anything else is not TOON-encoded: `aar fmt`/`select` verifies every TOON output by decoding it and comparing with the original under strict type equality, and falls back to minified JSON, then raw.

## What is preserved (verified in `tests/test_serialize.py`)

- Round trip: exact (values and types, key order, nesting) or the output is not TOON.
- Numbers: arbitrary-size ints stay ints; floats such as `1e-7` keep full precision (exact decimal text); `-0.0` is never turned into `0` (select falls back to minified JSON); NaN, Infinity and duplicate keys are never converted (JSON fallback).
- Types: `true`/`false`/`null`, number-like strings (`"123"`, `"1e5"`, `"007"`) and literals-as-strings come back as strings.
- Unicode: non-BMP characters pass through untouched; control characters other than `\n \r \t` force the JSON fallback.
- Keys needing quotes (spaces, digit-first, empty, quotes, trailing newline) are quoted and round-trip.
- Non-JSON input is returned raw.

## Lossless compression vs partial views

- `aar fmt` (`select`): lossless compression. Output decodes back to exactly the input, or the tool emits JSON/raw instead.
- `aar run` TOON row view (over-budget uniform tables): a lossy VIEW. It shows whole first/last rows and the row counts in the header (`stdout as toon (rows K of N shown; view, not lossless)`); the full output is recovered from the raw copy with `aar raw show`. Never treat that view as the complete data.
