#!/usr/bin/env python3
"""Turn a Clash subscription YAML into the mihomo config used on the proxy host.

Usage: mihomo-build-config.py <subscription.yaml> <out-config.yaml>
Adds redir-port/tproxy-port, sniffer, loopback DNS listen (in case another DNS service owns :53).
"""
import json
import os
import sys

import yaml

src, dst = sys.argv[1], sys.argv[2]
with open(src, encoding="utf-8") as f:
    c = yaml.safe_load(f)
if not isinstance(c, dict) or "proxies" not in c or "rules" not in c:
    sys.exit("not a clash subscription yaml")

c.pop("global-client-fingerprint", None)   # removed in mihomo 1.19
c["mixed-port"] = 7890
c["redir-port"] = 7893
c["tproxy-port"] = 7895
c["allow-lan"] = True
c["bind-address"] = "*"
c["mode"] = "rule"
c["log-level"] = "info"
c["external-controller"] = os.environ.get("RPP_EXT_CONTROLLER", "0.0.0.0:9090")
_secret_file = "/etc/mihomo/api_secret"
if os.path.exists(_secret_file):
    with open(_secret_file, encoding="utf-8") as _sf:
        c["secret"] = _sf.read().strip()
c["tun"] = {"enable": False}
c["ipv6"] = False

dns = c.setdefault("dns", {})
dns["listen"] = "127.0.0.1:1053"

c["sniffer"] = {
    "enable": True,
    "force-dns-mapping": True,
    "parse-pure-ip": True,
    "override-destination": True,
    "sniff": {
        "HTTP": {"ports": [80, "8080-8880"], "override-destination": True},
        "TLS": {"ports": [443, 8443]},
        "QUIC": {"ports": [443, 8443]},
    },
}

prof = c.setdefault("profile", {})
prof["store-selected"] = True
prof["store-fake-ip"] = True

# --- per-IP node selection rules (managed by the panel; see README) ---
# /etc/mihomo/rpp_perip.json: {"rules": ["SRC-IP-CIDR,10.66.31.193/32,<node>", ...]}
# The previous list is tracked in /etc/mihomo/rpp_perip.applied so rpp-perip-apply.py can replace it cleanly.
_perip_file = "/etc/mihomo/rpp_perip.json"
_applied_file = "/etc/mihomo/rpp_perip.applied"
if os.path.exists(_perip_file):
    try:
        with open(_perip_file, encoding="utf-8") as _pf:
            _want = [str(r) for r in (json.load(_pf).get("rules") or [])]
    except Exception as _e:  # noqa: BLE001
        print("ignore bad perip file:", _e)
        _want = []
    _names = {str(p.get("name")) for p in (c.get("proxies") or [])}
    _names |= {str(g.get("name")) for g in (c.get("proxy-groups") or [])}
    _keep = [r for r in _want if r.split(",")[-1] in _names]
    if _keep:
        c["rules"] = _keep + list(c.get("rules") or [])
    with open(_applied_file, "w", encoding="utf-8") as _af:
        json.dump({"rules": _keep}, _af, ensure_ascii=False)
    if _keep:
        print("per-ip rules prepended:", len(_keep))

with open(dst, "w", encoding="utf-8", newline="\n") as f:
    yaml.safe_dump(c, f, allow_unicode=True, sort_keys=False, width=100000)
print("config written:", dst, len(c.get("proxies") or []), "proxies", len(c.get("rules") or []), "rules")
