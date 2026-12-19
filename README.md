# **Toralizer**

[![CI](https://github.com/kleinpanic/toralizer/actions/workflows/ci.yml/badge.svg)](https://github.com/kleinpanic/toralizer/actions/workflows/ci.yml)

A **LD_PRELOAD-based** library that routes an application's outbound connections through the [Tor](https://www.torproject.org/) network using **SOCKS5**.

**Table of Contents**
1. [Introduction](#introduction)
2. [How It Works](#how-it-works)
3. [What Is SOCKS5?](#what-is-socks5)
4. [Building](#building)
5. [Installation](#installation)
6. [Usage](#usage)
7. [Limitations](#limitations)
8. [Security & Privacy Considerations](#security--privacy-considerations)
9. [Troubleshooting](#troubleshooting)
10. [Development & Testing](#development--testing)
11. [License](#license)
12. [Disclaimer](#disclaimer)
13. [References & Further Reading](#references--further-reading)

---

## Introduction

**Toralizer** **“torifies”** a program by intercepting its `connect()` calls at runtime and sending them through Tor's SOCKS5 proxy at **`127.0.0.1:9050`**.

**Why use Toralizer?**

- You don’t have to modify the source code of the application you want to tunnel through Tor.
- You can wrap dynamically-linked programs such as `curl` or `wget` and push their TCP connections through Tor.
- It’s a small **script + `.so` library** with no dependencies beyond libc.

---

## How It Works

1. **LD_PRELOAD**:
   `toralize.sh` sets `LD_PRELOAD` to `toralizer.so`, so the dynamic loader resolves the program's `connect()` to ours before libc's. The real `connect()` is looked up with `dlsym(RTLD_NEXT, "connect")`.

2. **Intercepting `connect()`** (`src/toralize.c`):
   - Calls for any address family other than `AF_INET`/`AF_INET6` (e.g. Unix sockets) go straight to the real `connect()`.
   - Connections to the proxy itself (`127.0.0.1:9050` or `[::1]:9050`) also go straight through, so the library doesn't hook its own proxy connection.
   - Everything else: the library opens a **new IPv4 TCP socket** to `127.0.0.1:9050`, does a **SOCKS5 handshake** (no authentication) asking Tor to `CONNECT` to the original IP and port, then `dup2()`s the proxy socket onto the application's file descriptor. The application keeps using its fd, but the bytes now flow through Tor.
   - On success it prints `[toralizer] Connected to Tor proxy at 127.0.0.1:9050.` and `[toralizer] SOCKS5 CONNECT success.` to stderr. On failure `connect()` returns `-1` and an error is printed to stderr.

3. **Result**:
   The program's TCP connections go **through Tor**. DNS lookups do not (see [DNS Leakage](#dns-leakage)).

---

## What Is SOCKS5?

**SOCKS5** ([RFC 1928](https://datatracker.ietf.org/doc/html/rfc1928)) is the proxy protocol Tor exposes locally:
1. **Greeting**: the client lists the auth methods it supports (Toralizer offers only “no auth”, `0x00`).
2. **Server response**: the server picks one.
3. **Connect request**: the client asks for a connection to an address + port. Toralizer sends the target as a raw IPv4 (`ATYP=0x01`) or IPv6 (`ATYP=0x04`) address, never as a hostname.
4. **Server reply**: success (`REP=0x00`) or an error code.

SOCKS5 adds no encryption of its own; the anonymity comes from the **Tor network**.

---

## Building

Requires `gcc`, `make` and the libc headers (`build-essential` on Debian/Ubuntu).

```bash
make
```

This produces `build/toralizer.so`. The wrapper script `build/toralize.sh` is part of the repo and sits next to it. `make clean` removes the objects and the `.so` and leaves the script.

---

## Installation

You need **Tor running locally** with its SOCKS port on `127.0.0.1:9050` (the default for the `tor` service).

### Local (no system changes)

Run straight from the build directory; `toralize.sh` loads the `toralizer.so` sitting next to it:

```bash
./build/toralize.sh curl https://check.torproject.org/api/ip
```

### With `make install`

```bash
sudo make install            # PREFIX defaults to /usr/local
sudo make uninstall
```

`make install` puts:
- the wrapper at `$(PREFIX)/bin/toralize`
- `toralizer.so` at `$(PREFIX)/bin/toralizer.so` (where the wrapper looks for it) and `$(PREFIX)/lib/toralizer/toralizer.so`

`PREFIX` and `DESTDIR` can be overridden, e.g. `make install PREFIX=$HOME/.local`.

### With the script's `--install`

```bash
cd build
sudo ./toralize.sh --install    # answer G to install globally, L (default) to do nothing
sudo ./toralize.sh --uninstall
```

`--install` must be run from the directory that holds `toralizer.so`. Choosing `G`:
- copies `toralizer.so` to `/usr/local/share/toralizer/`
- writes a small `/usr/local/bin/toralize` that sets `LD_PRELOAD` to that copy and `exec`s your command

`--uninstall` removes `/usr/local/bin/toralize` and `/usr/local/share/toralizer/`.

Both methods write `/usr/local/bin/toralize`, so pick one.

---

## Usage

```bash
toralize curl https://check.torproject.org/api/ip              # after installing
./build/toralize.sh curl https://check.torproject.org/api/ip   # local
```

If `"IsTor":true` comes back, the connection went through Tor.

More examples:

```bash
./build/toralize.sh wget https://example.com/somefile.zip
./build/toralize.sh ssh user@203.0.113.10
```

You can also skip the script:

```bash
LD_PRELOAD=$PWD/build/toralizer.so curl https://check.torproject.org/api/ip
```

### Flags (`toralize.sh`)

| Flag | Effect |
|---|---|
| *(none)* | Prints help |
| `--help` | Prints help |
| `--version` | Prints `toralize version 1.0.0` |
| `--install` | Interactive global install (needs root), see above |
| `--uninstall` | Removes the global install (needs root) |
| `COMMAND [ARGS...]` | Runs `COMMAND` with `LD_PRELOAD` set |

---

## Limitations

- **TCP only.** Every `AF_INET`/`AF_INET6` `connect()` is sent to Tor as a TCP `CONNECT`, whatever the socket type. A UDP socket that calls `connect()` will fail or be swapped for a TCP stream; Tor doesn't carry UDP.
- **Local and LAN addresses go to Tor too.** Only the proxy address itself is exempt, so connecting to `localhost` or LAN services from a wrapped program goes through Tor and usually fails.
- **The proxy address is fixed** at compile time: `TOR_PROXY_IP` / `TOR_PROXY_PORT` in `src/toralize.c`. There's no environment variable or config file.
- **Blocking handshake.** The SOCKS5 handshake runs synchronously with no timeout, even if the application's socket was non-blocking. Because `dup2()` replaces the application's socket with the proxy socket, flags and socket options the application set before `connect()` (e.g. `O_NONBLOCK`) don't carry over.
- **Only `connect()` is hooked.** `sendto()` without `connect()`, statically-linked binaries, setuid binaries (which ignore `LD_PRELOAD`), and programs with their own network stack bypass Toralizer.
- **Wrapper exit status.** `toralize.sh` currently exits `0` even when the wrapped command fails.

---

## Security & Privacy Considerations

1. **DNS Leakage**
   Programs resolve hostnames (e.g. with `getaddrinfo()`) **before** calling `connect()`, and libc's resolver isn't hooked. Lookups go to your system resolver **outside** Tor, which can reveal what you're visiting. See [DNS Leakage](#dns-leakage).

2. **Not a sandbox**
   Anything that doesn't go through the hooked `connect()` (see [Limitations](#limitations)) leaves your machine directly.

3. **Tor must be running**
   If nothing listens on `127.0.0.1:9050`, `connect()` fails; Toralizer never falls back to a direct connection.

### DNS Leakage

By the time Toralizer sees `connect()`, the hostname has already been resolved locally. Fixing this would mean hooking `getaddrinfo()` (or similar) and sending hostnames to Tor with SOCKS5 `ATYP=0x03` so Tor resolves them. Toralizer doesn't do that today. If you need DNS through Tor, point your system resolver at Tor's `DNSPort` or use a tool that does remote resolution (e.g. `torsocks`, or `curl --socks5-hostname`).

### IPv6

IPv6 targets are sent to Tor with `ATYP=0x04`; the connection to the proxy itself is always IPv4. Many Tor exits don't support IPv6, so IPv6-only destinations may fail.

---

## Troubleshooting

- **`connect(tor-proxy): Connection refused`**
  Tor isn't running or isn't listening on `127.0.0.1:9050`. Start it (`sudo systemctl start tor`) and check `SocksPort` in your `torrc`.

- **`SOCKS5 CONNECT failed, REP=0xXX`**
  Tor accepted the handshake but couldn't reach the target. Common causes: the target is a private/local address, an exit policy blocks the port, or the host is unreachable.

- **Name resolution fails or looks wrong**
  DNS isn't routed through Tor; see [DNS Leakage](#dns-leakage).

- **Permission denied on install**
  `make install` into `/usr/local` and `toralize.sh --install`/`--uninstall` need root.

---

## Development & Testing

Layout:
- `src/toralize.c`: the library (the only C source)
- `build/toralize.sh`: the wrapper script
- `tests/test_socks5.py`: offline tests

Targets:

```bash
make                          # build build/toralizer.so
make EXTRA_CFLAGS=-Werror     # what CI uses
make check                    # check the .so exports connect, then run the tests
make check-asan               # same tests against an AddressSanitizer build
```

The tests don't need Tor. They start a fake SOCKS5 server on `127.0.0.1:9050`, run small Python clients with the library preloaded, and check the exact request bytes (IPv4 and IPv6), data passing through the proxy, the longest legal SOCKS5 reply, a refused `CONNECT`, and that Unix sockets bypass the hook. Port 9050 must be free, so stop a local Tor before running them. They need `python3` and `nm` (binutils).

CI (GitHub Actions, `ubuntu-latest`) runs the `-Werror` build, `make check` and `make check-asan` on every push to `main` and every pull request.

---

## License

MIT. See [LICENSE](LICENSE).

---

## Disclaimer

1. **Legal Compliance**: The Tor network and usage of anonymizing software may be regulated or restricted in certain jurisdictions. Ensure you comply with local laws and regulations.
2. **Not Bulletproof**: Simply routing traffic through Tor does **not** guarantee anonymity. DNS leaks, traffic that bypasses the hook, fingerprinting, or application-level data (e.g., cookies) can still deanonymize you.
3. **Use at Your Own Risk**: I am not liable for any misuse or damages arising from its usage.

---

## References & Further Reading

- [Tor Project – Official Documentation](https://support.torproject.org)
- [SOCKS5 RFC 1928](https://datatracker.ietf.org/doc/html/rfc1928)
- [ld.so(8) – LD_PRELOAD](https://man7.org/linux/man-pages/man8/ld.so.8.html)

**Happy Torifying!**
