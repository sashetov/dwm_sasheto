#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
prefix=/usr/local
destdir=
uninstall=0

helpers="dwm-cpu-temp dwm-gpu-temp dwm-ip dwm-battery dwm-weather dwm-lang dwm-calendar dwm-calendar-sync"

usage() {
	cat <<EOF
Usage: ${0##*/} [OPTIONS]

Build and install slstatus and the dwm status helpers.

Options:
  --uninstall       Remove installed files instead of installing
  --prefix DIR      Installation prefix (default: /usr/local)
  --destdir DIR     Staging root prepended to prefix
  -h, --help        Show this help
EOF
}

while [ "$#" -gt 0 ]; do
	case $1 in
		--uninstall) uninstall=1; shift ;;
		--prefix)
			if [ "$#" -lt 2 ]; then
				echo "error: --prefix requires an argument" >&2
				exit 1
			fi
			prefix=$2
			shift 2
			;;
		--prefix=*) prefix=${1#--prefix=}; shift ;;
		--destdir)
			if [ "$#" -lt 2 ]; then
				echo "error: --destdir requires an argument" >&2
				exit 1
			fi
			destdir=$2
			shift 2
			;;
		--destdir=*) destdir=${1#--destdir=}; shift ;;
		-h|--help) usage; exit 0 ;;
		*) echo "error: unknown option: $1" >&2; usage >&2; exit 1 ;;
	esac
done

if [ -z "$destdir" ] && [ "$(id -u)" -ne 0 ]; then
	echo "install-slstatus: run as root, e.g. sudo $0" >&2
	exit 1
fi

bindir=$destdir$prefix/bin
man1dir=$destdir$prefix/share/man/man1

if [ "$uninstall" -eq 1 ]; then
	rm -f "$bindir/slstatus-sasheto" "$man1dir/slstatus-sasheto.1"
	for helper in $helpers; do
		rm -f "$bindir/$helper"
	done
	echo "install-slstatus: removed slstatus and helpers from $prefix"
	exit 0
fi

"$root/scripts/build-slstatus.sh" >/dev/null

binary=$root/build/slstatus/slstatus
if [ ! -x "$binary" ]; then
	echo "install-slstatus: build failed: $binary not found" >&2
	exit 1
fi

install -d "$bindir" "$man1dir"
install -m755 "$binary" "$bindir/slstatus-sasheto"
for helper in $helpers; do
	install -m755 "$root/scripts/$helper" "$bindir/$helper"
done
install -m644 "$root/vendor/slstatus/slstatus.1" "$man1dir/slstatus-sasheto.1"

echo "install-slstatus: installed slstatus to $bindir/slstatus-sasheto"
echo "  helpers: $helpers"
echo "  man page: $man1dir/slstatus.1"
echo "Next steps:"
echo "  1. Ensure $bindir is on PATH so the helpers can be found."
echo "  2. Restart dwm via dwm-session to pick up the status line."
