#!/bin/sh
set -eu

version=6.8
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
build_dir=${DWM_BUILD_DIR:-$root/build}
tarball=$root/src/dwm-$version.tar.gz
src_dir=$build_dir/dwm-$version
jobs=${JOBS:-$(nproc 2>/dev/null || echo 1)}

usage() {
	echo "usage: $0 [--build-dir DIR] [--jobs N] [--keep] [--fetch]" >&2
}

keep=0
fetch=0
while [ "$#" -gt 0 ]; do
	case $1 in
		--build-dir) build_dir=$2; shift 2 ;;
		--jobs) jobs=$2; shift 2 ;;
		--keep) keep=1; shift ;;
		--fetch) fetch=1; shift ;;
		-h|--help) usage; exit 0 ;;
		*) usage; exit 1 ;;
	esac
done

src_dir=$build_dir/dwm-$version
tarball=${DWM_TARBALL:-$root/src/dwm-$version.tar.gz}

if [ ! -f "$tarball" ]; then
	if [ "$fetch" -eq 1 ]; then
		mkdir -p "$(dirname -- "$tarball")"
		curl -fL "https://dl.suckless.org/dwm/dwm-$version.tar.gz" -o "$tarball"
	else
		echo "build-dwm: missing $tarball (use --fetch)" >&2
		exit 1
	fi
fi

if [ "$keep" -eq 0 ]; then
	rm -rf "$src_dir"
fi
mkdir -p "$build_dir"
tar xzf "$tarball" -C "$build_dir"

for patch in \
	dwm-keypressrelease-$version.patch \
	dwm-pertag-$version.patch \
	dwm-gaplessgrid-$version.patch \
	dwm-fibonacci-$version.patch \
	dwm-xdgautostart-$version.patch \
	dwm-config-sasheto-$version.patch \
	dwm-root-background-$version.patch \
	dwm-lock-keycode-$version.patch
do
	echo "build-dwm: applying $patch" >&2
	patch -p1 -s -d "$src_dir" < "$root/patches/$patch"
done

make -C "$src_dir" -j"$jobs"

echo "$src_dir/dwm"
