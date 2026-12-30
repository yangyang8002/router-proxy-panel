#!/usr/bin/env python3
"""Apply per-IP node rules on the proxy host and hot-reload mihomo.

Reads /etc/mihomo/rpp_perip.json  {"rules": ["SRC-IP-CIDR,10.66.31.193/32,<node>", ...]}
Removes the previously applied managed rules (tracked in /etc/mihomo/rpp_perip.applied),
prepends the new ones to /etc/mihomo/config.yaml, validates with `mihomo -t` and reloads
via the external-controller API. On validation failure the old config is kept.

Exit code 0 = applied; non-zero = not applied (old config still active).
"""
import json
import os
import shutil
import subprocess
import sys
import urllib.request

import yaml

CFG = "/etc/mihomo/config.yaml"
PERIP = "/etc/mihomo/rpp_perip.json"
APPLIED = "/etc/mihomo/rpp_perip.applied"
TMP = "/etc/mihomo/config.yaml.rpp-new"
BAK = "/etc/mihomo/config.yaml.rpp-bak"
MIHOMO = "/usr/local/bin/mihomo"
SECRET_FILE = "/etc/mihomo/api_secret"


def api_base(c):
    """Build the controller URL from external-controller (0.0.0.0 -> 127.0.0.1)."""
    env = os.environ.get("RPP_MIHOMO_API")
    if env:
        return env.rstrip("/")
    ec = str(c.get("external-controller") or "").strip()
    if ec:
        host, _, port = ec.rpartition(":")
        host = host.strip("[]")
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        if port:
            return "http://%s:%s" % (host, port)
    return "http://127.0.0.1:9090"


def load_rules(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return [str(x) for x in (d.get("rules") or [])]
    except Exception:  # noqa: BLE001
        return []


def main():
    desired = load_rules(PERIP)
    prev = set(load_rules(APPLIED))
    with open(CFG, encoding="utf-8") as f:
        c = yaml.safe_load(f)
    rules = [str(r) for r in (c.get("rules") or [])]
    kept = [r for r in rules if r not in prev]
    c["rules"] = desired + kept

    shutil.copyfile(CFG, BAK)
    with open(TMP, "w", encoding="utf-8", newline="\n") as f:
        yaml.safe_dump(c, f, allow_unicode=True, sort_keys=False, width=100000)

    p = subprocess.run([MIHOMO, "-t", "-d", "/etc/mihomo", "-f", TMP],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print("mihomo -t failed, keeping old config:", (p.stdout + p.stderr).strip()[-500:])
        try:
            os.remove(TMP)
        except OSError:
            pass
        return 1

    os.replace(TMP, CFG)
    with open(APPLIED, "w", encoding="utf-8") as f:
        json.dump({"rules": desired}, f, ensure_ascii=False)

    ok = False
    try:
        secret = open(SECRET_FILE, encoding="utf-8").read().strip()
        req = urllib.request.Request(api_base(c) + "/configs?force=true", method="PUT",
                                     data=json.dumps({"path": CFG}).encode(),
                                     headers={"Authorization": "Bearer " + secret,
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            ok = 200 <= r.status < 300
            print("mihomo reload ->", r.status)
    except Exception as e:  # noqa: BLE001
        print("reload API failed:", e, "- trying systemctl restart mihomo")
        r = subprocess.run(["systemctl", "restart", "mihomo"])
        ok = r.returncode == 0

    print("per-ip rules applied:", len(desired))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
