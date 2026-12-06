"""Entrypoint registry. Handlers register under a string key: HTTP routes with @route, domain events with
@on_event, batch jobs through JOB_TABLE in billing/boot.py (resolved lazily from "module:attr" strings).
Only modules listed in boot.ENTRY_MODULES are imported at startup, so an unlisted module registers nothing."""
import importlib

ROUTES, EVENT_HANDLERS, JOBS = {}, {}, {}


def route(name, method, path):
    def deco(fn):
        ROUTES[name] = (method, path, fn)
        return fn
    return deco


def on_event(name):
    def deco(fn):
        EVENT_HANDLERS[name] = fn
        return fn
    return deco


def register_job(name, ref):
    mod, _, attr = ref.partition(":")
    JOBS[name] = (mod, attr)


def resolve_job(name):
    mod, attr = JOBS[name]
    return getattr(importlib.import_module(mod), attr)
