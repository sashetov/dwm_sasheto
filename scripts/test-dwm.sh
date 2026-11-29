#!/bin/sh
set -eu

version=6.8
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
bin=$root/build/dwm-$version/dwm

if [ ! -x "$bin" ]; then
	"$root/scripts/build-dwm.sh" >/dev/null
fi

out=$("$bin" -v 2>&1 || true)
[ "$out" = "dwm-$version" ] || {
	echo "test-dwm: unexpected version output: $out" >&2
	exit 1
}
echo "ok: version $out"

if command -v desktop-file-validate >/dev/null 2>&1; then
	report=$(desktop-file-validate "$root/src/dwm.desktop" "$root/src/dwm-user.desktop" 2>&1 || :)
	report=$(printf '%s\n' "$report" | grep -v 'DesktopNames' || :)
	if [ -n "$report" ]; then
		printf '%s\n' "$report" >&2
		exit 1
	fi
	echo "ok: desktop entries"
fi

if command -v xvfb-run >/dev/null 2>&1 && command -v xprop >/dev/null 2>&1; then
	tmp=$(mktemp)
	trap 'rm -f "$tmp"' EXIT
	xvfb-run -a sh -c '
		bin=$1
		out=$2
		"$bin" &
		pid=$!
		sleep 2
		id=$(xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | awk "{print \$NF}")
		if [ -n "$id" ]; then
			xprop -id "$id" _NET_WM_NAME > "$out" 2>/dev/null || :
		fi
		kill "$pid" 2>/dev/null || :
		wait "$pid" 2>/dev/null || :
	' sh "$bin" "$tmp"
	grep -q dwm "$tmp" || {
		echo "test-dwm: dwm did not register as window manager" >&2
		exit 1
	}
	echo "ok: Xvfb smoke test"
else
	echo "skip: Xvfb/xprop not available" >&2
fi
