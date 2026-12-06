"""Batch CSV ingestion with manifest checksum verification.

repro: python3 scripts/ingest_file.py data/batch-0412.csv --verify
"""
import hashlib, json, logging

log = logging.getLogger("ingest.parser")


class ChecksumMismatch(ValueError):
    pass


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def verify_batch(path, manifest_path="data/manifest.json"):
    name = path.rsplit("/", 1)[-1]
    expected = json.load(open(manifest_path))[name]
    got = sha256_file(path)
    if got != expected:
        raise ChecksumMismatch(f"{name} checksum does not match manifest (expected sha256={expected} got sha256={got})")
    return got
