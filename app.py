#!/usr/bin/env python3
"""Router Proxy Panel (RPP) - 管理路由器上的"特定 IP/设备走代理主机"规则的面板。

仅依赖 Python 标准库。通过系统 OpenSSH(ssh.exe + SSH_ASKPASS) 下发命令到路由器。
路由器侧只做 ipset + MARK + 策略路由；实际代理由运行 mihomo 的代理主机用 REDIRECT/TPROXY 完成。

  python app.py                 启动面板 (默认 http://127.0.0.1:10146)
  python app.py --set-password  交互设置路由器 SSH 密码 (DPAPI 加密保存)
  echo 密码 | python app.py --password-stdin
  python app.py --status        打印路由器与代理状态
"""
import base64
import ctypes
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
STATE_PATH = os.path.join(BASE, "state.json")
LOG_PATH = os.path.join(BASE, "panel.log")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

DEFAULT_CONFIG = {
    "router_host": "192.168.1.1",
    "router_user": "root",
    "router_port": 22,
    "proxy_ip": "192.168.1.66",     # 代理主机（运行 mihomo）的局域网地址
    "proxy_port": 10145,            # mihomo mixed 端口，用于判断代理是否在线
    "lan_if": "br-lan",
    "set_name": "rpp",
    "mark": "0x1f4",
    "table": 172,
    "panel_port": 10146,
    "panel_host": "0.0.0.0",         # 面板监听地址；0.0.0.0 = 局域网可访问
    "proxy_mode": "tproxy",         # tproxy: 代理主机上 mihomo 用 REDIRECT/TPROXY；tun: 旧的本机 FlClash TUN 方案
    "mihomo_url": "",               # 留空则用 http://<proxy_ip>:9090
    "mihomo_secret": "",
    "proxy_ssh_port": 22,             # 每 IP 节点规则同步：SSH 到代理主机的端口（与路由器共用 SSH 密码）
    "proxy_ssh_user": "root",
    "proxy_group": "",              # 主代理组名；留空自动取第一个非 GLOBAL 的 Selector 组
    "webui_user": "",
    "webui_password_hash": "",
    "password_dpapi": "",
}
DEFAULT_STATE = {"enabled": False, "ips": [], "match": "dst"}   # match: dst=目标 IP；src=来源设备 IP

LOCK = threading.RLock()          # 串行化所有会修改状态的本地/SSH 操作
STATUS_LOCK = threading.Lock()    # 保护路由器状态缓存
EVENTS = deque(maxlen=200)        # 面板事件日志（内存）
_STATUS_CACHE = {"at": 0.0, "key": "", "text": ""}


# ------------------------------------------------------------------ util
def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    with LOCK:
        EVENTS.append(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    try:
        print(line, flush=True)
    except (UnicodeEncodeError, OSError):
        pass


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        out = dict(default)
        out.update(d)
        return out
    except (OSError, ValueError):
        return dict(default)


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# DPAPI (当前 Windows 用户作用域) 加密密码，避免明文落盘
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, encrypt):
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI 操作失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def get_password(cfg):
    blob = base64.b64decode(cfg.get("password_dpapi") or "")
    if not blob:
        raise ValueError("尚未设置路由器 SSH 密码")
    return _dpapi(blob, False).decode("utf-8")


def set_password(cfg, pw):
    cfg["password_dpapi"] = base64.b64encode(_dpapi(pw.encode("utf-8"), True)).decode()
    save_json(CONFIG_PATH, cfg)


def normalize_ip(text):
    """接受 IPv4 地址或 IPv4 CIDR，返回规范化后的字符串。"""
    s = str(text or "").strip()
    try:
        if "/" in s:
            net = ipaddress.IPv4Network(s, strict=False)
            if net.prefixlen == 0:
                raise ValueError("不允许 /0")
            return str(net.network_address) if net.prefixlen == 32 else str(net)
        return str(ipaddress.IPv4Address(s))
    except ValueError as e:
        raise ValueError(f"无效 IPv4/CIDR: {s}") from e


def clean_config(cfg):
    out = {k: v for k, v in cfg.items()
           if k not in ("password_dpapi", "mihomo_secret", "webui_password_hash")}
    out["mihomo_secret_set"] = bool(cfg.get("mihomo_secret"))
    out["webui_password_set"] = bool(cfg.get("webui_password_hash"))
    return out


def hash_webui_password(pw, salt=None, iterations=200000):
    """PBKDF2-HMAC-SHA256 存储 WebUI 密码（不落明文）。"""
    if salt is None:
        salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256$%d$%s$%s" % (iterations, base64.b64encode(salt).decode(),
                                       base64.b64encode(dk).decode())


def verify_webui_password(pw, stored):
    try:
        algo, iters, salt_b64, dk_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expect = base64.b64decode(dk_b64)
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(dk, expect)
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ ssh
def router_ssh(cfg, script, timeout=30):
    """在路由器上执行 shell 脚本，返回 (rc, stdout+stderr)。密码只经环境变量传给 ssh。"""
    tools = os.path.join(BASE, "tools")
    env = dict(os.environ)
    env.update({
        "RP_PASS": get_password(cfg),
        "SSH_ASKPASS": os.path.join(tools, "askpass.cmd"),
        "SSH_ASKPASS_REQUIRE": "force",
        "DISPLAY": "dummy",
    })
    cmd = [
        "ssh",
        "-o", "UserKnownHostsFile=" + os.path.join(tools, "known_hosts"),
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "HostKeyAlgorithms=+ssh-rsa",
        "-o", "PreferredAuthentications=password",
        "-o", "NumberOfPasswordPrompts=1",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
        "-p", str(cfg["router_port"]),
        f"{cfg['router_user']}@{cfg['router_host']}",
        "tr -d '\\r' | sh",
    ]
    try:
        p = subprocess.run(cmd, input=script.encode("utf-8"), capture_output=True, env=env,
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "ssh 超时"
    except OSError as e:
        return 127, f"无法执行 ssh: {e}"
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()


# ------------------------------------------------------------------ router side script
ROUTER_SH = r"""#!/bin/sh
# RPP router-side helper. Router only marks + policy-routes; proxying happens on the PC.
SET=@@SET@@; MARK=@@MARK@@; TABLE=@@TABLE@@; PROXY=@@PROXY@@; LAN=@@LAN@@; MATCH=@@MATCH@@; LANNET=@@LANNET@@
TAG="RPP:$SET"; TAG2="RPP-PERIP:$SET"; DIR=/data/rpp; IPS=$DIR/ips; ENABLED=$DIR/enabled
ALIASES="@@ALIASES@@"   # "ip=alias ip=alias ..." 每设备虚拟源地址（10.66.<o3>.<o4>）
SET6="${SET}6"

has_mark() { iptables -t mangle -S PREROUTING 2>/dev/null | grep -q "RPP:$SET"; }
has_nat() { iptables -t nat -S POSTROUTING 2>/dev/null | grep -q "RPP:$SET"; }
has_fwd() { iptables -S FORWARD 2>/dev/null | grep -q "RPP:$SET"; }

dedupe_jump() {
  # 并发 apply（cron ensure 与面板同时）时 xtables 锁竞争可能让 has_mark 读到空结果而重复插跳转；
  # 每次 apply 先清到只剩 1 条（grep -cF "$TAG" 只匹配 mangle PREROUTING 里的 RPP 跳转）。
  while [ "$(iptables -t mangle -S PREROUTING 2>/dev/null | grep -cF "$TAG")" -gt 1 ]; do
    line=$(iptables -t mangle -S PREROUTING 2>/dev/null | grep -F "$TAG" | head -n 1)
    [ -n "$line" ] || break
    spec=$(printf '%s\n' "$line" | sed 's/^-A /-D /')
    eval iptables -t mangle $spec 2>/dev/null || break
  done
}

perip_snat() {
  # 每设备虚拟源地址 + SNAT（mihomo 用 SRC-IP-CIDR,<虚拟源>/32,<节点> 按 IP 选节点）
  # 只增删差异：cron ensure 每分钟 apply 时不会重建已有规则
  iptables -t nat -S POSTROUTING 2>/dev/null | grep -F "$TAG2" | while IFS= read -r line; do
    ip=$(printf '%s\n' "$line" | sed -n 's/.*-s \([0-9.]*\)\/32 .*/\1/p')
    keep=0
    for kv in $ALIASES; do
      [ "${kv%%=*}" = "$ip" ] && keep=1 && break
    done
    if [ "$keep" = "0" ]; then
      spec=$(printf '%s\n' "$line" | sed 's/^-A /-D /')
      eval iptables -t nat $spec 2>/dev/null || true
    fi
  done
  for kv in $ALIASES; do
    ip=${kv%%=*}; al=${kv#*=}
    ip addr add $al/32 dev $LAN 2>/dev/null || true
    iptables -t nat -C POSTROUTING -o $LAN -m mark --mark $MARK -s "$ip" -m comment --comment "$TAG2" -j SNAT --to-source $al 2>/dev/null || \
      iptables -t nat -I POSTROUTING 1 -o $LAN -m mark --mark $MARK -s "$ip" -m comment --comment "$TAG2" -j SNAT --to-source $al
  done
}

apply() {
  ipset create $SET hash:net -exist || exit 1
  ipset flush $SET
  if [ -f $IPS ]; then
    while IFS= read -r ip; do
      case "$ip" in ''|'#'*) continue ;; esac
      ipset add $SET "$ip" -exist 2>/dev/null || echo "rpp: bad ip $ip"
    done < $IPS
  fi
  perip_snat
  dedupe_jump
  if [ "$MATCH" = "src" ]; then
    # 来源设备模式：src 命中列表设备 → 先排除局域网/保留/组播地址，再打标记
    # 每次都重建 RPP_PRE：WAN IP 变化后 cron ensure 也能刷新「目的=当前 WAN IP → RETURN」规则；
    # 只在跳转规则缺失时才插入 PREROUTING 跳转（避免重复）。
    iptables -t mangle -N RPP_PRE 2>/dev/null || true
    iptables -t mangle -F RPP_PRE
    for net in 0.0.0.0/8 10.0.0.0/8 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 224.0.0.0/4 240.0.0.0/4; do
      iptables -t mangle -A RPP_PRE -d "$net" -j RETURN
    done
    # 目的地是路由器自己的 WAN IP（DDNS/端口映射的回环访问，如 myddns.example:8080）时不能送代理：
    # 路由器已把这类包 DNAT 到内网主机，送到代理主机后它不接管并会因 FORWARD DROP 丢弃。
    # 放回正常反射路径；WAN IP 每次 apply 动态取自当前公网接口地址（cron ensure 每分钟刷新）。
    for wip in $(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | grep -vE '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)'); do
      iptables -t mangle -A RPP_PRE -d "$wip" -j RETURN
    done
    iptables -t mangle -A RPP_PRE -m comment --comment "$TAG" -j MARK --set-mark $MARK
    if ! has_mark; then
      iptables -t mangle -I PREROUTING 1 ! -s $PROXY -i $LAN -m set --match-set $SET src -m comment --comment "$TAG" -j RPP_PRE
    fi
  elif ! has_mark; then
    iptables -t mangle -I PREROUTING 1 ! -s $PROXY -i $LAN -m set --match-set $SET dst -m comment --comment "$TAG" -j MARK --set-mark $MARK
  fi
  # 回程：把源地址改成路由器，避免 PC 用"目标 IP"的源地址回包时被当成伪造包/非对称路由
  if ! has_nat; then
    iptables -t nat -A POSTROUTING -o $LAN -m mark --mark $MARK -m comment --comment "$TAG" -j MASQUERADE
  fi
  # OpenWrt fw3 默认 REJECT br-lan -> br-lan 的转发(zone_lan_forward 末尾 zone_lan_dest_REJECT)，
  # 策略路由把流量送回 LAN 到代理主机必须额外放行，否则 FORWARD 会把它拒掉。
  if ! has_fwd; then
    iptables -I FORWARD 1 -m mark --mark $MARK -m comment --comment "$TAG" -j ACCEPT
  fi
  ip rule show | grep -q "fwmark $MARK lookup $TABLE" || ip rule add fwmark $MARK lookup $TABLE
  ip route show table $TABLE 2>/dev/null | grep -q "default via $PROXY" || ip route replace default via $PROXY dev $LAN table $TABLE
  touch $ENABLED
}

del_chain_rules() {
  tbl=$1; chain=$2; i=0
  while [ $i -lt 20 ]; do
    line=$(iptables -t $tbl -S $chain 2>/dev/null | grep -F "$TAG" | head -n 1)
    [ -n "$line" ] || break
    spec=$(printf '%s\n' "$line" | sed 's/^-A /-D /')
    eval iptables -t $tbl $spec 2>/dev/null || break
    i=$((i + 1))
  done
}

clear() {
  del_chain_rules mangle PREROUTING
  del_chain_rules nat POSTROUTING
  i=0
  while [ $i -lt 20 ]; do
    iptables -D FORWARD -m mark --mark $MARK -m comment --comment "$TAG" -j ACCEPT 2>/dev/null || break
    i=$((i + 1))
  done
  iptables -t mangle -F RPP_PRE 2>/dev/null
  iptables -t mangle -X RPP_PRE 2>/dev/null
  i=0
  while [ $i -lt 40 ]; do
    line=$(iptables -t nat -S POSTROUTING 2>/dev/null | grep -F "$TAG2" | head -n 1)
    [ -n "$line" ] || break
    spec=$(printf '%s\n' "$line" | sed 's/^-A /-D /')
    eval iptables -t nat $spec 2>/dev/null || break
    i=$((i + 1))
  done
  for al in $(ip -o addr show dev $LAN 2>/dev/null | sed -n 's/.*inet \(10\.66\.[0-9.]*\)\/32.*/\1/p'); do
    ip addr del $al/32 dev $LAN 2>/dev/null
  done
  ip rule del fwmark $MARK lookup $TABLE 2>/dev/null
  ip route flush table $TABLE 2>/dev/null
  ipset destroy $SET 2>/dev/null
  rm -f $ENABLED
}

ensure() { [ -f $ENABLED ] && apply; }

status() {
  en=0; [ -f $ENABLED ] && en=1
  rl=0; has_mark && rl=1
  nt=0; has_nat && nt=1
  fw=0; has_fwd && fw=1
  n=0
  n=$(ipset list $SET 2>/dev/null | awk 'f && NF { c++ } /^Members:/ { f=1 } END { print c+0 }')
  ir=$(ip rule show 2>/dev/null | grep -c "fwmark $MARK lookup $TABLE")
  rt=$(ip route show table $TABLE 2>/dev/null | grep -c "default via $PROXY")
  cr=$(grep -c "rpp.sh ensure" /etc/crontabs/root 2>/dev/null)
  echo "enabled=$en"
  echo "rule=$rl"
  echo "nat=$nt"
  echo "fwd=$fw"
  echo "ips=$n"
  echo "iprule=$ir"
  echo "route=$rt"
  echo "cron=$cr"
}

case "$1" in
  apply) apply ;;
  clear) clear ;;
  ensure) ensure ;;
  status) status ;;
  *) echo "usage: rpp.sh apply|clear|ensure|status"; exit 1 ;;
esac
"""


def build_deploy_script(cfg, state):
    ips = "\n".join(i["ip"] for i in state["ips"])
    match = state.get("match", "dst")
    if match not in ("src", "dst"):
        match = "dst"
    parts = str(cfg["proxy_ip"]).split(".")
    # 每设备虚拟源地址（仅 src 模式）：普通 IPv4 条目 → 10.66.<o3>.<o4>
    alias_items = []
    if match == "src":
        for _i in state.get("ips", []):
            _ip = str(_i.get("ip", ""))
            if "/" in _ip:
                continue
            _p = _ip.split(".")
            try:
                _o3, _o4 = int(_p[2]), int(_p[3])
            except (IndexError, ValueError):
                continue
            if 1 <= _o4 <= 254:
                alias_items.append("%s=10.66.%d.%d" % (_ip, _o3, _o4))
    lannet = ".".join(parts[:3]) + ".0/24" if len(parts) == 4 else "192.168.1.0/24"
    sh = ROUTER_SH
    sh = sh.replace("@@SET@@", cfg["set_name"]).replace("@@MARK@@", cfg["mark"])
    sh = sh.replace("@@TABLE@@", str(cfg["table"])).replace("@@PROXY@@", cfg["proxy_ip"])
    sh = sh.replace("@@LAN@@", cfg["lan_if"])
    sh = sh.replace("@@MATCH@@", match).replace("@@LANNET@@", lannet)
    sh = sh.replace("@@ALIASES@@", " ".join(alias_items))
    return (
        "mkdir -p /data/rpp\n"
        "cat > /data/rpp/ips <<'RPP_EOF'\n" + ips + "\nRPP_EOF\n"
        "cat > /data/rpp/rpp.sh <<'RPP_EOF'\n" + sh + "RPP_EOF\n"
        "chmod 700 /data/rpp/rpp.sh\n"
        "grep -q 'rpp.sh ensure' /etc/crontabs/root 2>/dev/null || "
        "echo '* * * * * /data/rpp/rpp.sh ensure' >> /etc/crontabs/root\n"
        "/etc/init.d/cron restart 2>/dev/null\n"
        "/data/rpp/rpp.sh apply\n"
        "/data/rpp/rpp.sh status\n"
    )


def router_cmd(cfg, action):
    return router_ssh(cfg, f"/data/rpp/rpp.sh {action}\n")


def proxy_host_ssh(cfg, script, timeout=60):
    """SSH 到代理主机（每 IP 节点规则同步用；与路由器共用 SSH 密码/DPAPI，端口 cfg.proxy_ssh_port）。"""
    tools = os.path.join(BASE, "tools")
    env = dict(os.environ)
    env.update({
        "RP_PASS": get_password(cfg),
        "SSH_ASKPASS": os.path.join(tools, "askpass.cmd"),
        "SSH_ASKPASS_REQUIRE": "force",
        "DISPLAY": "dummy",
    })
    cmd = [
        "ssh",
        "-o", "UserKnownHostsFile=" + os.path.join(tools, "known_hosts"),
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "HostKeyAlgorithms=+ssh-rsa",
        "-o", "PreferredAuthentications=password",
        "-o", "NumberOfPasswordPrompts=1",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
        "-p", str(cfg.get("proxy_ssh_port") or 22),
        f"{cfg.get('proxy_ssh_user') or 'root'}@{cfg['proxy_ip']}",
        "sh -s",
    ]
    try:
        p = subprocess.run(cmd, input=script.encode("utf-8"), capture_output=True, env=env,
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "ssh 超时"
    except OSError as e:
        return 127, f"无法执行 ssh: {e}"
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()


def perip_aliases(state):
    """src 模式下普通 IPv4 条目的虚拟源地址：10.66.<o3>.<o4>（与路由器脚本一致）。"""
    out = {}
    if state.get("match", "dst") != "src":
        return out
    for i in state.get("ips", []):
        ip = str(i.get("ip", ""))
        if "/" in ip:
            continue
        p = ip.split(".")
        try:
            o3, o4 = int(p[2]), int(p[3])
        except (IndexError, ValueError):
            continue
        if 1 <= o4 <= 254:
            out[ip] = "10.66.%d.%d" % (o3, o4)
    return out


def perip_rules(state):
    """每 IP 节点 → mihomo 规则列表。
    src 模式：SRC-IP-CIDR,<虚拟源>/32,<节点>；dst 模式：IP-CIDR,<目标>,<节点>。"""
    rules = []
    if state.get("match", "dst") == "src":
        al = perip_aliases(state)
        for i in state.get("ips", []):
            node = str(i.get("node") or "").strip()
            if node and i.get("ip") in al:
                rules.append("SRC-IP-CIDR,%s/32,%s" % (al[i["ip"]], node))
    else:
        for i in state.get("ips", []):
            node = str(i.get("node") or "").strip()
            if node:
                rules.append("IP-CIDR,%s,%s" % (i["ip"], node))
    return rules


def sync_perip(cfg, state):
    """把每 IP 节点规则写到代理主机 /etc/mihomo/rpp_perip.json 并调用 rpp-perip-apply.py 热重载。"""
    if not cfg.get("proxy_ssh_port"):
        return False
    rules = perip_rules(state)
    payload = json.dumps({"rules": rules}, ensure_ascii=False).encode("utf-8")
    b64 = base64.b64encode(payload).decode("ascii")
    script = (
        "set -e\n"
        "base64 -d > /etc/mihomo/rpp_perip.json <<'RPP_PERIP'\n" + b64 + "\nRPP_PERIP\n"
        "python3 /usr/local/sbin/rpp-perip-apply.py\n"
    )
    rc, out = proxy_host_ssh(cfg, script, timeout=90)
    if rc != 0:
        raise RuntimeError("同步每 IP 节点规则失败: " + out[-300:])
    log("每 IP 节点规则已同步: " + ("; ".join(rules) if rules else "(无)"))
    # mihomo 刚热重载：清空探测缓存/失败计数，避免重载瞬间的探测失败被算进看门狗
    _UPSTREAM["at"] = 0.0
    _UPSTREAM["fails"] = 0
    return True


def parse_status(text):
    return dict(kv.split("=", 1) for kv in text.splitlines()
                if "=" in kv and " " not in kv.split("=", 1)[0])


def router_status(cfg, force=False):
    key = f"{cfg['router_host']}:{cfg['router_port']}:{cfg['set_name']}"
    now = time.time()
    with STATUS_LOCK:
        if not force and _STATUS_CACHE["key"] == key and now - _STATUS_CACHE["at"] < 8:
            return parse_status(_STATUS_CACHE["text"]), None
    try:
        rc, out = router_cmd(cfg, "status")
    except Exception as e:  # noqa: BLE001
        return {}, str(e)
    if rc != 0:
        return {}, f"rc={rc} {out[-300:]}"
    with STATUS_LOCK:
        _STATUS_CACHE.update(at=now, key=key, text=out)
    return parse_status(out), None


def invalidate_status():
    with STATUS_LOCK:
        _STATUS_CACHE["at"] = 0.0


# ------------------------------------------------------------------ local checks
def proxy_online(cfg):
    """代理入口是否在监听。tproxy 模式下是代理主机的 mihomo mixed 端口，否则是本机 mixed 端口。"""
    port = int(cfg["proxy_port"])
    hosts = []
    if cfg.get("proxy_ip"):
        hosts.append(cfg["proxy_ip"])
    if "127.0.0.1" not in hosts:
        hosts.append("127.0.0.1")
    for host in hosts:
        try:
            with socket.create_connection((host, port), timeout=1.5):
                return True
        except OSError:
            continue
    return False


_HEALTH_URL = "https://www.gstatic.com/generate_204"
_UPSTREAM = {"at": 0.0, "ok": None, "fails": 0}


def proxy_upstream_ok(cfg, ttl=15.0):
    """经 mihomo mixed 端口做端到端探测，判断代理上游（订阅节点）是否真的可用。
    结果缓存 ttl 秒；连续失败次数累计在 _UPSTREAM["fails"]，供看门狗防抖。"""
    now = time.time()
    if _UPSTREAM["ok"] is not None and now - _UPSTREAM["at"] < ttl:
        return bool(_UPSTREAM["ok"])
    proxy = "http://%s:%s" % (cfg.get("proxy_ip", "127.0.0.1"), cfg.get("proxy_port", 7890))
    ok = False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        req = urllib.request.Request(cfg.get("health_url") or _HEALTH_URL,
                                     headers={"User-Agent": "RPP-health/1.0"})
        with opener.open(req, timeout=8) as r:
            ok = 200 <= int(getattr(r, "status", 0)) < 400
    except Exception:  # noqa: BLE001
        ok = False
    _UPSTREAM.update(at=time.time(), ok=ok,
                     fails=(0 if ok else int(_UPSTREAM.get("fails") or 0) + 1))
    return ok


def is_tproxy(cfg):
    return cfg.get("proxy_mode", "tun") == "tproxy"


def tun_present():
    """检测 mihomo TUN 网卡 (wintun)。返回网卡名或 None。"""
    try:
        out = subprocess.run(["ipconfig", "/all"], capture_output=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW).stdout
        text = out.decode("gbk", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    for b in re.split(r"\r?\n(?=\S)", text):
        low = b.lower()
        if "tap-windows" in low:
            continue
        if "wintun" not in low and "flclash" not in low and "mihomo" not in low:
            continue
        if re.search(r"IPv4.*:\s*(\d+\.\d+)", b):
            return b.splitlines()[0].strip()
    return None


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def fix_weak_host(cfg):
    """允许本机接收目的地址不是自己的数据包（弱主机模型）。需要管理员。"""
    ps = (
        "$a = Get-NetIPAddress -IPAddress '{ip}' -AddressFamily IPv4 -ErrorAction SilentlyContinue "
        "| Select-Object -First 1 -ExpandProperty InterfaceAlias; "
        "if ($a) {{ Set-NetIPInterface -InterfaceAlias $a -WeakHostReceive Enabled -WeakHostSend Enabled "
        "-Forwarding Enabled -ErrorAction SilentlyContinue; Write-Output $a }}"
    ).format(ip=cfg["proxy_ip"])
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                             timeout=25, creationflags=CREATE_NO_WINDOW)
        name = out.stdout.decode("gbk", "replace").strip()
        if name:
            log(f"已设置弱主机/转发: {name}")
        else:
            log("未找到持有 proxy_ip 的网卡，弱主机设置跳过")
    except (OSError, subprocess.SubprocessError) as e:
        log(f"设置弱主机失败: {e}")


# ------------------------------------------------------------------ actions
def do_apply(cfg, state):
    rc, out = router_ssh(cfg, build_deploy_script(cfg, state))
    if rc != 0:
        raise RuntimeError(f"下发失败 rc={rc}: {out[-400:]}")
    # 取最后一段 status 输出进行校验
    last = "\n".join(out.splitlines()[-8:])
    st = parse_status(last)
    if (st.get("enabled") != "1" or st.get("rule") != "1" or st.get("nat") != "1"
            or st.get("fwd") != "1" or st.get("iprule") != "1" or st.get("route") != "1"):
        raise RuntimeError("路由器未确认规则生效: " + last[-400:])
    invalidate_status()
    return st


def do_clear(cfg):
    rc, out = router_cmd(cfg, "clear")
    if rc != 0:
        raise RuntimeError(f"清除失败 rc={rc}: {out[-400:]}")
    invalidate_status()


def full_status(cfg, state, force=False):
    st, err = router_status(cfg, force)
    online = proxy_online(cfg)
    mode = cfg.get("proxy_mode", "tun")
    tun = tun_present()
    if mode == "tproxy":
        entry = ("TProxy @" + cfg["proxy_ip"]) if online else None
    else:
        entry = tun
    out = {
        "enabled": bool(state.get("enabled")),
        "paused": state.get("paused"),
        "ips": state["ips"],
        "match": state.get("match", "dst"),
        "perip_rules": perip_rules(state),
        "router": st,
        "router_error": err,
        "proxy_online": online,
        "proxy_usable": (proxy_upstream_ok(cfg) if (online and mode == "tproxy") else None),
        "proxy_port": cfg["proxy_port"],
        "proxy_ip": cfg["proxy_ip"],
        "proxy_mode": mode,
        "tun": entry,
        "admin": is_admin(),
        "password_set": bool(cfg.get("password_dpapi")),
        "events": list(EVENTS)[-60:],
    }
    return out


def mihomo_api(cfg, path, method="GET", body=None, timeout=8):
    """调用代理主机上 mihomo 的 REST API（external-controller，带 secret）。"""
    base = (cfg.get("mihomo_url") or ("http://" + str(cfg.get("proxy_ip", "127.0.0.1")) + ":9090")).rstrip("/")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    secret = cfg.get("mihomo_secret") or ""
    if secret:
        req.add_header("Authorization", "Bearer " + secret)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def proxy_group_name(cfg):
    name = (cfg.get("proxy_group") or "").strip()
    if name:
        return name
    # 未配置时自动取第一个非 GLOBAL 的 Selector 组
    try:
        pals = mihomo_api(cfg, "/proxies").get("proxies", {})
    except Exception:  # noqa: BLE001
        return ""
    for pname, p in pals.items():
        if p.get("type") == "Selector" and pname != "GLOBAL":
            return pname
    return ""


_SPEED = {"t": 0.0, "up": 0, "down": 0}
_SPEED_LOCK = threading.Lock()


def mihomo_stats(cfg):
    conn = mihomo_api(cfg, "/connections")
    up = int(conn.get("uploadTotal") or 0)
    dn = int(conn.get("downloadTotal") or 0)
    now = time.time()
    with _SPEED_LOCK:
        p = dict(_SPEED)
        _SPEED.update(t=now, up=up, down=dn)
    up_speed = dn_speed = 0.0
    if p["t"] and now > p["t"]:
        dt = now - p["t"]
        up_speed = max(0.0, (up - p["up"]) / dt)
        dn_speed = max(0.0, (dn - p["down"]) / dt)
    conns = conn.get("connections") or []
    rows = []
    for c in conns:
        m = c.get("metadata") or {}
        chains = c.get("chains") or []
        rows.append({
            "network": m.get("network"),
            "host": m.get("host") or m.get("sniffHost") or m.get("destinationIP") or "",
            "port": m.get("destinationPort") or "",
            "ip": m.get("destinationIP"),
            "rule": c.get("rule"), "rulePayload": c.get("rulePayload"),
            "chain": chains[0] if chains else "",
            "upload": c.get("upload") or 0, "download": c.get("download") or 0,
            "start": c.get("start"),
        })
    rows.sort(key=lambda x: (x["upload"] + x["download"]), reverse=True)
    return {"uploadTotal": up, "downloadTotal": dn, "upSpeed": up_speed, "downSpeed": dn_speed,
            "count": len(conns), "connections": rows[:12], "at": now}


def watchdog_loop():
    while True:
        time.sleep(5)
        with LOCK:
            cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
            state = load_json(STATE_PATH, DEFAULT_STATE)
            if not state.get("enabled") or not cfg.get("password_dpapi"):
                continue
            try:
                online = proxy_online(cfg)
                tun = tun_present()
                upstream_ok = None
                if is_tproxy(cfg):
                    ok = online
                    if ok:
                        # 端口在监听 != 代理可用：订阅到期/节点全挂时端口仍在线，需端到端探测
                        upstream_ok = proxy_upstream_ok(cfg)
                        ok = upstream_ok
                else:
                    ok = online and tun is not None
                paused = state.get("paused")
                if not ok and not paused:
                    if online and is_tproxy(cfg) and upstream_ok is False and int(_UPSTREAM.get("fails") or 0) < 3:
                        continue  # 连续失败不足 3 次不算（防抖），等下一次探测确认
                    if not online:
                        reason = "代理端口不可达"
                    elif is_tproxy(cfg) and upstream_ok is False:
                        reason = "代理节点不可用（订阅到期或节点全部失败）"
                    else:
                        reason = "TUN 未开启"
                    log(f"看门狗: {reason}，临时摘除路由器规则")
                    try:
                        do_clear(cfg)
                        state["paused"] = reason
                        save_json(STATE_PATH, state)
                    except Exception as e:  # noqa: BLE001
                        log(f"看门狗摘除失败: {e}")
                elif ok and paused:
                    log("看门狗: 代理已恢复，重新下发规则")
                    try:
                        do_apply(cfg, state)
                        state.pop("paused", None)
                        save_json(STATE_PATH, state)
                    except Exception as e:  # noqa: BLE001
                        log(f"看门狗回挂失败: {e}")
            except Exception as e:  # noqa: BLE001
                log(f"看门狗异常: {e}")


# ------------------------------------------------------------------ http
class Handler(BaseHTTPRequestHandler):
    server_version = "RPP/1.0"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        raw = (self.headers.get("Host") or "").strip().lower()
        host = raw
        if host.startswith("["):
            end = host.find("]")
            host = host[1:end] if end != -1 else host
        elif ":" in host:
            host = host.rsplit(":", 1)[0]
        if host in ("localhost", "127.0.0.1", "::1"):
            return True
        if host in (socket.gethostname().lower(), socket.getfqdn().lower()):
            return True
        # 允许任意私网/回环/链路本地 IP 字面量（局域网访问或反代用），拒绝公网域名防 DNS rebinding
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return False
        return ip.is_loopback or ip.is_private or ip.is_link_local

    def _auth_ok(self):
        cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        user = cfg.get("webui_user") or ""
        stored = cfg.get("webui_password_hash") or ""
        if not user and not stored:
            return True
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(auth[6:].strip()).decode("utf-8")
            u, sep, p = raw.partition(":")
            if not sep:
                return False
        except Exception:  # noqa: BLE001
            return False
        return hmac.compare_digest(u, user) and verify_webui_password(p, stored)

    def _require_auth(self):
        if self._auth_ok():
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Router Proxy Panel", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        body = b"401 Unauthorized"
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return False

    def json_out(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            return {}

    def do_GET(self):
        if not self._host_ok():
            self.json_out(403, {"ok": False, "error": "forbidden host"})
            return
        if not self._require_auth():
            return
        u = urlparse(self.path)
        if u.path == "/":
            with open(os.path.join(BASE, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/status":
            force = parse_qs(u.query).get("force") == ["1"]
            with LOCK:
                cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
                state = load_json(STATE_PATH, DEFAULT_STATE)
                self.json_out(200, full_status(cfg, state, force))
        elif u.path == "/api/config":
            cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
            out = clean_config(cfg)
            out["password_set"] = bool(cfg.get("password_dpapi"))
            self.json_out(200, out)
        elif u.path == "/api/nodes":
            with LOCK:
                cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
            gname = proxy_group_name(cfg)
            try:
                pals = mihomo_api(cfg, "/proxies").get("proxies", {})
                g = pals.get(gname, {})
                nodes = []
                for n in (g.get("all") or []):
                    p = pals.get(n, {})
                    h = p.get("history") or []
                    nodes.append({"name": n, "type": p.get("type"), "delay": (h[-1].get("delay") if h else 0)})
                cfgm = mihomo_api(cfg, "/configs")
                self.json_out(200, {"ok": True, "group": gname, "now": g.get("now"), "nodes": nodes,
                                    "mode": cfgm.get("mode", "rule")})
            except Exception as e:  # noqa: BLE001
                self.json_out(400, {"ok": False, "error": f"读取节点失败: {e}"})
        elif u.path == "/api/stats":
            with LOCK:
                cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
            try:
                self.json_out(200, {"ok": True, **mihomo_stats(cfg)})
            except Exception as e:  # noqa: BLE001
                self.json_out(400, {"ok": False, "error": f"读取统计失败: {e}"})
        else:
            self.json_out(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            self.json_out(403, {"ok": False, "error": "forbidden host"})
            return
        if not self._require_auth():
            return
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            self.json_out(415, {"ok": False, "error": "Content-Type must be application/json"})
            return
        path = urlparse(self.path).path
        try:
            body = self.body()
            with LOCK:
                cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
                state = load_json(STATE_PATH, DEFAULT_STATE)
                if path == "/api/ip/add":
                    ip = normalize_ip(body.get("ip", ""))
                    note = str(body.get("note", "")).strip()[:60]
                    if any(i["ip"] == ip for i in state["ips"]):
                        raise ValueError("该 IP 已存在")
                    state["ips"].append({"ip": ip, "note": note, "at": time.strftime("%Y-%m-%d %H:%M")})
                    save_json(STATE_PATH, state)
                    if state["enabled"] and not state.get("paused"):
                        do_apply(cfg, state)
                    try:
                        sync_perip(cfg, state)
                    except Exception as e:  # noqa: BLE001
                        log(f"每 IP 节点规则同步失败: {e}")
                    log(f"添加 IP: {ip}")
                elif path == "/api/ip/remove":
                    ip = str(body.get("ip", "")).strip()
                    state["ips"] = [i for i in state["ips"] if i["ip"] != ip]
                    save_json(STATE_PATH, state)
                    if state["enabled"] and not state.get("paused"):
                        do_apply(cfg, state)
                    try:
                        sync_perip(cfg, state)
                    except Exception as e:  # noqa: BLE001
                        log(f"每 IP 节点规则同步失败: {e}")
                    log(f"删除 IP: {ip}")
                elif path == "/api/ip/node":
                    ip = str(body.get("ip", "")).strip()
                    node = str(body.get("node", "") or "").strip()
                    entry = next((i for i in state["ips"] if i["ip"] == ip), None)
                    if entry is None:
                        raise ValueError("该 IP 不在列表中")
                    if node:
                        if "," in node or "\n" in node or "\r" in node:
                            raise ValueError("节点名含非法字符")
                        if state.get("match", "dst") == "src" and "/" in ip:
                            raise ValueError("来源设备模式下 CIDR 条目不支持单独选节点")
                        pals = mihomo_api(cfg, "/proxies").get("proxies", {})
                        gname = proxy_group_name(cfg)
                        g = pals.get(gname, {})
                        if node not in (g.get("all") or []):
                            raise ValueError("节点不在当前代理组: " + node)
                        entry["node"] = node
                    else:
                        entry.pop("node", None)
                    save_json(STATE_PATH, state)
                    sync_perip(cfg, state)
                    log("设置节点: " + ip + " -> " + (node or "默认（跟随主组）"))
                elif path == "/api/match":
                    want = str(body.get("match", "")).strip()
                    if want not in ("src", "dst"):
                        raise ValueError("match 只能是 src（来源设备）或 dst（目标 IP）")
                    if state.get("match", "dst") != want:
                        if state.get("enabled"):
                            do_clear(cfg)
                        state["match"] = want
                        save_json(STATE_PATH, state)
                        state.pop("paused", None)
                        if state.get("enabled"):
                            do_apply(cfg, state)
                        try:
                            sync_perip(cfg, state)
                        except Exception as e:  # noqa: BLE001
                            log(f"每 IP 节点规则同步失败: {e}")
                        log("匹配方式切换为: " + ("来源设备 IP" if want == "src" else "目标 IP"))
                elif path == "/api/toggle":
                    want = bool(body.get("enabled"))
                    if want:
                        if not cfg.get("password_dpapi"):
                            raise ValueError("尚未设置路由器密码")
                        if not state["ips"]:
                            raise ValueError("IP 列表为空")
                        if not proxy_online(cfg):
                            raise ValueError("代理入口未监听，请先启动代理主机上的 mihomo")
                        if is_tproxy(cfg):
                            pass  # 远端 Linux mihomo: REDIRECT/TPROXY 规则由代理主机的 mihomo-tproxy.service 管理
                        elif tun_present() is None:
                            raise ValueError("未检测到 TUN 网卡，请先在 FlClash 中开启虚拟网卡并以管理员身份运行")
                        elif is_admin():
                            fix_weak_host(cfg)
                        else:
                            log("提示: 面板非管理员运行，无法自动设置弱主机；如转发不通请以管理员运行 setup-windows.ps1")
                        do_apply(cfg, state)
                        state["enabled"] = True
                        state.pop("paused", None)
                        try:
                            sync_perip(cfg, state)
                        except Exception as e:  # noqa: BLE001
                            log(f"每 IP 节点规则同步失败: {e}")
                        log("代理转发已开启")
                    else:
                        do_clear(cfg)
                        state["enabled"] = False
                        state.pop("paused", None)
                        log("代理转发已关闭")
                    save_json(STATE_PATH, state)
                elif path == "/api/node":
                    name = str(body.get("name", "")).strip()
                    if not name:
                        raise ValueError("节点名为空")
                    gname = proxy_group_name(cfg)
                    pals = mihomo_api(cfg, "/proxies").get("proxies", {})
                    g = pals.get(gname, {})
                    if name not in (g.get("all") or []):
                        raise ValueError("节点不在该代理组中: " + name)
                    mihomo_api(cfg, "/proxies/" + quote(gname, safe=""), method="PUT", body={"name": name})
                    log("切换代理节点: " + name)
                    self.json_out(200, {"ok": True, "now": name})
                    return
                elif path == "/api/delay":
                    name = str(body.get("name") or "").strip()
                    if not name:
                        gname = proxy_group_name(cfg)
                        g = mihomo_api(cfg, "/proxies/" + quote(gname, safe=""))
                        name = g.get("now") or ""
                    if not name:
                        raise ValueError("没有可测速的节点")
                    qs = urllib.parse.urlencode({"timeout": 6000, "url": "http://www.gstatic.com/generate_204"})
                    r = mihomo_api(cfg, "/proxies/" + quote(name, safe="") + "/delay?" + qs, timeout=12)
                    self.json_out(200, {"ok": True, "name": name, "delay": r.get("delay", 0)})
                    return
                elif path == "/api/mode":
                    mode = str(body.get("mode", "")).strip().lower()
                    if mode not in ("rule", "global", "direct"):
                        raise ValueError("mode 只能是 rule / global / direct")
                    mihomo_api(cfg, "/configs", method="PATCH", body={"mode": mode})
                    log("mihomo 路由模式: " + mode)
                    self.json_out(200, {"ok": True, "mode": mode})
                    return
                elif path == "/api/connections/clear":
                    mihomo_api(cfg, "/connections", method="DELETE")
                    log("已清空 mihomo 连接")
                    self.json_out(200, {"ok": True})
                    return
                elif path == "/api/config":
                    for k, val in body.items():
                        if k in ("router_host", "router_user", "proxy_ip", "lan_if", "router_port",
                                 "proxy_port", "set_name", "mark", "table", "panel_port", "panel_host", "proxy_mode",
                                 "proxy_ssh_port", "proxy_ssh_user"):
                            cfg[k] = val
                    if cfg.get("proxy_mode") not in ("tun", "tproxy"):
                        raise ValueError("proxy_mode 只能是 tun 或 tproxy")
                    # 规范化并校验
                    if not re.match(r"^[A-Za-z0-9_.:-]+$", str(cfg["router_host"])):
                        raise ValueError("路由器地址格式不对")
                    if not re.match(r"^[A-Za-z0-9_.-]{1,32}$", str(cfg["router_user"])):
                        raise ValueError("SSH 用户名格式不对")
                    if not re.match(r"^[A-Za-z0-9_.-]{1,32}$", str(cfg.get("proxy_ssh_user") or "root")):
                        raise ValueError("代理主机 SSH 用户名格式不对")
                    if not re.match(r"^[A-Za-z0-9_.:@-]{1,24}$", str(cfg["lan_if"])):
                        raise ValueError("LAN 接口名格式不对")
                    if not re.match(r"^[A-Za-z0-9_.:-]{1,64}$", str(cfg.get("panel_host") or "0.0.0.0")):
                        raise ValueError("面板监听地址格式不对")
                    normalize_ip(cfg["proxy_ip"])
                    for k in ("router_port", "proxy_port", "table", "panel_port", "proxy_ssh_port"):
                        cfg[k] = int(cfg[k])
                        if not 1 <= cfg[k] <= 65535 and k != "table":
                            raise ValueError(f"{k} 超出范围")
                    if cfg["table"] < 1 or cfg["table"] > 252:
                        raise ValueError("路由表编号应为 1-252")
                    if "webui_user" in body:
                        wu = str(body.get("webui_user") or "").strip()
                        if not re.match(r"^[A-Za-z0-9_.@-]{1,64}$", wu):
                            raise ValueError("WebUI 用户名格式不对")
                        cfg["webui_user"] = wu
                    if body.get("webui_password"):
                        cfg["webui_password_hash"] = hash_webui_password(str(body["webui_password"]))
                    pw = body.get("password")
                    save_needed = True
                    if pw:
                        set_password(cfg, str(pw))
                        save_needed = False
                    if save_needed:
                        save_json(CONFIG_PATH, cfg)
                    invalidate_status()
                    log("连接设置已保存")
                else:
                    self.json_out(404, {"ok": False, "error": "not found"})
                    return
                self.json_out(200, {"ok": True, **full_status(cfg, state)})
        except Exception as e:  # noqa: BLE001
            try:
                log(f"操作失败 {path}: {e}")
            except Exception:  # noqa: BLE001
                pass
            self.json_out(400, {"ok": False, "error": str(e)})


# ------------------------------------------------------------------ main
def main():
    if "--set-password" in sys.argv:
        cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        pw = getpass.getpass("路由器 SSH 密码: ")
        if not pw:
            print("密码为空，已取消")
            return
        set_password(cfg, pw)
        print("已保存（DPAPI 加密）")
        return
    if "--password-stdin" in sys.argv:
        cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        pw = sys.stdin.readline().rstrip("\r\n")
        if not pw:
            print("密码为空，已取消")
            return
        set_password(cfg, pw)
        print("已保存（DPAPI 加密）")
        return

    cfg = load_json(CONFIG_PATH, DEFAULT_CONFIG)
    if not os.path.exists(STATE_PATH):
        save_json(STATE_PATH, DEFAULT_STATE)
    if "--status" in sys.argv:
        print(json.dumps(full_status(cfg, load_json(STATE_PATH, DEFAULT_STATE), True), ensure_ascii=False, indent=2))
        return

    threading.Thread(target=watchdog_loop, daemon=True).start()
    port = int(cfg["panel_port"])
    host = str(cfg.get("panel_host") or "0.0.0.0")
    srv = ThreadingHTTPServer((host, port), Handler)
    log(f"面板已启动 http://{host}:{port}  (路由器 {cfg['router_host']}, 本机 {cfg['proxy_ip']})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
