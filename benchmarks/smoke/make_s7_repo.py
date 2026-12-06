#!/usr/bin/env python3
"""S7 workload: make_s7_repo.py DIR -> ~60 small Python files in nested dirs, one `def compute_total(`, 40 call sites, plus noise."""
import os, sys

root = sys.argv[1]
pkgs = [f"pkg{a}/sub{b}" for a in range(4) for b in range(3)]  # 12 dirs
n = 0
for i in range(60):
    d = os.path.join(root, pkgs[i % len(pkgs)])
    os.makedirs(d, exist_ok=True)
    body = [f"# module m{i}", f"def helper_{i}(x):", "    return x + 1", ""]
    if i == 7:
        body += ["def compute_total(items):", "    return sum(items)", ""]
    elif i % 3 != 0 or i > 56:  # 40 call sites in total (verified below)
        body += [f"def use_{i}(items):", "    return compute_total(items)", ""]
        n += 1
    else:
        body += [f"def other_{i}(items):", "    subtotal = compute_subtotal(items)  # near-miss name", "    return subtotal", ""]
    open(os.path.join(d, f"m{i}.py"), "w").write("\n".join(body))
print(n, "call sites", file=sys.stderr)
