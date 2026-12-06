import argparse, sys
sys.path.insert(0, ".")
from app.ingest.parser import verify_batch

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--verify", action="store_true")
a = ap.parse_args()
if a.verify:
    verify_batch(a.path)
