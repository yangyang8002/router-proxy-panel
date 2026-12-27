"""Ad-hoc read-only router command runner: python tools/rcli.py "cmd" ["cmd2"...]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

cfg = app.load_json(app.CONFIG_PATH, app.DEFAULT_CONFIG)
for cmd in sys.argv[1:]:
    rc, out = app.router_ssh(cfg, cmd + "\n")
    print("=====", cmd, "rc=", rc)
    print(out)
