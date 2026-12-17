#!/bin/sh
# Default: no published ports. CI may explicitly request a localhost Compose check.
set -eu
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
suffix=$(basename "$scratch")
tag="aria2-unlock-smoke:$suffix"
runner="aria2-unlock-harness:$suffix"
cleanup() {
    rmdir "$scratch" || :
    docker image rm "$runner" "$tag" >/dev/null 2>&1 || :
}
trap cleanup EXIT
docker build --target final -t "$tag" .
docker build --target smoke -t "$runner" .
[ "$(docker image inspect --format '{{.Config.User}}' "$tag")" = 10001:10001 ]
docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt=no-new-privileges "$tag" --version
docker run --rm --network none --read-only --cap-drop ALL \
    --security-opt=no-new-privileges \
    --tmpfs /tmp:rw,nosuid,nodev,noexec,mode=1777 \
    --tmpfs /run/secrets:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001 \
    --tmpfs /downloads:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001 \
    "$runner"
python3 test/final-image-smoke.py "$tag" "$runner"
echo "PASS Docker: non-root runtime, isolated HTTP, opt-in RPC"
if [ "${1:-}" = "--compose-localhost" ]; then
    python3 test/transfer-smoke.py --compose-image "$tag"
fi
