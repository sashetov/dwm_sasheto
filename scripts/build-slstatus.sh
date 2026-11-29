#!/bin/sh
set -eu

usage() {
	cat <<EOF
Usage: ${0##*/} [OPTIONS]

Build slstatus from vendor/slstatus with config.sasheto.h.

Options:
  --build-dir DIR   Build directory (default: <repo>/build/slstatus)
  -h, --help        Show this help
EOF
}

script_dir=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
root=$(CDPATH='' cd -P "$script_dir/.." && pwd)
builddir="$root/build/slstatus"

while [ "$#" -gt 0 ]; do
	case "$1" in
		--build-dir)
			if [ "$#" -lt 2 ]; then
				echo "error: --build-dir requires an argument" >&2
				exit 1
			fi
			builddir=$2
			shift 2
			;;
		--build-dir=*)
			builddir=${1#--build-dir=}
			shift
			;;
		-h|--help)
			usage
			exit 0
			;;
		--)
			shift
			break
			;;
		-*)
			echo "error: unknown option: $1" >&2
			usage >&2
			exit 1
			;;
		*)
			echo "error: unexpected argument: $1" >&2
			usage >&2
			exit 1
			;;
	esac
done

srcdir="$root/vendor/slstatus"

if [ ! -d "$srcdir" ]; then
	echo "error: source directory not found: $srcdir" >&2
	exit 1
fi

if [ ! -f "$srcdir/config.sasheto.h" ]; then
	echo "error: config not found: $srcdir/config.sasheto.h" >&2
	exit 1
fi

rm -rf "$builddir"
mkdir -p "$builddir"

cp -R "$srcdir/." "$builddir/"
cp "$srcdir/config.sasheto.h" "$builddir/config.h"

make -C "$builddir"

echo "$builddir/slstatus"
