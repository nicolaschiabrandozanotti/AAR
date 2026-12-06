"""Startup wiring: import entry modules (decorator registration) and register jobs (string registration)."""
import importlib

from . import registry

ENTRY_MODULES = [
    "billing.api.api",
    "billing.api.b2b",
    "billing.api.kiosk",
    "billing.api.pos",
    "billing.events.reseller",
]

JOB_TABLE = {
    "job.reprice.api": "billing.jobs.reprice_api:run",
}


def boot():
    for m in ENTRY_MODULES:
        importlib.import_module(m)
    for name, ref in JOB_TABLE.items():
        registry.register_job(name, ref)
