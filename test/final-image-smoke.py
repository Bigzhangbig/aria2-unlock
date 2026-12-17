#!/usr/bin/env python3
"""Run the final image against loopback; check real files from the host side."""

import hashlib
import os
import re
import runpy
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

fixture = runpy.run_path(str(Path(__file__).with_name("transfer-smoke.py")))
PAYLOAD, DIGEST = fixture["PAYLOAD"], fixture["DIGEST"]
BASE = ["docker", "run", "--pull", "never", "--read-only", "--cap-drop", "ALL",
        "--security-opt=no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,mode=1777"]
URL = "http://127.0.0.1:18080"


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


@contextmanager
def container(*args):
    # Capture only IDs of containers that this test created.
    cid = output(*BASE, "-d", *args)
    assert re.fullmatch("[0-9a-f]{64}", cid)
    try:
        yield cid
    finally:
        subprocess.run(["docker", "rm", "-f", cid], stdout=subprocess.DEVNULL,
                       check=True, timeout=20)


def verify(path):
    assert path.is_file() and not path.is_symlink()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == DIGEST
    assert path.stat().st_uid == os.getuid()
    with path.open("ab") as stream:
        stream.write(b"host-write")
    path.rename(path.with_suffix(".checked")).unlink()


def check(image, runner, root):
    downloads = root / "downloads"
    downloads.mkdir()
    with container("--network", "none", "--entrypoint", "python3", runner,
                   "/opt/transfer-smoke.py", "--serve-isolated") as server:
        for _ in range(50):
            if output("docker", "logs", server) == "ready":
                break
            time.sleep(0.1)
        else:
            raise AssertionError("isolated fixture did not start")
        user = f"{os.getuid()}:{os.getgid()}"
        options = ["--network", f"container:{server}", "--user", user, "--mount",
                   f"type=bind,src={downloads},dst=/downloads"]
        cli = [*BASE, "--rm", *options, image, "--no-conf", "--no-netrc=true",
               "--no-proxy=127.0.0.1", "--all-proxy=", "--max-tries=1",
               "--auto-file-renaming=false", "--summary-interval=0", "--timeout=8",
               "--connect-timeout=5"]

        output(*cli, "-x32", "-s32", "-k1K", "--piece-length=1K",
               "--checksum=sha-256=" + DIGEST, "-o", "split.bin", URL + "/split")
        verify(downloads / "split.bin")
        split = [line.split() for line in output("docker", "logs", server).splitlines()
                 if line.startswith("/split ")]
        peak = max(int(row[3]) for row in split)
        assert peak > 16 and any(int(row[1]) > 0 for row in split), split
        print(f"PASS final CLI: host user={user} concurrent established connections={peak} sha256={DIGEST}")

        resume = downloads / "resume.bin"
        offset = 512 * 1024
        resume.write_bytes(PAYLOAD[:offset])
        output(*cli, "-c", "-s1", "--piece-length=64K", "-o", resume.name, URL + "/resume")
        verify(resume)
        starts = [int(line.split()[1]) for line in output("docker", "logs", server).splitlines()
                  if line.startswith("/resume ")]
        assert starts == [offset], starts
        print(f"PASS final resume: offset={offset} bytes={len(PAYLOAD)} sha256={DIGEST}")

        secret = root / "secret"
        token = secrets.token_hex(32) + "\n"
        with secret.open("x") as handle:
            secret.chmod(0o600)
            handle.write(token)
        with container(*options, "--mount", f"type=bind,src={secret},dst=/run/secrets/aria2_rpc,readonly",
                       image, "rpc") as daemon:
            assert output("docker", "exec", daemon, "id", "-u") == str(os.getuid())
            assert output("docker", "exec", daemon, "id", "-g") == str(os.getgid())
            subprocess.run(["docker", "exec", "-i", server, "python3", "/opt/transfer-smoke.py",
                            "--rpc-download"], input=token, text=True, check=True, timeout=35)
        assert list(downloads.iterdir()) == [downloads / "rpc.bin"]
        verify(downloads / "rpc.bin")
        print("PASS final RPC: bad/missing tokens created no job; authenticated addUri verified")


def main(image, runner):
    if not __debug__ or os.getuid() == 0:
        raise SystemExit("requires a regular host user and enabled Python assertions")
    assert re.fullmatch("aria2-unlock-smoke:[a-zA-Z0-9_.-]+", image)
    assert re.fullmatch("aria2-unlock-harness:[a-zA-Z0-9_.-]+", runner)
    with tempfile.TemporaryDirectory() as root:
        check(image, runner, Path(root).resolve())


if __name__ == "__main__":
    main(*sys.argv[1:])
