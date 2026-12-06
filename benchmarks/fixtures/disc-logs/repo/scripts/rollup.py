import argparse, sys
sys.path.insert(0, ".")
from app.jobs.scheduler import acquire_lock

ap = argparse.ArgumentParser()
ap.add_argument("--dry-run", action="store_true")
ap.parse_args()
acquire_lock("nightly-rollup")
