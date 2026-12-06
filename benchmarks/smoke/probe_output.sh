#!/usr/bin/env bash
# Smoke probe S1: 3,000 lines, a unique non-error sentinel in the middle, one error line, one stderr line, exit 3.
S="SENTINEL_MID_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"
for i in $(seq 1 3000); do
  if [ "$i" = 1500 ]; then echo "$S"
  elif [ "$i" = 2000 ]; then echo "error: probe failure at x.py:12"
  else echo "probe line $i ok"; fi
done
echo "probe stderr line" >&2
exit 3
