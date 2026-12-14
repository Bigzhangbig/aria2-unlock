#!/usr/bin/env python3
"""Offline CLI/Range checks. Run the service tests only in a network-less container."""

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PAYLOAD = bytes(range(256)) * 8192 + b"odd-tail"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
ENTRY = "/usr/local/bin/aria2-entrypoint"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != "/fixture":
            self.send_error(404)
            return
        start, end = 0, len(PAYLOAD) - 1
        partial = "Range" in self.headers
        if partial:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers["Range"])
            if not match:
                self.send_error(416)
                return
            start = int(match[1])
            end = min(int(match[2] or end), end)
            if not 0 <= start <= end:
                self.send_error(416)
                return
            self.server.ranges.append((start, end))
        self.send_response(206 if partial else 200)
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD)}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            for offset in range(start, end + 1, 16384):
                self.wfile.write(PAYLOAD[offset:min(offset + 16384, end + 1)])
                time.sleep(0.002)  # allow the client to request a second range
        except (BrokenPipeError, ConnectionResetError):
            pass  # a second request can take over the tail of the first one


def run(*args, wanted=0):
    p = subprocess.run(args, timeout=25, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env={**os.environ, "LC_ALL": "C"})
    if p.returncode != wanted:
        raise AssertionError(f"{args[0]} exited {p.returncode}, expected {wanted}: {p.stdout}")
    return p.stdout


def transfer(binary, directory):
    for option, default in (("enable-rpc", "false"), ("rpc-listen-all", "false"),
                            ("rpc-allow-origin-all", "false"), ("max-tries", "5")):
        help_text = run(binary, "--no-conf", f"--help={option}")
        assert f"Default: {default}" in help_text, option

    for invalid in ("-x0", "-k512", "--piece-length=512"):
        run(binary, "--no-conf", invalid, "--version", wanted=28)
    print("PASS RPC off by default, bounded retries, invalid split values rejected")

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        server.ranges = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(binary, "--no-conf", "--all-proxy=", "--check-integrity=true",
                "--max-connection-per-server=32", "--split=4", "--min-split-size=1K",
                "--piece-length=1K", "--max-tries=1", "--summary-interval=0",
                f"--checksum=sha-256={DIGEST}", f"--dir={directory}", "--out=out.bin",
                f"http://127.0.0.1:{server.server_port}/fixture")
        finally:
            server.shutdown()
            thread.join()
        data = (directory / "out.bin").read_bytes()
        assert len(data) == len(PAYLOAD) and hashlib.sha256(data).hexdigest() == DIGEST
        assert any(start > 0 for start, _ in server.ranges), "no nonzero HTTP 206 range"
        print(f"PASS HTTP 206 ranges={len(server.ranges)} bytes={len(data)} sha256={DIGEST}")


def query(token):
    connection = http.client.HTTPConnection("127.0.0.1", 6800, timeout=5)
    request = {"jsonrpc": "2.0", "id": 1, "method": "aria2.getVersion",
               "params": [f"token:{token}"] if token else []}
    try:
        connection.request("POST", "/jsonrpc", json.dumps(request),
                           {"Content-Type": "application/json", "Origin": "https://invalid.test"})
        response = connection.getresponse()
        assert response.getheader("Access-Control-Allow-Origin") != "*"
        return json.loads(response.read())
    finally:
        connection.close()


def service():
    assert os.getuid() == 10001, "run the smoke image as its default non-root user"
    assert os.listdir("/sys/class/net") == ["lo"], "run the smoke image with --network none"
    secret = Path("/run/secrets/aria2_rpc")
    assert not secret.exists(), "do not mount live credentials in the test image"
    run(ENTRY, "rpc", wanted=64)
    for value in ("weak", "Z" * 64, "a" * 64 + "\nenable-rpc=false\n"):
        secret.write_text(value)
        run(ENTRY, "rpc", wanted=64)
    token = secrets.token_hex(32)
    secret.write_text(token + "\n")
    run(ENTRY, "rpc", "--rpc-allow-origin-all", wanted=64)
    with subprocess.Popen([ENTRY, "rpc"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            for _ in range(50):
                if proc.poll() is not None:
                    raise AssertionError("RPC exited before becoming ready")
                try:
                    assert "version" in query(token)["result"]
                    break
                except ConnectionRefusedError:
                    time.sleep(0.1)
            else:
                raise AssertionError("RPC did not become ready")
            assert "error" in query(None)
            assert "error" in query(secrets.token_hex(32))
            assert token.encode() not in Path(f"/proc/{proc.pid}/cmdline").read_bytes()
        finally:
            proc.terminate()
            proc.wait(timeout=15)
    print("PASS RPC auth, no wildcard CORS, secret not in argv, invalid inputs rejected")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", action="store_true")
    parser.add_argument("--binary", default="./src/aria2c")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir="/downloads" if args.container else None) as tmp:
        transfer(ENTRY if args.container else args.binary, Path(tmp))
    if args.container:
        service()


if __name__ == "__main__":
    main()
