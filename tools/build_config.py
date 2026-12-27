"""Build the mihomo config for the proxy host from a subscription YAML (see fetch_subscription.py).

Adds the transparent-proxy bits that a normal subscription does not have:
  redir-port (TCP REDIRECT), tproxy-port (UDP TPROXY), sniffer (recover domain from SNI/HTTP),
  dns.listen on loopback only (in case another DNS service owns 0.0.0.0:53 on the proxy host).

Usage: python build_config.py
Input:  proxy-host/subscription.yaml
Output: proxy-host/config.yaml
"""
import os
import sys

import yaml

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
PROXY_HOST = os.path.join(os.path.dirname(HERE), "proxy-host")
SRC = os.path.join(PROXY_HOST, "subscription.yaml")
OUT = os.path.join(PROXY_HOST, "config.yaml")

with open(SRC, encoding="utf-8") as f:
    c = yaml.safe_load(f)

assert isinstance(c, dict) and "proxies" in c and "rules" in c

# removed in mihomo 1.19 (it logs an error-level warning at startup)
c.pop("global-client-fingerprint", None)

c["mixed-port"] = 7890          # for local tests / panel liveness probe
c["redir-port"] = 7893          # TCP -> REDIRECT
c["tproxy-port"] = 7895         # UDP -> TPROXY
c["allow-lan"] = True
c["bind-address"] = "*"
c["mode"] = "rule"
c["log-level"] = "info"
c["external-controller"] = os.environ.get("RPP_EXT_CONTROLLER", "0.0.0.0:9090")
c["tun"] = {"enable": False}
c["ipv6"] = False

dns = c.setdefault("dns", {})
dns["listen"] = "127.0.0.1:1053"   # avoid :53 which may be owned by another DNS service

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

with open(OUT, "w", encoding="utf-8", newline="\n") as f:
    yaml.safe_dump(c, f, allow_unicode=True, sort_keys=False, width=100000)

print("written", OUT, os.path.getsize(OUT), "bytes")
print("keys:", [k for k in ("mixed-port", "redir-port", "tproxy-port", "allow-lan", "mode",
                            "external-controller", "tun", "sniffer", "dns.listen")])
print("proxies:", len(c["proxies"]), "groups:", len(c["proxy-groups"]), "rules:", len(c["rules"]))
print("dns.listen:", c["dns"]["listen"], "| log-level:", c["log-level"])
