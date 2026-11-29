#!/bin/sh
set -eu

version=6.8
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
prefix=${PREFIX:-/usr/local}
destdir=${DESTDIR:-}
uninstall=0

usage() {
	echo "usage: sudo $0 [--uninstall] [--prefix DIR] [--destdir DIR]" >&2
}

while [ "$#" -gt 0 ]; do
	case $1 in
		--uninstall) uninstall=1; shift ;;
		--prefix) prefix=$2; shift 2 ;;
		--destdir) destdir=$2; shift 2 ;;
		-h|--help) usage; exit 0 ;;
		*) usage; exit 1 ;;
	esac
done

if [ -z "$destdir" ] && [ "$(id -u)" -ne 0 ]; then
	echo "install-ubuntu: run as root, e.g. sudo $0" >&2
	exit 1
fi

bindir=$destdir$prefix/bin
man1dir=$destdir$prefix/share/man/man1
sessiondir=$destdir/usr/share/xsessions
pixmapdir=$destdir/usr/share/pixmaps
libdir=$destdir$prefix/lib/focus-ops

if [ "$uninstall" -eq 1 ]; then
	rm -f "$bindir/dwm" "$bindir/dwm-session" "$bindir/dwm-wallpaper" "$bindir/dwm-lock" "$bindir/dwm-idle" "$bindir/dwm-screenshot" "$bindir/dwm-nextkb"
	rm -f "$bindir/focus-ops" "$bindir/dwm-quiz" "$bindir/dwm-lock-timeout"
	rm -rf "$libdir"
	rm -f "$man1dir/dwm.1"
	rm -f "$sessiondir/dwm.desktop"
	rm -f "$pixmapdir/dwm.png"
	echo "install-ubuntu: removed dwm files from $prefix and $sessiondir"
	exit 0
fi

missing=
for cmd in cc make pkg-config patch tar; do
	command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"
done
if command -v pkg-config >/dev/null 2>&1; then
	for lib in x11 xft xinerama fontconfig; do
		pkg-config --exists "$lib" || missing="$missing $lib-dev"
	done
fi
if [ -n "$missing" ]; then
	echo "install-ubuntu: missing build dependencies:$missing" >&2
	echo "  sudo apt install build-essential libx11-dev libxft-dev libxinerama-dev libfontconfig1-dev" >&2
	exit 1
fi

if command -v dpkg >/dev/null 2>&1 && dpkg -s dwm >/dev/null 2>&1; then
	echo "install-ubuntu: warning: the distro dwm package is installed" >&2
	echo "  remove it to avoid conflicting session files: sudo apt remove dwm" >&2
fi

if ! command -v feh >/dev/null 2>&1 && ! command -v xwallpaper >/dev/null 2>&1 &&
   ! command -v hsetroot >/dev/null 2>&1; then
	echo "install-ubuntu: warning: no wallpaper tool found (dwm-wallpaper will be a no-op)" >&2
	echo "  sudo apt install feh" >&2
fi

for cmd in xss-lock xsecurelock; do
	if ! command -v "$cmd" >/dev/null 2>&1; then
		echo "install-ubuntu: warning: $cmd not found (screen locking will be incomplete)" >&2
		echo "  sudo apt install xss-lock xsecurelock" >&2
	fi
done

if [ ! -x /usr/libexec/xsecurelock/saver_xscreensaver ]; then
	echo "install-ubuntu: warning: xsecurelock xscreensaver saver missing" >&2
	echo "  sudo apt install xscreensaver-data" >&2
fi
if [ ! -d /usr/libexec/xscreensaver ] || [ -z "$(ls -A /usr/libexec/xscreensaver 2>/dev/null)" ]; then
	echo "install-ubuntu: warning: xscreensaver hacks missing (locking will use a blank saver)" >&2
	echo "  sudo apt install xscreensaver-data xscreensaver-gl" >&2
fi

if [ -x /bin/xbrlapi ]; then
	echo "install-ubuntu: warning: brltty/xbrlapi can hang GDM before dwm starts" >&2
	echo "  remove them if you do not use a braille display: sudo apt remove brltty xbrlapi" >&2
fi

for cmd in dmenu_run slock xterm setxkbmap; do
	if ! command -v "$cmd" >/dev/null 2>&1; then
		echo "install-ubuntu: warning: $cmd not found" >&2
		echo "  sudo apt install suckless-tools xterm x11-xkb-utils" >&2
	fi
done

if command -v python3 >/dev/null 2>&1; then
	python3 -c 'import tkinter' >/dev/null 2>&1 || \
		echo "install-ubuntu: warning: python3-tk missing; focus-ops UI will not start" >&2
	python3 -c 'import PIL' >/dev/null 2>&1 || \
		echo "install-ubuntu: warning: python3-pil missing; image document sessions need it" >&2
else
	echo "install-ubuntu: warning: python3 missing; focus-ops will not start" >&2
fi
command -v systemd-inhibit >/dev/null 2>&1 || \
	echo "install-ubuntu: warning: systemd-inhibit missing; idle inhibition may be incomplete" >&2
command -v pdftoppm >/dev/null 2>&1 || \
	echo "install-ubuntu: warning: poppler-utils missing; PDF document sessions need it" >&2
command -v soffice >/dev/null 2>&1 || \
	echo "install-ubuntu: warning: libreoffice missing; DOC/ODT sessions and the quiz log need it" >&2

if ! command -v slstatus-sasheto >/dev/null 2>&1 && ! command -v slstatus >/dev/null 2>&1; then
	echo "install-ubuntu: warning: slstatus not found (status bar will be empty)" >&2
	echo "  install slstatus-sasheto or run ./install-slstatus.sh" >&2
fi

"$root/scripts/build-dwm.sh" >/dev/null
srcdir=$root/build/dwm-$version

install -d "$bindir" "$man1dir" "$sessiondir" "$pixmapdir"
install -m755 "$srcdir/dwm" "$bindir/dwm"
install -m755 "$root/scripts/dwm-session" "$bindir/dwm-session"
install -m755 "$root/scripts/dwm-wallpaper" "$bindir/dwm-wallpaper"
install -m755 "$root/scripts/dwm-lock" "$bindir/dwm-lock"
install -m755 "$root/scripts/dwm-idle" "$bindir/dwm-idle"
install -m755 "$root/scripts/dwm-screenshot" "$bindir/dwm-screenshot"
install -m755 "$root/scripts/dwm-nextkb" "$bindir/dwm-nextkb"
install -m755 "$root/scripts/focus-ops" "$bindir/focus-ops"
install -m755 "$root/scripts/dwm-quiz" "$bindir/dwm-quiz"
install -m755 "$root/scripts/dwm-lock-timeout" "$bindir/dwm-lock-timeout"
install -d "$libdir"
cp -a "$root/vendor/focus-ops/focus_ops" "$libdir/"
find "$libdir/focus_ops" -type d -name __pycache__ -prune -exec rm -rf {} +
sed "s/VERSION/$version/g" "$srcdir/dwm.1" > "$man1dir/dwm.1"
chmod 644 "$man1dir/dwm.1"
install -m644 "$root/src/dwm.png" "$pixmapdir/dwm.png"
sed -e "s|^Exec=dwm-session$|Exec=$prefix/bin/dwm-session|" \
    -e "s|^TryExec=dwm-session$|TryExec=$prefix/bin/dwm-session|" \
    "$root/src/dwm.desktop" > "$sessiondir/dwm.desktop"
chmod 644 "$sessiondir/dwm.desktop"

echo "install-ubuntu: installed dwm $version"
echo "  binary:  $bindir/dwm"
echo "  session: $sessiondir/dwm.desktop"
echo "Log out and choose dwm from the GDM gear menu."
