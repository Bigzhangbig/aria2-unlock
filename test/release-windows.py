"""Run the unpacked one-file release outside the build tree on Windows."""
import functools
import hashlib
import http.server
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

package = Path(sys.argv[1]).resolve()
exe = package / "aria2c.exe"
if os.name != "nt" or list(package.iterdir()) != [exe]:
    sys.exit("expected the single aria2c.exe release artifact on Windows")

# The hosted image also has toolchains on PATH. The shipped EXE must not use them.
windows = Path(os.environ["SystemRoot"])
env = {**os.environ, "PATH": os.pathsep.join(map(str, (windows / "System32", windows)))}
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    version = subprocess.check_output([exe, "--version"], cwd=root, env=env,
                                      text=True, encoding="utf-8", timeout=15)
    if not version.startswith("aria2 version ") or "HTTPS" not in version:
        sys.exit("expected the real aria2 CLI with HTTPS support")
    served = root / "http"
    served.mkdir()
    payload = b"aria2 Windows release smoke\r\n" * 1024
    (served / "sample").write_bytes(payload)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=served)
    with http.server.HTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run([exe, "--no-conf", "--no-netrc=true", "--max-tries=1",
                            "--all-proxy=", "--no-proxy=127.0.0.1", "--dir", root,
                            "--checksum=sha-256=" + hashlib.sha256(payload).hexdigest(),
                            "-o", "result", f"http://127.0.0.1:{server.server_port}/sample"],
                           cwd=root, env=env, check=True, timeout=30)
        finally:
            server.shutdown()
            thread.join()
    if (root / "result").read_bytes() != payload:
        sys.exit("incorrect downloaded bytes")
print("PASS: unpacked Windows CLI, HTTPS feature, loopback content and SHA-256")
