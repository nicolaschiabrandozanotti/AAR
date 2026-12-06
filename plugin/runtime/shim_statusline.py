#!/usr/bin/env python3
"""AAR statusline shim (installed by AAR into AAR_HOME/bin). Runs the statusline of the currently installed plugin
version, found through ../plugin_root, so settings.json never has to change when the plugin updates."""
import os
import sys

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    with open(os.path.join(HOME, "plugin_root"), encoding="utf-8") as f:
        runtime = os.path.join(f.read().strip(), "runtime")
    os.environ["AAR_HOME"] = HOME  # same state dir as the hooks, whatever the environment of this process
    sys.path.insert(0, runtime)
    sys.dont_write_bytecode = True
    import statusline
    sys.exit(statusline.main())
except SystemExit:
    raise
except Exception:
    print("AAR | statusline: runtime not found (plugin uninstalled? run `aar statusline uninstall`)")
