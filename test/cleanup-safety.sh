#!/usr/bin/env bash
# Isolated cleanup checks: no RPC or uploader is started.
set -eu
here="$(cd "$(dirname "$0")"/.. && pwd -P)"
sandbox="$(mktemp -d)"
sandbox="$(cd "$sandbox" && pwd -P)"
trap 'find "$sandbox" -depth -delete' EXIT
source "$here/scripts/core" dummy 1 "$sandbox/file"
ARIA2_DOWNLOAD_DIR="$sandbox/downloads"
DOWNLOAD_DIR="$ARIA2_DOWNLOAD_DIR"
outside="$sandbox/downloads-other"
mkdir -p "$outside" "$DOWNLOAD_DIR/task with spaces" "$DOWNLOAD_DIR/spare"
TASK_PATH="$DOWNLOAD_DIR/task with spaces"
FILE_PATH="$TASK_PATH/file"
DELETE_EMPTY_DIR=true
DELETE_EMPTY_DIR
[[ ! -e "$TASK_PATH" && -d "$DOWNLOAD_DIR/spare" && -d "$DOWNLOAD_DIR" ]]
mkdir -p "$TASK_PATH"
touch "$FILE_PATH"
DELETE_EMPTY_DIR
[[ -f "$FILE_PATH" ]]
ln -s "$outside" "$DOWNLOAD_DIR/link"
touch "$outside/keep" "$outside/keep.aria2"
for candidate in "$DOWNLOAD_DIR" "$outside/keep" "$DOWNLOAD_DIR/../downloads-other/keep" \
                 "$DOWNLOAD_DIR/link/keep" "$DOWNLOAD_DIR/./file" / ""; do
    if SAFE_DOWNLOAD_PATH "$candidate"; then
        echo "FAIL: unsafe candidate accepted" >&2
        exit 1
    fi
done
SAFE_DOWNLOAD_PATH "$FILE_PATH"
DELETE_PARTIAL_FILE "$outside/keep"
[[ -f "$outside/keep" && -f "$outside/keep.aria2" ]]
touch "$TASK_PATH.aria2"
DELETE_PARTIAL_FILE "$TASK_PATH"
[[ -f "$FILE_PATH" && -f "$TASK_PATH.aria2" ]]
DELETE_PARTIAL_FILE "$FILE_PATH"
[[ -f "$FILE_PATH" ]]
touch "$FILE_PATH.aria2"
DELETE_PARTIAL_FILE "$FILE_PATH"
[[ ! -e "$FILE_PATH" && ! -e "$FILE_PATH.aria2" ]]
TASK_PATH="$DOWNLOAD_DIR/spare"
FILE_PATH="$outside/keep"
DELETE_EMPTY_DIR
[[ -d "$TASK_PATH" ]]
DELETE_EMPTY_DIR=false
FILE_PATH="$TASK_PATH/file"
DELETE_EMPTY_DIR
[[ -d "$TASK_PATH" ]]
echo "PASS: task-only cleanup, boundaries, links, metadata and defaults"
