#!/usr/bin/env python3
"""Run commands on the Linux proxy host over SSH with askpass.

  python ssh66.py "uname -a" "ls -la"
  python ssh66.py --file probe.sh        # run local shell script via stdin
Password comes from env RP_PASS (same as router) or tools/askpass.cmd via SSH_ASKPASS.
Connection settings come from env: RPP_PROXY_SSH_HOST / RPP_PROXY_SSH_PORT / RPP_PROXY_SSH_USER.
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("RPP_PROXY_SSH_HOST", "192.168.1.66")
PORT = os.environ.get("RPP_PROXY_SSH_PORT", "22")
USER = os.environ.get("RPP_PROXY_SSH_USER", "root")


def ssh_opts():
    return [
        "ssh",
        "-o", "UserKnownHostsFile=" + os.path.join(BASE, "known_hosts"),
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "HostKeyAlgorithms=+ssh-rsa",
        "-o", "PreferredAuthentications=password",
        "-o", "NumberOfPasswordPrompts=1",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
        "-p", PORT,
        f"{USER}@{HOST}",
    ]


def run(script, timeout=60):
    env = dict(os.environ)
    if os.environ.get("RP_PASS"):
        env.update({
            "RP_PASS": os.environ["RP_PASS"],
            "SSH_ASKPASS": os.path.join(BASE, "askpass.cmd"),
            "SSH_ASKPASS_REQUIRE": "force",
            "DISPLAY": "dummy",
        })
    p = subprocess.run(ssh_opts() + ["sh -s"], input=script.encode("utf-8"),
                       capture_output=True, env=env, timeout=timeout)
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    return p.returncode, out


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("usage: ssh66.py '<cmd>' ... | --file <script>")
        sys.exit(2)
    if args[0] == "--file":
        script = open(args[1], "rb").read().replace(b"\r\n", b"\n").decode("utf-8")
        rc, out = run(script, timeout=300)
        print(out, end="")
        sys.exit(rc)
    for cmd in args:
        rc, out = run(cmd + "\n")
        print(f"===== {cmd}  [rc={rc}]")
        print(out.rstrip())
