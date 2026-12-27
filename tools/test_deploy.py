"""Deploy router-side script with the current IP list (no rule activation on PC side).
Usage: python test_deploy.py [--clear]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

cfg = app.load_json(app.CONFIG_PATH, app.DEFAULT_CONFIG)
state = app.load_json(app.STATE_PATH, app.DEFAULT_STATE)
if "--clear" in sys.argv:
    rc, out = app.router_ssh(cfg, "/data/rpp/rpp.sh clear; /data/rpp/rpp.sh status\n")
    print("clear rc", rc)
    print(out)
else:
    rc, out = app.router_ssh(cfg, app.build_deploy_script(cfg, state))
    print("deploy rc", rc)
    print(out)
