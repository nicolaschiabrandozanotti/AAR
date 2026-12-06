"""Startup wiring: import entry modules (decorator registration) and register jobs (string registration)."""
import importlib

from . import registry

ENTRY_MODULES = [
    "billing.api.api",
    "billing.api.b2b",
    "billing.api.campaign",
    "billing.api.kiosk",
    "billing.api.marketplace",
    "billing.api.mobile",
    "billing.api.partner",
    "billing.api.pos",
    "billing.api.reseller",
    "billing.api.support",
    "billing.api.telesales",
    "billing.api.web",
    "billing.events.b2b",
    "billing.events.campaign",
    "billing.events.kiosk",
    "billing.events.marketplace",
    "billing.events.partner",
    "billing.events.pos",
    "billing.events.support",
]

JOB_TABLE = {
    "job.checkout.web": "billing.jobs.checkout_web:run",
    "job.renewal.reseller": "billing.jobs.renewal_reseller:run",
    "job.addon.mobile": "billing.jobs.addon_mobile:run",
    "job.checkout.pos": "billing.jobs.checkout_pos:run",
    "job.upgrade.marketplace": "billing.jobs.upgrade_marketplace:run",
    "job.reissue.support": "billing.jobs.reissue_support:run",
    "job.trial.web": "billing.jobs.trial_web:run",
    "job.checkout.campaign": "billing.jobs.checkout_campaign:run",
    "job.trial.marketplace": "billing.jobs.trial_marketplace:run",
    "job.addon.web": "billing.jobs.addon_web:run",
}


def boot():
    for m in ENTRY_MODULES:
        importlib.import_module(m)
    for name, ref in JOB_TABLE.items():
        registry.register_job(name, ref)
