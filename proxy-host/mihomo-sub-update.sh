#!/bin/sh
# Update the mihomo config from the subscription URL saved in /etc/mihomo/subscription.url.
# Validate first; keep the old config on any failure. Triggered by mihomo-sub-update.timer.
set -eu

URLFILE=/etc/mihomo/subscription.url
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

[ -s "$URLFILE" ] || { echo "missing $URLFILE"; exit 1; }
URL=$(cat "$URLFILE")

curl -fsSL --max-time 60 -A 'clash.meta/1.19.36' -o "$TMP/sub.yaml" "$URL"
[ -s "$TMP/sub.yaml" ] || { echo "empty subscription"; exit 1; }

/usr/bin/python3 /usr/local/sbin/mihomo-build-config.py "$TMP/sub.yaml" "$TMP/config.yaml"
/usr/local/bin/mihomo -t -d /etc/mihomo -f "$TMP/config.yaml" >/dev/null 2>&1 || {
    echo "new config failed mihomo -t, keeping old config"; exit 1;
}

cp -a /etc/mihomo/config.yaml /etc/mihomo/config.yaml.bak
install -m 600 "$TMP/config.yaml" /etc/mihomo/config.yaml
systemctl restart mihomo.service
sleep 2
systemctl is-active --quiet mihomo.service && echo "subscription updated, mihomo restarted"
