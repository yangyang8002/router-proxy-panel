#!/usr/bin/env python3
"""Upload a local file to the proxy host over SSH (base64 through stdin), verify sha256.

  python upload66.py <local> <remote> [mode]
"""
import base64
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ssh66  # noqa: E402


def main():
    local, remote = sys.argv[1], sys.argv[2]
    mode = sys.argv[3] if len(sys.argv) > 3 else "600"
    data = open(local, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    b64 = base64.b64encode(data).decode("ascii")
    script = (
        "set -e\n"
        "base64 -d > '%s.rppnew' <<'RPP_B64'\n%s\nRPP_B64\n"
        "sha256sum '%s.rppnew' | awk '{print $1}'\n"
        "mv -f '%s.rppnew' '%s'\n"
        "chmod %s '%s'\n"
        "ls -l '%s'\n"
    ) % (remote, b64, remote, remote, remote, mode, remote, remote)
    rc, out = ssh66.run(script, timeout=120)
    print("upload rc", rc)
    lines = out.strip().splitlines()
    print("\n".join(lines[-5:]))
    got = None
    for ln in lines:
        t = ln.strip().split()[0] if ln.strip() else ""
        if len(t) == 64 and all(ch in "0123456789abcdef" for ch in t):
            got = t
            break
    print("local sha256:", sha)
    print("remote sha256:", got)
    print("MATCH" if got == sha else "MISMATCH")
    sys.exit(0 if got == sha and rc == 0 else 1)


if __name__ == "__main__":
    main()
