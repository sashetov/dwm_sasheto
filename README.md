# dwm_sasheto

dwm 6.8 with slstatus, session helpers, and focus-ops document exams. X11 only.

## Build

```sh
sudo apt install build-essential libx11-dev libxft-dev libxinerama-dev \
  libfontconfig1-dev libdbus-1-dev pkg-config
make deb
sudo dpkg -i ../dwm-sasheto_6.8-16_*.deb
```

Log out, then choose dwm at the GDM login screen.

## Use

`Mod4+p` runs dmenu. `Mod4+Shift+Return` opens xterm. `Mod4+Shift+L` locks. Use `Mod4+h` and `Mod4+l` to change the master width; `Mod4+Print` selects a screen area, saves it, and copies it to the clipboard. Locking uses `xss-lock` and `xsecurelock` with the xscreensaver saver, so install `xscreensaver-data`; `xscreensaver-gl` adds the GL savers.

`dwm-lock-timeout 10m` sets the idle lock timeout. `dwm-lock-timeout --status` prints it; `off` disables it.

`dwm-quiz file.pdf --exam 60m --grade 10m` starts an exam. The screen stays locked through exam and grading, then the log opens in LibreOffice.

## Configure

Helpers use XDG paths and environment variables. Weather is blank until `DWM_WEATHER_LAT` and `DWM_WEATHER_LON` are set. Other settings: `DWM_WALLPAPER`, `DWM_SCREENSHOT_DIR`, `~/.config/dwm/layouts`, and `~/.config/dwm/lock-timeout`.

The package installs focus-ops under `/usr/lib/focus-ops`; `install-ubuntu.sh` uses `$prefix/lib/focus-ops`. Python 3, Tk, Pillow, poppler-utils, and systemd are required. LibreOffice is needed for office files and logs.

## More

Inputs, flags, limits, tests, and vendored sync steps are in `vendor/focus-ops/README.md`. RPM builds use `./makerpm`.
