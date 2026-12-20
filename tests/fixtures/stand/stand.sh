#!/bin/sh
# A stand for the tests: `stand.sh up|down <stand> <slot>`, a web server of its own per slot; both are idempotent.
set -eu
dir="${TMPDIR:-/tmp}/stand-$2-$3"

alive() { [ -f "$dir/pid" ] && kill -0 "$(cat "$dir/pid")" 2>/dev/null; }
answers() { python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=1)' "$1" 2>/dev/null; }

case "$1" in
up)
    mkdir -p "$dir"
    if ! alive; then
        rm -f "$dir/port"
        setsid python3 -c 'import functools, http.server, pathlib, sys
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=sys.argv[1])
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
pathlib.Path(sys.argv[1], "port").write_text(str(server.server_address[1]))
server.serve_forever()' "$dir" </dev/null >/dev/null 2>&1 &
        echo $! >"$dir/pid"
    fi
    tries=0
    until [ -s "$dir/port" ]; do
        tries=$((tries + 1))
        [ "$tries" -lt 100 ] && alive || exit 1
        sleep 0.1
    done
    url="http://127.0.0.1:$(cat "$dir/port")/"
    tries=0
    until answers "$url"; do
        tries=$((tries + 1))
        [ "$tries" -lt 100 ] || exit 1
        sleep 0.1
    done
    echo "url=$url"
    ;;
down)
    if alive; then kill "$(cat "$dir/pid")"; fi
    rm -rf "$dir"
    ;;
*)
    exit 2
    ;;
esac
