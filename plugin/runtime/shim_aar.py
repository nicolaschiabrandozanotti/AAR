#!/usr/bin/env python3
"""Stable AAR CLI (installed by AAR into AAR_HOME/bin/aar). Runs the aar.py of the currently installed plugin
version, found through ../plugin_root, so the invocation path never changes when the plugin updates."""
import os
import runpy
import sys

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    with open(os.path.join(HOME, "plugin_root"), encoding="utf-8") as f:
        script = os.path.join(f.read().strip(), "runtime", "aar.py")
    os.environ["AAR_HOME"] = HOME
    sys.dont_write_bytecode = True
    if not os.path.isfile(script):
        raise OSError(script)
except OSError:
    sys.exit("aar: plugin runtime not found (plugin uninstalled? reinstall it and start a Claude Code session)")
sys.argv[0] = script
runpy.run_path(script, run_name="__main__")
