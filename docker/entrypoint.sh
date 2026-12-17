#!/bin/sh
set -eu

if [ "${1:-}" != rpc ]; then
    exec /usr/local/bin/aria2c "$@"
fi

# Opt-in service only. Reject CLI overrides and never put the secret in argv.
die() {
    printf '%s\n' "$1" >&2
    exit 64
}

[ "$#" -eq 1 ] || die 'rpc takes no extra arguments'
secret=/run/secrets/aria2_rpc
[ -f "$secret" ] && [ -r "$secret" ] || die 'rpc requires a readable /run/secrets/aria2_rpc'
invalid='rpc secret must be exactly 64 hex digits (openssl rand -hex 32)'
case "$(wc -c < "$secret")" in
    64|65) ;;
    *) die "$invalid" ;;
esac
token=
IFS= read -r token < "$secret" || :
case "$token" in
    *[!a-fA-F0-9]*) die "$invalid" ;;
esac
[ "${#token}" -eq 64 ] || die "$invalid"
[ -w /downloads ] || die '/downloads is not writable by the container user'

umask 077
config=$(mktemp /tmp/aria2-rpc.XXXXXXXX)
printf 'rpc-secret=%s\n' "$token" > "$config"
unset token
exec /usr/local/bin/aria2c --conf-path="$config" --dir=/downloads \
    --enable-rpc=true --rpc-listen-all=true --rpc-allow-origin-all=false \
    --rpc-listen-port=6800 --disable-ipv6=true
