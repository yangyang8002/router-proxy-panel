"""Fetch the subscription currently used by FlClash on this Windows PC into
proxy-host/subscription.yaml.

The URL is read from FlClash's local SQLite DB and downloaded through FlClash's
local mixed port (fallback: direct).

Usage:
  python tools/fetch_subscription.py <profile-id-or-label>
  set RPP_PROFILE_ID=<profile-id-or-label>
With no argument all local profiles are printed so you can pick one.

Environment overrides:
  RPP_FLCLASH_DB    default %APPDATA%/com.follow/clash/database.sqlite
  RPP_MIXED_PROXY   default http://127.0.0.1:10145
"""
import os
import sqlite3
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "proxy-host")

db = os.environ.get("RPP_FLCLASH_DB") or os.path.join(
    os.environ.get("APPDATA", ""), "com.follow", "clash", "database.sqlite")
mixed = os.environ.get("RPP_MIXED_PROXY", "http://127.0.0.1:10145")

want = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RPP_PROFILE_ID", "")).strip()
con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True)
if want:
    row = con.execute("select id, url, label from profiles where id=? or label=?",
                      (want, want)).fetchone()
else:
    rows = con.execute("select id, url, label from profiles").fetchall()
    if len(rows) == 1:
        row = rows[0]
    else:
        for r in rows:
            print("profile:", r[0], "|", r[2])
        con.close()
        sys.exit("pass a profile id/label as argv[1] or env RPP_PROFILE_ID")
con.close()
if not row:
    sys.exit("profile not found: " + want)

url, label = row[1], row[2]
print("profile:", label, "| url host:", url.split("/link")[0])

os.makedirs(OUT_DIR, exist_ok=True)
opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({"http": mixed, "https": mixed}))
req = urllib.request.Request(url, headers={"User-Agent": "clash.meta/1.19.36"})
try:
    with opener.open(req, timeout=30) as r:
        data = r.read()
        print("HTTP", r.status, "bytes", len(data))
except Exception as e:  # noqa: BLE001
    print("proxy fetch failed:", e, "- trying direct")
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
        print("direct HTTP", r.status, "bytes", len(data))

out = os.path.join(OUT_DIR, "subscription.yaml")
with open(out, "wb") as f:
    f.write(data)
print("saved", out)
