"""Startup wiring: import entry modules (decorator registration) and register jobs (string registration)."""
import importlib

from . import registry

ENTRY_MODULES = [
    "billing.api.b2b",
    "billing.api.campaign",
    "billing.api.kiosk",
    "billing.api.partner",
    "billing.api.reseller",
    "billing.api.support",
    "billing.api.telesales",
    "billing.api.web",
    "billing.events.api",
    "billing.events.b2b",
    "billing.events.campaign",
    "billing.events.support",
]

JOB_TABLE = {
    "job.checkout.api": "billing.jobs.checkout_api:run",
    "job.reorder.mobile": "billing.jobs.reorder_mobile:run",
    "job.reorder.support": "billing.jobs.reorder_support:run",
    "job.quote.marketplace": "billing.jobs.quote_marketplace:run",
}


def boot():
    for m in ENTRY_MODULES:
        importlib.import_module(m)
    for name, ref in JOB_TABLE.items():
        registry.register_job(name, ref)
