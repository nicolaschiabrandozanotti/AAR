import argparse, sys
sys.path.insert(0, ".")
from app.payments.settle import settle_order

ap = argparse.ArgumentParser()
ap.add_argument("--order", type=int, required=True)
settle_order(ap.parse_args().order)
