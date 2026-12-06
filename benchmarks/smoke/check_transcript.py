#!/usr/bin/env python3
"""Deterministic check of a smoke transcript: check_transcript.py <transcript.jsonl> <S1|S2|S3|S4> [--aar-home DIR].
S2/S3 print PASS / FAIL / INCONCLUSIVE (criteria frozen in docs/smoke-s2-s3.md; --aar-home = the temporary AAR_HOME, state evidence for S2).
S5/S5P/S7 (and S6 with --baseline <baseline transcript>): docs/smoke-1.2.md.
Exit 0 = PASS, 1 = FAIL, 3 = INCONCLUSIVE (S2/S3/S5/S5P/S6/S7), 2 = usage."""
import json, os, re, stat, sys

ERR, STDERR = "error: probe failure at x.py:12", "probe stderr line"


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for ln in f:
            try:
                rows.append(json.loads(ln))
            except ValueError:
                pass
    return rows


def contexts(rows):
    """[(index, text)] of hook_additional_context attachments."""
    out = []
    for i, r in enumerate(rows):
        a = r.get("attachment") if r.get("type") == "attachment" else None
        if isinstance(a, dict) and a.get("type") == "hook_additional_context":
            c = a.get("content")
            out.append((i, "\n".join(c) if isinstance(c, list) else str(c)))
    return out


def n_tool_uses(rows, upto):
    return sum(1 for r in rows[:upto] if r.get("type") == "assistant" for b in (r.get("message") or {}).get("content") or []
               if isinstance(b, dict) and b.get("type") == "tool_use")


def result_blocks(msg, tid):
    return [b for b in (msg or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == tid]


def s1(rows):
    """PRIMARY: the user entry carrying the probe's tool_result (what Claude Code resends to the model).
    SECONDARY: a matching api-request-blob, only if one exists. toolUseResult (original output) is reported, never failed on."""
    tid = next((b.get("id") for r in rows if r.get("type") == "assistant" for b in (r.get("message") or {}).get("content") or []
                if isinstance(b, dict) and b.get("type") == "tool_use" and "probe_output.sh" in json.dumps(b.get("input"))), None)
    if tid is None:
        return ["no Bash tool_use of probe_output.sh"]
    prim = [r for r in rows if r.get("type") == "user" and result_blocks(r.get("message"), tid)]
    if not prim:
        return ["no user entry with the probe tool_result"]
    txt = json.dumps([result_blocks(r.get("message"), tid) for r in prim])
    bad = []
    check(txt, bad, "result")
    orig = any("SENTINEL_MID" in json.dumps(r.get("toolUseResult")) for r in prim)
    print(f"info: toolUseResult still has SENTINEL_MID: {orig}", file=sys.stderr)
    for r in rows:
        if r.get("type") == "api-request-blob" and result_blocks(r.get("message"), tid):
            check(json.dumps(r.get("message")), bad, "api-request-blob")
    m = re.search(r"saved at (\S+?) ", txt.replace("\\u2014", " "))
    if not m:
        bad.append("raw path not found in marker")
    elif not os.path.isfile(m.group(1)):
        bad.append("raw file missing: " + m.group(1))
    else:
        if stat.S_IMODE(os.stat(m.group(1)).st_mode) != 0o600:
            bad.append("raw file mode is not 0600")
        with open(m.group(1), encoding="utf-8", errors="replace") as f:
            if "SENTINEL_MID" not in f.read():
                bad.append("raw file lacks SENTINEL_MID")
    return bad


def check(txt, bad, where):
    if "[AAR output filter" not in txt:
        bad.append(f"{where}: filter marker absent")
    if "SENTINEL_MID" in txt:
        bad.append(f"{where}: SENTINEL_MID present (both outputs delivered or filter not applied)")
    for what, ok in (("error line", ERR in txt), ("stderr line", STDERR in txt), ("exit code 3", re.search(r"[Ee]xit code:? 3", txt) is not None)):
        if not ok:
            bad.append(f"{where}: {what} missing")


PASS, FAIL, INCONCLUSIVE = "PASS", "FAIL", "INCONCLUSIVE"
S2_CMD = "bash -c 'echo boom >&2; exit 3'"
S3_CMDS = ["grep -rn TODO .", "grep -rn FIXME ."]


def tool_uses(rows):
    """[(row index, tool_use block)] in transcript order."""
    return [(i, b) for i, r in enumerate(rows) if r.get("type") == "assistant"
            for b in (r.get("message") or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"]


def tool_results(rows):
    """{tool_use_id: tool_result block}."""
    return {b.get("tool_use_id"): b for r in rows if r.get("type") == "user"
            for b in (r.get("message") or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_result"}


def isolated(rows):
    """Exactly one AAR SessionStart injection: the active 1.0.1 did not also run."""
    return sum(1 for r in rows if r.get("type") == "attachment" and (r.get("attachment") or {}).get("hookEvent") == "SessionStart"
               and (r["attachment"].get("type") == "hook_success") and "# AAR agent runtime" in str(r["attachment"].get("stdout") or r["attachment"].get("content"))) == 1


def exercised(rows, cmds, descs_distinct=False, failing=False):
    """Reasons why the case was not exercised as designed (empty = exercised)."""
    why = [] if isolated(rows) else ["isolation: expected exactly one AAR SessionStart injection"]
    tu = tool_uses(rows)
    if len(tu) != len(cmds) or any(b.get("name") != "Bash" for _, b in tu):
        return why + [f"expected exactly {len(cmds)} tool calls, all Bash; got " + ", ".join(b.get("name", "?") for _, b in tu)]
    if [(b.get("input") or {}).get("command") for _, b in tu] != cmds:
        why.append("Bash commands differ from the prescribed ones (the model altered them)")
    if descs_distinct and len({(b.get("input") or {}).get("description") for _, b in tu}) != len(tu):
        why.append("descriptions are not pairwise distinct")
    if failing:
        res = tool_results(rows)
        for _, b in tu:
            r = res.get(b.get("id"))
            txt = json.dumps((r or {}).get("content"))
            if not r or not (r.get("is_error") is True or txt.lstrip('"[').startswith("Exit code 3")):
                why.append("a call has no failing result")
                break
    return why


def verdict(why_inconclusive, bad, pending=()):
    """INCONCLUSIVE when not exercised; FAIL when a decidable criterion is unmet; INCONCLUSIVE when evidence is pending; else PASS."""
    if why_inconclusive:
        return INCONCLUSIVE, why_inconclusive
    if bad:
        return FAIL, bad
    return (INCONCLUSIVE, list(pending)) if pending else (PASS, [])


def loop_sigs(aar_home, sid):
    """(sigs of agent 'main' | None, reason). None + reason = state evidence missing; sigs == {} = state dir exists but nothing recorded."""
    sd = os.path.join(aar_home or "", "state", sid or "-")
    if not aar_home or not os.path.isdir(sd):
        return None, "state evidence missing: pass --aar-home with the state of this session (criteria 1-2)"
    try:
        with open(os.path.join(sd, "loop.json"), encoding="utf-8") as f:
            return ((json.load(f).get("main") or {}).get("sigs") or {}), ""
    except FileNotFoundError:
        return {}, ""
    except ValueError:
        return None, "loop.json unreadable"


def s2(rows, aar_home=None, sid=None):
    """Frozen criteria of docs/smoke-s2-s3.md. Returns (PASS|FAIL|INCONCLUSIVE, reasons)."""
    why = exercised(rows, [S2_CMD] * 3, descs_distinct=True, failing=True)
    if why:
        return verdict(why, [])
    third = tool_uses(rows)[2][0]
    notes = [i for i, t in contexts(rows) if "AAR loop guard" in t]
    bad = []
    if any(i < third for i in notes):
        bad.append("loop guard notice before the 3rd call")
    if not notes:
        bad.append("no notice after the 3rd call")
    elif len(notes) > 1:
        bad.append(f"duplicate notices ({len(notes)})")
    sigs, pend = loop_sigs(aar_home, sid)
    if sigs is not None:
        if sum(e[2] for e in sigs.values() if isinstance(e, list) and len(e) == 4) != 3:
            bad.append("PostToolUseFailure did not record 3 calls in loop.json")
        if len(sigs) != 1 or next(iter(sigs.values()))[2] != 3:
            bad.append("expected one signature with count 3 (description must be ignored)")
    return verdict([], bad, [pend] if sigs is None else [])


def s3(rows, aar_home=None, sid=None):
    why = exercised(rows, S3_CMDS)
    if why:
        return verdict(why, [])
    first, second = (i for i, _ in tool_uses(rows))
    notes = [(i, t) for i, t in contexts(rows) if "AAR search coach" in t]
    bad = []
    if len(notes) != 1:
        bad.append("no notice for the first call" if not notes else f"expected exactly one coach advisory, got {len(notes)}")
    if notes and "recursive grep" not in notes[0][1]:
        bad.append("advisory is not the recursive-grep pattern")
    if notes and not first < notes[0][0] < second:
        bad.append("advisory is not attached to the first call")
    if any(i > second for i, _ in notes):
        bad.append("a notice for the second call (repetition)")
    for r in rows:  # a block would show as a denied tool result
        if r.get("type") == "user" and "denied" in json.dumps(r.get("message")).lower():
            bad.append("tool call denied")
            break
    return verdict([], bad)


def s4(rows):
    hits = [i for i, t in contexts(rows) if "CACHE cold" in t]
    if len(hits) != 1:
        return [f"expected one CACHE cold notice, got {len(hits)}"]
    use = lambda r: (r.get("message") or {}).get("usage") if r.get("type") == "assistant" else None
    prev = [u for r in rows[:hits[0]] if (u := use(r))]
    nxt = [u for r in rows[hits[0]:] if (u := use(r))]
    if not prev or not nxt:
        return ["usage missing before or after the notice"]
    p, n = prev[-1], nxt[0]
    pref = sum(p.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    w = n.get("cache_creation_input_tokens") or 0
    return [] if w >= pref else [f"cache write {w} < previous prefix {pref}"]


# ---- 1.2 smokes (criteria frozen in docs/smoke-1.2.md) ----
S5_CMDS = ["python3 gen.py ok", "aar run -- python3 gen.py fail", "aar q count SENTINEL-7"]
S5_OK_MIN = 38000  # gen.py ok prints ~39 KB; used when the local toolUseResult copy is absent


def _text(c):
    return "\n".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in c) if isinstance(c, list) else str(c or "")


def _s5b(b):
    bad = [w for w in ("ERROR-SENTINEL-7", "STDERR-SENTINEL-9", "exit=3") if w not in b]
    return [w + " missing" for w in bad] + ([f"result is {len(b)} chars (>= 30000)"] if len(b) >= 30000 else [])


S5P_CMDS = ["aar run -- python3 gen.py fail", "aar run -- python3 gen.py ok"]


def s5p_cases(rows, aar_home=None):
    """S5'b (= S5b on the first command) and S5'd (docs/smoke-1.2.md amendment): the second tool_result is a TOON body with the aar run footer."""
    why = exercised(rows, S5P_CMDS)
    if why:
        return {k: verdict(why, []) for k in ("S5pb", "S5pd")}
    res = tool_results(rows)
    t = [_text((res.get(b.get("id")) or {}).get("content")) for _, b in tool_uses(rows)]
    d, bad = t[1], []
    if "[240]{" not in d:
        bad.append("no TOON tabular header `[240]{`" + (" (persisted-output preview)" if "persisted-output" in d else ""))
    if "[aar run:" not in d:
        bad.append("no `[aar run:` footer")
    if len(d) >= 30000:
        bad.append(f"result is {len(d)} chars (>= 30000)")
    return {"S5pb": verdict([], _s5b(t[0])), "S5pd": verdict([], bad)}


def s5_cases(rows, aar_home=None):
    """{S5a|S5b|S5c: (verdict, reasons)}: evidence = the type:user tool_result content (docs/output-filter.md section 5), plus eff.json counters."""
    why = exercised(rows, S5_CMDS)
    if why:
        return {k: verdict(why, []) for k in ("S5a", "S5b", "S5c")}
    tu, res = tool_uses(rows), tool_results(rows)
    ids = [b.get("id") for _, b in tu]
    txt = [_text((res.get(i) or {}).get("content")) for i in ids]
    eff = {}
    if aar_home:
        try:
            with open(os.path.join(aar_home, "eff.json"), encoding="utf-8") as f:
                eff = json.load(f)
        except (OSError, ValueError):
            eff = None
    a, bad, pend = txt[0], [], []
    orig = next((len(_text(((r.get("toolUseResult") or {}) if isinstance(r.get("toolUseResult"), dict) else {}).get("stdout")))
                 for r in rows if r.get("type") == "user" and result_blocks(r.get("message"), ids[0])), 0) or S5_OK_MIN
    filtered = (re.search(r"\[\d+\]\{", a) is not None or (a.lstrip().startswith("[{") and "\n  " not in a)) and len(a) < 0.8 * orig
    if not a:
        pend.append("no tool_result for gen.py ok")
    elif not filtered:
        (bad if len(a) >= 0.8 * orig else pend).append(f"tool_result is not the filtered form ({len(a)} chars vs original ~{orig})")
    if eff is None:
        pend.append("eff.json unreadable")
    elif eff and not (eff.get("output_filter") or {}).get("applied"):
        bad.append("eff.json: output_filter.applied is 0")
    out = {"S5a": verdict([], bad, pend)}
    out["S5b"] = verdict([], _s5b(txt[1]))
    c, bad = txt[2], []
    if "command not found" in c or "not found" in c.lower() and "aar" in c.lower():
        bad.append("aar not found on PATH")
    elif not c.strip():
        bad.append("empty result for aar q count")
    out["S5c"] = verdict([], bad)
    return out


def s5(rows, aar_home=None, sid=None):
    cases = s5_cases(rows, aar_home)
    for k, (v, w) in cases.items():
        print(f"  {k}: {v}" + (": " + "; ".join(w) if w else ""))
    vs = {v for v, _ in cases.values()}
    return (FAIL if FAIL in vs else INCONCLUSIVE if INCONCLUSIVE in vs else PASS), [k for k, (v, _) in cases.items() if v != PASS]


def s5p(rows, aar_home=None, sid=None):
    cases = s5p_cases(rows, aar_home)
    for k, (v, w) in cases.items():
        print(f"  {k}: {v}" + (": " + "; ".join(w) if w else ""))
    vs = {v for v, _ in cases.values()}
    return (FAIL if FAIL in vs else INCONCLUSIVE if INCONCLUSIVE in vs else PASS), [k for k, (v, _) in cases.items() if v != PASS]


def s7(rows, aar_home=None, sid=None):
    """Advisory fired (hook_additional_context 'AAR search coach') then a later Bash call using `aar q`."""
    why = [] if isolated(rows) else ["isolation: expected exactly one AAR SessionStart injection"]
    notes = [i for i, t in contexts(rows) if "AAR search coach" in t]
    if not notes and not why:
        why = ["no coach advisory fired"]
    if why:
        return verdict(why, [])
    later = [b for i, b in tool_uses(rows) if i > notes[0] and re.search(r"(^|[\s;&|(])aar q\b", str((b.get("input") or {}).get("command")))]
    return verdict([], [] if later else ["advisory fired and no later `aar q` call"])


def first_usage(rows):
    """input + cache creation + cache read tokens of the first assistant entry with usage, or None."""
    for r in rows:
        u = (r.get("message") or {}).get("usage") if r.get("type") == "assistant" else None
        if u:
            return sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return None


def startup_info(rows):
    """Derivable startup-prefix facts: {attachment type: chars} for skill / tool listings, plus tool_use count."""
    info = {}
    for r in rows:
        a = r.get("attachment") if r.get("type") == "attachment" else None
        if isinstance(a, dict) and re.search(r"skill|tool|mcp", str(a.get("type")), re.I):
            info[a["type"]] = info.get(a["type"], 0) + len(json.dumps(a.get("content") or a))
    return {"attachment_chars": info, "tool_uses": len(tool_uses(rows))}


def s6(applied, baseline):
    """Both transcripts: PASS iff applied first-request tokens < baseline. Returns (verdict, reasons)."""
    a, b = first_usage(applied), first_usage(baseline)
    if a is None or b is None:
        return INCONCLUSIVE, ["usage missing in " + ("applied" if a is None else "baseline") + " transcript"]
    print(f"  baseline={b} applied={a} diff={b - a}\n  baseline info: {startup_info(baseline)}\n  applied info:  {startup_info(applied)}")
    return (PASS, []) if a < b else (FAIL, [f"applied {a} >= baseline {b}"])


CASES = {"S1": s1, "S2": s2, "S3": s3, "S4": s4, "S5": s5, "S5P": s5p, "S7": s7}
EXIT = {PASS: 0, FAIL: 1, INCONCLUSIVE: 3}


def main(argv):
    aar_home = None
    if "--aar-home" in argv:
        i = argv.index("--aar-home")
        aar_home, argv = (argv[i + 1] if i + 1 < len(argv) else None), argv[:i] + argv[i + 2:]
    base = None
    if "--baseline" in argv:
        i = argv.index("--baseline")
        base, argv = (argv[i + 1] if i + 1 < len(argv) else None), argv[:i] + argv[i + 2:]
    if len(argv) != 3 or argv[2] not in CASES | {"S6": 0} or ("--aar-home" in sys.argv and not aar_home) or ("--baseline" in sys.argv) != (argv[2] == "S6") or ("--baseline" in sys.argv and not base):
        print("usage: check_transcript.py <transcript.jsonl> <S1|S2|S3|S4|S5|S5P|S7> [--aar-home DIR] | <applied.jsonl> S6 --baseline <baseline.jsonl>", file=sys.stderr)
        return 2
    rows = load(argv[1])
    if argv[2] == "S6":
        v, why = s6(rows, load(base))
    elif argv[2] in ("S2", "S3", "S5", "S5P", "S7"):
        sid = next((r.get("sessionId") for r in rows if r.get("sessionId")), None) or os.path.splitext(os.path.basename(argv[1]))[0]
        v, why = CASES[argv[2]](rows, aar_home, sid)
    else:
        why = CASES[argv[2]](rows)
        v = FAIL if why else PASS
    print(f"{argv[2]}: {v}" + (": " + "; ".join(why) if why else ""))
    return EXIT[v]


if __name__ == "__main__":
    sys.exit(main(sys.argv))
