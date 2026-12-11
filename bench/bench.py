#!/usr/bin/env python3
"""Throughput, CPU and memory of the trojan plugins against built-in trojan.

Starts a trojan-go server (Docker), a local HTTP origin and upload sink, and one
clash-rs per variant, then pushes data through each over SOCKS5 on loopback.

    python3 bench/bench.py --clash /path/to/clash-rs [--size-mib 1024] [--runs 3]

clash-rs must be built with the `plugin` feature. Build the plugins first
(see the README); missing ones are skipped.
"""

import argparse
import http.server
import os
import queue
import shutil
import socket
import socketserver
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TROJAN_GO = "p4gefau1t/trojan-go@sha256:05d55cda063b218aa968086ff91b68c425fa59db1a890391136c56af06374e66"
CHUNK = 1 << 20

VARIANTS = [
    ("built-in trojan", "trojan", None),
    ("Rust plugin", "trojan-rs", ROOT / "rust/target/wasm32-wasip2/release/trojan.wasm"),
    ("Python plugin", "trojan-py", ROOT / "python/target/trojan-py.wasm"),
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 60) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"port {port} did not open")


def socks_connect(proxy: int, port: int) -> socket.socket:
    c = socket.create_connection(("127.0.0.1", proxy))
    c.sendall(b"\x05\x01\x00")
    assert c.recv(2) == b"\x05\x00"
    c.sendall(b"\x05\x01\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack(">H", port))
    reply = c.recv(10)
    assert reply[1] == 0, f"socks connect failed: {reply!r}"
    return c


# Origin: GET /<n> returns n zero bytes, as fast as Python can write them.
class Origin(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        n = int(self.path.strip("/"))
        self.send_response(200)
        self.send_header("Content-Length", str(n))
        self.end_headers()
        buf = bytes(CHUNK)
        while n:
            k = min(n, CHUNK)
            self.wfile.write(buf[:k])
            n -= k

    def log_message(self, *_):
        pass


# Sink: reads until EOF and reports the byte count. Not sent back over the
# connection: trojan-go closes both directions on a half-close.
RECEIVED: "queue.Queue[int]" = queue.Queue()


class Sink(socketserver.BaseRequestHandler):
    def handle(self):
        n = 0
        while data := self.request.recv(CHUNK):
            n += len(data)
        RECEIVED.put(n)


def download(proxy: int, origin: int, size: int) -> float:
    c = socks_connect(proxy, origin)
    t = time.perf_counter()
    c.sendall(f"GET /{size} HTTP/1.0\r\nHost: x\r\n\r\n".encode())
    got = 0
    while data := c.recv(CHUNK):
        got += len(data)
    dt = time.perf_counter() - t
    c.close()
    assert got > size, f"short download: {got}"
    return size / dt


def upload(proxy: int, sink: int, size: int) -> float:
    c = socks_connect(proxy, sink)
    buf = bytes(CHUNK)
    t = time.perf_counter()
    for _ in range(size // CHUNK):
        c.sendall(buf)
    c.shutdown(socket.SHUT_WR)
    got = RECEIVED.get(timeout=60)
    dt = time.perf_counter() - t
    c.close()
    assert got == size, f"sink got {got}, want {size}"
    return size / dt


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def rss_mib(pid: int) -> float:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clash", required=True, help="clash-rs binary built with the plugin feature")
    ap.add_argument("--size-mib", type=int, default=1024)
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    size = args.size_mib * CHUNK

    work = Path(tempfile.mkdtemp(prefix="oxi-bench-"))
    procs: list[subprocess.Popen] = []
    container = f"oxi-bench-{os.getpid()}"
    try:
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=example.org", "-addext", "subjectAltName=DNS:example.org",
             "-keyout", work / "key.pem", "-out", work / "cert.pem"],
            check=True, capture_output=True,
        )
        trojan_port = free_port()
        (work / "server.json").write_text(f"""{{
  "run_type": "server", "local_addr": "127.0.0.1", "local_port": {trojan_port},
  "remote_addr": "127.0.0.1", "remote_port": 1, "disable_http_check": true,
  "password": ["bench"],
  "ssl": {{"cert": "/cert.pem", "key": "/key.pem", "sni": "example.org"}}
}}""")
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", container, "--network", "host",
             "-v", f"{work}/server.json:/etc/trojan-go/config.json:ro",
             "-v", f"{work}/cert.pem:/cert.pem:ro", "-v", f"{work}/key.pem:/key.pem:ro",
             TROJAN_GO],
            check=True, capture_output=True,
        )
        wait_port(trojan_port)

        origin = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Origin)
        sink = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Sink)
        for srv in (origin, sink):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        origin_port, sink_port = origin.server_address[1], sink.server_address[1]

        rows = []
        for label, typ, wasm in VARIANTS:
            if wasm is not None and not wasm.exists():
                print(f"skipping {label}: {wasm} not built", file=sys.stderr)
                continue
            d = work / typ
            d.mkdir()
            port = free_port()
            cfg = [f"mixed-port: {port}", "log-level: error", "ipv6: false"]
            if wasm is not None:
                (d / "plugins").mkdir()
                shutil.copy(wasm, d / "plugins" / wasm.name)
                cfg += ["plugins:", f"  {typ}:", f"    path: plugins/{wasm.name}"]
            cfg += [
                "proxies:", "  - name: p", f"    type: {typ}", "    server: 127.0.0.1",
                f"    port: {trojan_port}", "    password: bench", "    sni: example.org",
                "    skip-cert-verify: true", "rules:", "  - MATCH,p",
            ]
            (d / "config.yaml").write_text("\n".join(cfg) + "\n")
            p = subprocess.Popen([args.clash, "-d", d, "-c", "config.yaml"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            procs.append(p)
            wait_port(port)
            download(port, origin_port, CHUNK)  # starts the plugin instance

            result = {}
            for name, fn, peer in (("down", download, origin_port), ("up", upload, sink_port)):
                speeds, cpus = [], []
                for _ in range(args.runs):
                    c0 = cpu_seconds(p.pid)
                    speeds.append(fn(port, peer, size) / 1e6)
                    cpus.append((cpu_seconds(p.pid) - c0) / args.size_mib * 1024)
                result[name] = (statistics.median(speeds), statistics.median(cpus))
            result["rss"] = rss_mib(p.pid)
            rows.append((label, result))
            p.terminate()
            p.wait()
            print(f"done: {label}", file=sys.stderr)

        print(f"\n{args.runs} runs of {args.size_mib} MiB each, median; CPU is clash-rs CPU time per GiB.\n")
        print("| | Download | Upload | CPU/GiB down | CPU/GiB up | Memory |")
        print("|---|---|---|---|---|---|")
        for label, r in rows:
            print(f"| {label} | {r['down'][0]:.0f} MB/s | {r['up'][0]:.0f} MB/s | "
                  f"{r['down'][1]:.2f} s | {r['up'][1]:.2f} s | {r['rss']:.0f} MiB |")
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
