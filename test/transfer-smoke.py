#!/usr/bin/env python3
"""Offline CLI/Range checks. Run the service tests only in a network-less container."""

import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Distinct bytes at every resume boundary; repeated 256-byte ramps hide shifted data.
PAYLOAD = hashlib.shake_256(b"aria2-unlock HTTP fixture v2").digest(2 * 1024**2 + 8)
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
        self.stream(start, end)

    def stream(self, start, end):
        try:
            for offset in range(start, end + 1, 16384):
                self.wfile.write(PAYLOAD[offset:min(offset + 16384, end + 1)])
                time.sleep(0.002)  # allow the client to request a second range
        except (BrokenPipeError, ConnectionResetError):
            pass  # a second request can take over the tail of the first one


def run(*args, wanted=0):
    p = subprocess.run(args, check=False, timeout=25, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env={**os.environ, "LC_ALL": "C"})
    if p.returncode != wanted:
        raise AssertionError(f"{args[0]} exited {p.returncode}, expected {wanted}: {p.stdout}")
    return p.stdout


def transfer(binary, directory):
    for option, default in (("enable-rpc", "false"), ("rpc-listen-all", "false"),
                            ("rpc-allow-origin-all", "false"), ("max-tries", "5")):
        help_text = run(binary, "--no-conf", f"--help={option}")
        assert f"Default: {default}" in help_text, option

    # These two counts are consumed via Option::getAsInt (signed 32-bit).
    for invalid in ("-x0", "-k512", "--piece-length=512", "-x2147483648", "-s2147483648"):
        run(binary, "--no-conf", invalid, "--version", wanted=28)
    print("PASS RPC off by default, bounded retries, invalid split values rejected")

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        server.ranges = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/fixture"
            base = [binary, "--no-conf", "--no-netrc=true", "--no-proxy=127.0.0.1",
                    "--all-proxy=", "--max-tries=1", "--summary-interval=0", f"--dir={directory}"]
            run(*base, "--check-integrity=true",
                "--max-connection-per-server=32", "--split=4", "--min-split-size=1K",
                "--piece-length=1K", f"--checksum=sha-256={DIGEST}", "--out=out.bin", url)
            data = (directory / "out.bin").read_bytes()
            assert len(data) == len(PAYLOAD) and hashlib.sha256(data).hexdigest() == DIGEST
            assert any(start > 0 for start, _ in server.ranges), "no nonzero HTTP 206 range"
            print(f"PASS HTTP 206 ranges={len(server.ranges)} bytes={len(data)} sha256={DIGEST}")

            offset = 512 * 1024
            part = directory / "resume.bin"
            part.write_bytes(PAYLOAD[:offset])
            server.ranges.clear()
            run(*base, "--continue=true", "--split=1", "--piece-length=64K",
                "--auto-file-renaming=false", "--out=resume.bin", url)
            assert server.ranges and server.ranges[0][0] == offset, "restarted instead of resuming"
            assert hashlib.sha256(part.read_bytes()).hexdigest() == DIGEST
            print(f"PASS resumed at offset={offset} sha256={DIGEST}")
        finally:
            server.shutdown()
            thread.join()


def query(token, method="aria2.getVersion", params=(), *, port=6800):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    request = {"jsonrpc": "2.0", "id": 1, "method": method,
               "params": ([f"token:{token}"] if token else []) + list(params)}
    try:
        connection.request("POST", "/jsonrpc", json.dumps(request),
                           {"Content-Type": "application/json", "Origin": "https://invalid.test"})
        response = connection.getresponse()
        assert response.getheader("Access-Control-Allow-Origin") != "*"
        return json.loads(response.read())
    finally:
        connection.close()


def serve_isolated():
    """Serve the Python-free final image over a shared, loopback-only namespace."""
    assert os.listdir("/sys/class/net") == ["lo"]
    lock = threading.Lock()
    ready = threading.Event()
    active = 0

    class Probe(Fixture):
        def do_GET(self):
            self.stage = self.path
            if self.stage in ("/split", "/resume", "/rpc"):
                self.path = "/fixture"
            super().do_GET()

        def stream(self, start, end):
            nonlocal active
            if self.stage == "/resume" and "Range" not in self.headers:
                # aria2 may probe the file size with an ordinary GET first. Give
                # it metadata, but never send a byte from the existing prefix.
                self.connection.settimeout(3)
                try:
                    self.connection.recv(1)
                except (TimeoutError, ConnectionResetError):
                    pass
                return
            with lock:
                active += 1
                established = 0
                if self.stage == "/split" and active > 16 and not ready.is_set():
                    # Count established sockets, not cumulative requests or lingering threads.
                    local = f"0100007F:{self.server.server_port:04X}"
                    rows = Path("/proc/net/tcp").read_text().splitlines()[1:]
                    established = sum(1 for row in rows if row.split()[1] == local
                                      and row.split()[3] == "01")
                    if established >= 24:
                        ready.set()
                print(self.stage, start, end, established, flush=True)
            try:
                # Keep responses open until concurrent streams can be observed.
                if self.stage == "/split":
                    ready.wait(4)
                super().stream(start, end)
            finally:
                with lock:
                    active -= 1

    class Server(ThreadingHTTPServer):
        request_queue_size = 64

    with Server(("127.0.0.1", 18080), Probe) as server:
        server.ranges = []
        print("ready", flush=True)
        server.serve_forever()


def rpc_download():
    """Only synthetic credentials and a synthetic file, never an external URL."""
    assert os.listdir("/sys/class/net") == ["lo"]
    token = sys.stdin.readline().strip()
    assert re.fullmatch("[0-9a-f]{64}", token)
    for _ in range(60):
        try:
            assert "version" in query(token)["result"]
            break
        except ConnectionRefusedError:
            time.sleep(0.1)
    else:
        raise AssertionError("final RPC did not start")
    uri = ["http://127.0.0.1:18080/rpc"]
    for bad in (None, secrets.token_hex(32)):
        reply = query(bad, "aria2.addUri", [uri, {"out": "denied.bin"}])
        assert "error" in reply, "bad credentials accepted"
    stat = query(token, "aria2.getGlobalStat")["result"]
    assert all(stat[k] == "0" for k in ("numActive", "numWaiting", "numStoppedTotal"))
    opts = {"out": "rpc.bin", "split": "1", "checksum": "sha-256=" + DIGEST}
    gid = query(token, "aria2.addUri", [uri, opts])["result"]
    for _ in range(150):
        result = query(token, "aria2.tellStatus", [gid, ["status", "completedLength"]])["result"]
        if result["status"] == "complete":
            assert int(result["completedLength"]) == len(PAYLOAD)
            return
        assert result["status"] in ("waiting", "active"), result
        time.sleep(0.1)
    raise AssertionError("RPC download did not finish")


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


def compose_service(image):
    """Exercise the final (Python-free) image on a disposable CI runner."""
    assert os.getuid() != 0, "run as a regular user"
    assert re.fullmatch(r"aria2-unlock-smoke:[a-zA-Z0-9_.-]+", image)
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        (root / "downloads").mkdir()
        (root / "compose.yaml").write_bytes(Path("compose.yaml").read_bytes())
        override = {"services": {"aria2": {"image": image, "restart": "no"}}}
        (root / "test.json").write_text(json.dumps(override))
        token = secrets.token_hex(32)
        secret = root / ".aria2-rpc-secret"
        secret.write_text(token + "\n")
        secret.chmod(0o600)
        env = {**os.environ, "ARIA2_UID": str(os.getuid()), "ARIA2_GID": str(os.getgid())}

        def compose(*args):
            return subprocess.check_output([*command, *args], cwd=root, env=env,
                                           text=True, timeout=50)

        command = ["docker", "compose", "-p", "aria2-smoke-" + secrets.token_hex(6),
                   "-f", "compose.yaml", "-f", "test.json", "--profile", "rpc"]
        # Validate the documented default without connecting to an existing local service.
        env["ARIA2_RPC_PORT"] = ""
        original = json.loads(compose("config", "--format", "json"))["services"]["aria2"]
        default, = original["ports"]
        assert default["host_ip"] == "127.0.0.1" and int(default["published"]) == 6800
        env["ARIA2_RPC_PORT"] = "0"  # let Docker reserve a free host port atomically
        config = json.loads(compose("config", "--format", "json"))["services"]["aria2"]
        port, = config["ports"]
        assert port["host_ip"] == "127.0.0.1" and int(port["target"]) == 6800
        assert int(port.get("published", "0")) == 0
        assert config["read_only"] and "ALL" in config["cap_drop"]
        assert config["user"] == f"{os.getuid()}:{os.getgid()}"
        try:
            compose("up", "-d", "--no-build", "--pull", "never")
            host, published = compose("port", "aria2", "6800").strip().rsplit(":", 1)
            assert host == "127.0.0.1" and 1024 <= int(published) <= 65535
            assert int(published) != 6800
            compose("exec", "-T", "aria2", "sh", "-ec", "test -w /downloads; test ! -w /usr")
            for _ in range(50):
                try:
                    assert "version" in query(token, port=int(published))["result"]
                    break
                except (ConnectionError, http.client.RemoteDisconnected):
                    time.sleep(0.1)
            else:
                raise AssertionError("Compose RPC did not start")
            assert "error" in query(None, port=int(published))
            print("PASS Compose: final image, localhost-only RPC, authentication, writable volume")
        finally:
            compose("down", "--timeout", "15")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", action="store_true")
    parser.add_argument("--serve-isolated", action="store_true")
    parser.add_argument("--rpc-download", action="store_true")
    parser.add_argument("--binary", default="./src/aria2c")
    parser.add_argument("--compose-image")
    args = parser.parse_args()
    if args.serve_isolated:
        return serve_isolated()
    if args.rpc_download:
        return rpc_download()
    if args.compose_image:
        compose_service(args.compose_image)
        return
    with tempfile.TemporaryDirectory(dir="/downloads" if args.container else None) as tmp:
        transfer(ENTRY if args.container else args.binary, Path(tmp))
    if args.container:
        service()


if __name__ == "__main__":
    main()
