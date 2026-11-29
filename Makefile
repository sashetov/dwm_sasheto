VERSION = 6.8
BUILD_DIR = build

all: build slstatus

build:
	./scripts/build-dwm.sh --build-dir $(CURDIR)/$(BUILD_DIR)

slstatus:
	./scripts/build-slstatus.sh --build-dir $(CURDIR)/$(BUILD_DIR)/slstatus

check: build check-slstatus
	./scripts/test-dwm.sh

check-slstatus: slstatus
	PATH="$(CURDIR)/scripts:$$PATH" $(BUILD_DIR)/slstatus/slstatus -1 -s >/dev/null

install:
	./install-ubuntu.sh

install-slstatus:
	./install-slstatus.sh

uninstall:
	./install-ubuntu.sh --uninstall

uninstall-slstatus:
	./install-slstatus.sh --uninstall

deb:
	dpkg-buildpackage -b -us -uc

rpm:
	./makerpm

rpm_dist:
	./rpmbuild.sh

rpm_dist_clean: rpm_clean

rpm_clean:
	./rpmbuild_clean.sh

clean:
	rm -rf $(BUILD_DIR)
	rm -rf debian/dwm-sasheto debian/slstatus-sasheto debian/.debhelper
	rm -f debian/debhelper-build-stamp debian/files debian/*.substvars
	rm -f ../dwm-sasheto_*.deb ../dwm-sasheto_*.buildinfo ../dwm-sasheto_*.changes
	rm -f ../slstatus-sasheto_*.deb ../slstatus-sasheto_*.buildinfo

.PHONY: all build slstatus check check-slstatus install install-slstatus \
	uninstall uninstall-slstatus deb rpm rpm_dist rpm_dist_clean rpm_clean clean
