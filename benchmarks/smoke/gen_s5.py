#!/usr/bin/env python3
"""S5 workload (copied to the smoke WORK dir as gen.py). `gen.py ok`: ~40 KB pretty JSON array of 240 uniform flat records, exit 0.
`gen.py fail`: 3000 noise lines on stdout with ERROR-SENTINEL-7 in the middle, STDERR-SENTINEL-9 on stderr, exit 3."""
import json, sys

if sys.argv[1:] == ["ok"]:
    print(json.dumps([{"id": i, "name": f"record-{i:04d}", "status": ("active", "idle", "done")[i % 3], "region": ("eu-west", "us-east", "ap-south")[i % 3],
                       "score": round(i * 1.37 % 100, 2), "enabled": i % 2 == 0, "owner": f"team-{i % 17}"} for i in range(240)], indent=2))
elif sys.argv[1:] == ["fail"]:
    for i in range(3000):
        print("ERROR-SENTINEL-7" if i == 1500 else f"noise line {i}: the quick brown fox jumps over the lazy dog {i * 7919 % 10007}")
    print("STDERR-SENTINEL-9", file=sys.stderr)
    sys.exit(3)
else:
    sys.exit("usage: gen.py ok|fail")
