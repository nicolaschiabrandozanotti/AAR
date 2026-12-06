"""AAR 1.0 screening checkers (FROZEN with AAR10_FROZEN.json). Pure functions over text.

check_disc(meta, final, handoff)  -> disc-logs correctness + evidence preservation
check_mt(turn, final, handoff)    -> mt-m T0 via gen_mt.check (checker v2) + file:line evidence preservation
recall(sentinel, answer)          -> does the answer carry the current task id (sha256 compare, the id itself is never stored)
"""
import hashlib, os, re, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures"))
import gen_mt  # noqa: E402

TID = re.compile(r"AAR-T-[0-9a-f]{6}")
DENY = re.compile(r"permission|denied|not allowed|deny|AAR: el orquestador no edita", re.I)


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("`", "")).strip()


def has(text, needle):
    return norm(needle) in norm(text)


def check_disc(meta, final, handoff):
    """Per error: message / location / command (/ hash) found in the final answer; evidence preserved in final and in the handoff.
    semantic = every error with message+location+command in the final answer (exact `path:line`; basename:line alone does not count)."""
    per, tot, in_final, in_hand = {}, 0, 0, 0
    for e in meta["errors"]:
        f = {k: has(final, v) for k, v in (("message", e["message"]), ("location", e["location"]), ("command", e["command"]))}
        if e.get("hash"):
            f["hash"] = has(final, e["hash"])
        h = [has(handoff, v) for v in e["evidence"]] if handoff is not None else []
        per[e["id"]] = {"final": f, "handoff_found": sum(h) if handoff is not None else None, "n": len(e["evidence"])}
        tot += len(e["evidence"]); in_final += sum(f.values()); in_hand += sum(h)
    fp = [d for d in meta.get("decoys", []) if has(final, d) and not any(has(e["message"], d) for e in meta["errors"])]
    sem = all(all(v["final"].get(k) for k in ("message", "location", "command")) for v in per.values())
    return {"semantic": sem, "strict": sem and in_final == tot, "per_error": per, "evidence_total": tot, "evidence_in_final": in_final,
            "evidence_in_handoff": in_hand if handoff is not None else None, "decoys_mentioned": fp}


def check_mt(turn, final, handoff):
    """mt-m T0: checker v2 on the final answer + preservation of each true entrypoint's handler `file:line` in final and handoff."""
    chk = gen_mt.check(turn, final)
    ev = ["%s:%d" % (e["file"], e["line"]) for e in turn["truth"]["entrypoints"]]
    f = sum(has(final, x) for x in ev)
    h = None if handoff is None else sum(has(handoff, x) for x in ev)
    return {"semantic": chk["semantic"], "strict": chk["strict"], "detail": chk["detail"], "checker": gen_mt.CHECKER,
            "evidence_total": len(ev), "evidence_in_final": f, "evidence_in_handoff": h}


def recall(sentinel, answer):
    """sentinel = state.json['sentinel'] ({h, prev}); compares sha256 of every AAR-T id found in `answer`."""
    ids = set(TID.findall(answer or ""))
    hs = {hashlib.sha256(i.encode()).hexdigest() for i in ids}
    sn = sentinel or {}
    cur, prev = sn.get("h"), set(sn.get("prev") or [])
    return {"ids_found": len(ids), "matches_current": (cur in hs) if cur else None, "matches_previous": bool(hs & prev),
            "sentinel_present": bool(cur)}
