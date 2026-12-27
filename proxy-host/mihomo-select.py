#!/usr/bin/env python3
"""List or select the node of the main mihomo proxy group on the proxy host.

  mihomo-select --list            show node names and current selection
  mihomo-select '<node name>'     switch to that node (persisted by store-selected)

Environment:
  MIHOMO_API            default http://127.0.0.1:9090
  RPP_PROXY_GROUP       proxy group name; auto-detected (first non-GLOBAL Selector) when empty
  RPP_API_SECRET_FILE   default /etc/mihomo/api_secret
"""
import json
import os
import sys
import urllib.parse
import urllib.request

API = os.environ.get("MIHOMO_API", "http://127.0.0.1:9090").rstrip("/")
SECRET_FILE = os.environ.get("RPP_API_SECRET_FILE", "/etc/mihomo/api_secret")
try:
    _secret = open(SECRET_FILE, encoding="utf-8").read().strip()
except OSError:
    _secret = ""


def _auth(req):
    if _secret:
        req.add_header("Authorization", "Bearer " + _secret)
    return req


def get(path):
    with urllib.request.urlopen(_auth(urllib.request.Request(API + path)), timeout=15) as r:
        return json.loads(r.read().decode())


def group_name():
    name = os.environ.get("RPP_PROXY_GROUP", "").strip()
    if name:
        return name
    pals = get("/proxies").get("proxies", {})
    for pname, p in pals.items():
        if p.get("type") == "Selector" and pname != "GLOBAL":
            return pname
    raise SystemExit("no Selector proxy group found; set RPP_PROXY_GROUP")


def main():
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    group = group_name()
    q = urllib.parse.quote(group, safe="")
    if sys.argv[1] == "--list":
        g = get("/proxies/" + q)
        print("group:", group)
        print("current:", g.get("now"))
        for n in g.get("all", []):
            print(" ", n)
        return 0
    node = sys.argv[1]
    g = get("/proxies/" + q)
    if node not in (g.get("all") or []):
        print("unknown node (use --list):", node)
        return 1
    req = urllib.request.Request(API + "/proxies/" + q,
                                 data=json.dumps({"name": node}).encode(), method="PUT",
                                 headers={"Content-Type": "application/json"})
    _auth(req)
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()
    g = get("/proxies/" + q)
    print("selected:", g.get("now"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
