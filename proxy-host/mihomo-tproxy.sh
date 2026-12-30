#!/bin/sh
# mihomo-tproxy.sh - transparent proxy rules on the proxy host for traffic forwarded by the router.
#
#   TCP: nat PREROUTING REDIRECT -> mihomo redir-port 7893 (mihomo reads SO_ORIGINAL_DST)
#   UDP: mangle PREROUTING TPROXY  -> mihomo tproxy-port 7895 (+ fwmark policy route table 173)
#
# Scope: only packets arriving on the LAN interface (e.g. router-forwarded), never the host's own
# OUTPUT traffic, Docker bridge traffic, or packets whose destination is a private/loopback net.
# Usage: mihomo-tproxy.sh apply | clear | status
set -u

REDIR_PORT="${RPP_REDIR_PORT:-7893}"
TPROXY_PORT="${RPP_TPROXY_PORT:-7895}"
MARK="0x1fc"
TABLE="173"
IN_IF="${RPP_IN_IF:-eth0}"
# LAN subnet of IN_IF. Default: derive from the interface address; override with RPP_LAN_NET.
SRC_NET="${RPP_LAN_NET:-}"
if [ -z "$SRC_NET" ]; then
    _cidr=$(ip -4 -o addr show dev "$IN_IF" scope global 2>/dev/null | awk '{print $4; exit}')
    if [ -n "$_cidr" ] && command -v python3 >/dev/null 2>&1; then
        SRC_NET=$(python3 -c 'import ipaddress,sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "$_cidr" 2>/dev/null || true)
    fi
    [ -n "$SRC_NET" ] || SRC_NET="192.168.1.0/24"
fi

# private / special-purpose destinations must never be captured
EXCLUDE="0.0.0.0/8 10.0.0.0/8 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 224.0.0.0/4 240.0.0.0/4"

# Per-device virtual source addresses allocated by the router for per-IP node selection
# (router SNATs each listed device to 10.66.<o3>.<o4>; mihomo then matches SRC-IP-CIDR rules).
ALIAS_NET="${RPP_ALIAS_NET:-10.66.0.0/16}"

apply() {
    # --- UDP: TPROXY ---
    ip rule show | grep -q "fwmark $MARK lookup $TABLE" || ip rule add fwmark $MARK lookup $TABLE
    ip route replace local default dev lo table "$TABLE"

    iptables -t mangle -N RPP_TPROXY 2>/dev/null || true
    iptables -t mangle -F RPP_TPROXY
    for net in $EXCLUDE; do
        iptables -t mangle -A RPP_TPROXY -d "$net" -j RETURN
    done
    iptables -t mangle -A RPP_TPROXY -p udp -j TPROXY --on-port "$TPROXY_PORT" --tproxy-mark "$MARK"
    iptables -t mangle -C PREROUTING -i "$IN_IF" -s "$SRC_NET" -p udp -j RPP_TPROXY 2>/dev/null || \
        iptables -t mangle -I PREROUTING 1 -i "$IN_IF" -s "$SRC_NET" -p udp -j RPP_TPROXY
    iptables -t mangle -C PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p udp -j RPP_TPROXY 2>/dev/null || \
        iptables -t mangle -I PREROUTING 1 -i "$IN_IF" -s "$ALIAS_NET" -p udp -j RPP_TPROXY

    # --- TCP: REDIRECT to redir-port ---
    iptables -t nat -N RPP_REDIR 2>/dev/null || true
    iptables -t nat -F RPP_REDIR
    for net in $EXCLUDE; do
        iptables -t nat -A RPP_REDIR -d "$net" -j RETURN
    done
    iptables -t nat -A RPP_REDIR -p tcp -j REDIRECT --to-ports "$REDIR_PORT"
    iptables -t nat -C PREROUTING -i "$IN_IF" -s "$SRC_NET" -p tcp -j RPP_REDIR 2>/dev/null || \
        iptables -t nat -I PREROUTING 1 -i "$IN_IF" -s "$SRC_NET" -p tcp -j RPP_REDIR
    iptables -t nat -C PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p tcp -j RPP_REDIR 2>/dev/null || \
        iptables -t nat -I PREROUTING 1 -i "$IN_IF" -s "$ALIAS_NET" -p tcp -j RPP_REDIR

    echo "mihomo-tproxy: applied (tcp redir :$REDIR_PORT, udp tproxy :$TPROXY_PORT, mark $MARK table $TABLE)"
}

clear() {
    while iptables -t mangle -D PREROUTING -i "$IN_IF" -s "$SRC_NET" -p udp -j RPP_TPROXY 2>/dev/null; do :; done
    while iptables -t mangle -D PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p udp -j RPP_TPROXY 2>/dev/null; do :; done
    iptables -t mangle -F RPP_TPROXY 2>/dev/null
    iptables -t mangle -X RPP_TPROXY 2>/dev/null
    while iptables -t nat -D PREROUTING -i "$IN_IF" -s "$SRC_NET" -p tcp -j RPP_REDIR 2>/dev/null; do :; done
    while iptables -t nat -D PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p tcp -j RPP_REDIR 2>/dev/null; do :; done
    iptables -t nat -F RPP_REDIR 2>/dev/null
    iptables -t nat -X RPP_REDIR 2>/dev/null
    ip rule del fwmark "$MARK" lookup "$TABLE" 2>/dev/null
    ip route flush table "$TABLE" 2>/dev/null
    echo "mihomo-tproxy: cleared"
}

status() {
    echo "nat_jump=$(iptables -t nat -C PREROUTING -i "$IN_IF" -s "$SRC_NET" -p tcp -j RPP_REDIR 2>/dev/null && echo 1 || echo 0)"
    echo "mangle_jump=$(iptables -t mangle -C PREROUTING -i "$IN_IF" -s "$SRC_NET" -p udp -j RPP_TPROXY 2>/dev/null && echo 1 || echo 0)"
    echo "nat_jump_alias=$(iptables -t nat -C PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p tcp -j RPP_REDIR 2>/dev/null && echo 1 || echo 0)"
    echo "mangle_jump_alias=$(iptables -t mangle -C PREROUTING -i "$IN_IF" -s "$ALIAS_NET" -p udp -j RPP_TPROXY 2>/dev/null && echo 1 || echo 0)"
    echo "iprule=$(ip rule show | grep -c "fwmark $MARK lookup $TABLE")"
    echo "local_route=$(ip route show table "$TABLE" 2>/dev/null | grep -c '^local default dev lo')"
    echo "redir_rule=$(iptables -t nat -S RPP_REDIR 2>/dev/null | grep -c REDIRECT)"
    echo "tproxy_rule=$(iptables -t mangle -S RPP_TPROXY 2>/dev/null | grep -c 'TPROXY')"
}

case "${1:-}" in
    apply|clear|status) "$1" ;;
    *) echo "usage: $0 apply|clear|status"; exit 1 ;;
esac
