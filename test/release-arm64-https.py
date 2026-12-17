"""Verify the release executable on its native Ubuntu 24.04 ARM64 runner."""
import functools
import http.server
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

binary = Path(sys.argv[1]).resolve()
env = {**os.environ, "LC_ALL": "C"}
header = subprocess.check_output(["readelf", "-h", binary], env=env, text=True)
if not re.search(r"Machine:\s+AArch64\b", header):
    sys.exit("expected an AArch64 ELF executable")
info = subprocess.check_output(["readelf", "--version-info", binary], env=env, text=True)
versions = [tuple(map(int, v.split("."))) for v in re.findall(r"\bGLIBC_(\d+\.\d+(?:\.\d+)?)\b", info)]
if versions and max(versions) > (2, 39):
    sys.exit(f"requires newer glibc than Ubuntu 24.04: {max(versions)}")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-days", "1", "-subj", "/CN=localhost", "-addext",
                    "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert],
                   stderr=subprocess.DEVNULL, check=True)
    serve = root / "served"
    serve.mkdir()
    (serve / "sample").write_bytes(b"aria2-arm64-release\n")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=serve)
    with http.server.HTTPServer(("127.0.0.1", 0), handler) as server:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run([binary, "--no-conf", "--no-netrc=true", "--all-proxy=",
                            "--no-proxy=127.0.0.1", "--check-certificate=true",
                            f"--ca-certificate={cert}", "--max-tries=1", "--dir", root,
                            "-o", "result", f"https://127.0.0.1:{server.server_port}/sample"],
                           check=True, timeout=15)
        finally:
            server.shutdown()
            thread.join()
    if (root / "result").read_bytes() != (serve / "sample").read_bytes():
        sys.exit("HTTPS content mismatch")
print("PASS: native AArch64 ELF, glibc <= 2.39, verified TLS loopback transfer")
