#!/usr/bin/env python3
"""Offline tests for toralizer.so.

Starts a fake SOCKS5 server on the address toralizer hard-codes
(127.0.0.1:9050), then runs small Python clients with LD_PRELOAD set and
checks the bytes toralizer sends and how it handles the replies.
No Tor network is needed.

Usage: python3 tests/test_socks5.py build/toralizer.so

Set PRELOAD_PREFIX to a library that must load first (e.g. libasan.so for an
AddressSanitizer build of toralizer.so); see `make check-asan`.
"""
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading

PROXY = ("127.0.0.1", 9050)


def recv_exact(conn, n):
    data = b""
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            raise ConnectionError("client closed early")
        data += chunk
    return data


class FakeSocks5:
    """Accepts one client per scenario and records the CONNECT request."""

    def __init__(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(PROXY)
        self.srv.listen(5)
        self.request = None
        self.error = None

    def serve_once(self, reply, echo=True):
        self.request = None
        self.error = None

        def run():
            try:
                conn, _ = self.srv.accept()
                with conn:
                    greet = recv_exact(conn, 3)
                    assert greet == b"\x05\x01\x00", greet
                    conn.sendall(b"\x05\x00")
                    head = recv_exact(conn, 4)
                    atyp = head[3]
                    alen = {1: 4, 4: 16}[atyp]
                    self.request = head + recv_exact(conn, alen + 2)
                    conn.sendall(reply)
                    if echo and reply[1] == 0:
                        msg = recv_exact(conn, 4)
                        conn.sendall(msg[::-1])
            except Exception as exc:  # reported by the test
                self.error = exc

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t


CLIENT = r"""
import socket, sys
family = socket.AF_INET6 if ":" in sys.argv[1] else socket.AF_INET
s = socket.socket(family, socket.SOCK_STREAM)
s.settimeout(10)
try:
    s.connect((sys.argv[1], int(sys.argv[2])))
except OSError as exc:
    print("CONNECT-FAILED", exc)
    sys.exit(3)
s.sendall(b"ping")
data = b""
while len(data) < 4:
    chunk = s.recv(4 - len(data))
    if not chunk:
        break
    data += chunk
print(data.decode())
"""


def preload_env(so):
    libs = [os.path.abspath(so)]
    prefix = os.environ.get("PRELOAD_PREFIX")
    if prefix:
        libs.insert(0, prefix)
    return dict(os.environ, LD_PRELOAD=":".join(libs))


def run_client(so, host, port):
    env = preload_env(so)
    return subprocess.run(
        [sys.executable, "-c", CLIENT, host, str(port)],
        env=env, capture_output=True, text=True, timeout=30,
    )


def ok_reply_ipv4():
    return b"\x05\x00\x00\x01" + bytes([127, 0, 0, 1]) + struct.pack("!H", 9050)


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: test_socks5.py path/to/toralizer.so")
    so = sys.argv[1]
    fake = FakeSocks5()
    failures = 0

    def check(name, cond, detail=""):
        nonlocal failures
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            failures += 1
            if detail:
                print(detail)

    # 1) IPv4 target: request is ATYP=1 with address and port, data flows.
    t = fake.serve_once(ok_reply_ipv4())
    r = run_client(so, "203.0.113.5", 8080)
    t.join(10)
    want = b"\x05\x01\x00\x01" + socket.inet_aton("203.0.113.5") + struct.pack("!H", 8080)
    check("ipv4 request bytes", fake.request == want, repr((fake.request, fake.error)))
    check("ipv4 data through proxy", r.returncode == 0 and r.stdout.strip() == "gnip",
          r.stdout + r.stderr)

    # 2) IPv6 target: request is ATYP=4 with 16-byte address.
    #    Skipped where the host cannot create AF_INET6 sockets at all.
    try:
        socket.socket(socket.AF_INET6, socket.SOCK_STREAM).close()
        have_ipv6 = True
    except OSError:
        have_ipv6 = False
    if have_ipv6:
        t = fake.serve_once(ok_reply_ipv4())
        r = run_client(so, "2001:db8::1", 443)
        t.join(10)
        want = (b"\x05\x01\x00\x04" + socket.inet_pton(socket.AF_INET6, "2001:db8::1")
                + struct.pack("!H", 443))
        check("ipv6 request bytes", fake.request == want, repr((fake.request, fake.error)))
        check("ipv6 data through proxy", r.returncode == 0 and r.stdout.strip() == "gnip",
              r.stdout + r.stderr)
    else:
        print("SKIP ipv6 (no AF_INET6 sockets on this host)")

    # 3) Reply with a 255-byte domain as BND.ADDR (largest legal reply).
    reply = b"\x05\x00\x00\x03" + bytes([255]) + b"a" * 255 + struct.pack("!H", 1)
    t = fake.serve_once(reply)
    r = run_client(so, "198.51.100.7", 80)
    t.join(10)
    check("max-length domain reply", r.returncode == 0 and r.stdout.strip() == "gnip",
          r.stdout + r.stderr)

    # 4) Proxy refuses (REP=0x05): connect() must fail.
    t = fake.serve_once(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00", echo=False)
    r = run_client(so, "192.0.2.1", 80)
    t.join(10)
    check("refused CONNECT fails", r.returncode == 3 and "REP=0x05" in r.stderr,
          r.stdout + r.stderr)

    # 5) AF_UNIX sockets are passed to the real connect().
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "s")
        us = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        us.bind(path)
        us.listen(1)
        code = ("import socket,sys; s=socket.socket(socket.AF_UNIX); "
                "s.connect(sys.argv[1]); print('ok')")
        env = preload_env(so)
        r = subprocess.run([sys.executable, "-c", code, path], env=env,
                           capture_output=True, text=True, timeout=30)
        us.close()
        check("AF_UNIX passthrough", r.returncode == 0 and r.stdout.strip() == "ok",
              r.stdout + r.stderr)

    fake.srv.close()
    if failures:
        sys.exit(f"{failures} test(s) failed")
    print("all tests passed")


if __name__ == "__main__":
    main()
