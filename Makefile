SHELL := /bin/bash

# Scenery pack: CH_Hospital_Helipads (macOS / Linux; Windows runs the scripts directly).
# The build needs the local X-Plane global scenery + swisstopo tiles in data/, so it runs
# on this machine only; `make release` uploads the ZIP to GitHub with gh.
PACK        := CH_Hospital_Helipads
PYTHON      ?= python
XPLANE_ROOT ?= /Users/robertw/X-Plane 12
# xplaunch storage folder (it links enabled packs into Custom Scenery). Without xplaunch:
# INSTALL_DIR="$XPLANE_ROOT/Custom Scenery" make install
INSTALL_DIR ?= $(XPLANE_ROOT)/xplaunchData/Scenery

VER      := $(or $(VERSION),$(shell cat VERSION.txt 2>/dev/null))
ZIP      := build/$(PACK)-$(VER).zip
NOTES    := build/release_notes.md

export XPLANE_ROOT

.PHONY: help check build install zip notes release cleanup-tags clean

.DEFAULT_GOAL := help

help:
	@echo "xp_swiss_helipads — X-Plane 12 scenery pack $(PACK)"
	@echo ""
	@echo "Usage: make <target>"
	@echo ""
	@echo "  help                    Show this message (default)"
	@echo "  build                   Build build/$(PACK)/ (scripts/build_scenery.py)"
	@echo "  install                 Build + install into INSTALL_DIR ($(INSTALL_DIR))"
	@echo "  zip                     Build + package $(ZIP) (pack + RELEASE.md + LICENSE)"
	@echo "  release VERSION=x.y.z   Build, zip, commit VERSION.txt, tag, push, GitHub release (ZIP as only asset)"
	@echo "  cleanup-tags            Prune local tags removed on origin"
	@echo "  clean                   Remove build/"
	@echo ""
	@echo "Needs the conda env xp_swiss_helipads_py312 (XPLANE_ROOT, DSFTOOL)."

check:
	@[ -n "$$DSFTOOL" ] && [ -x "$$DSFTOOL" ] || { \
	    echo "DSFTOOL not set or not executable. Activate the conda env xp_swiss_helipads_py312."; exit 1; }
	@[ -d "$(XPLANE_ROOT)/Global Scenery/X-Plane 12 Global Scenery" ] || { \
	    echo "X-Plane 12 global scenery not found under XPLANE_ROOT='$(XPLANE_ROOT)'."; exit 1; }

build: check
	$(PYTHON) scripts/build_scenery.py

install: check
	$(PYTHON) scripts/build_scenery.py --install "$(INSTALL_DIR)"
	@echo "Installed to $(INSTALL_DIR)/$(PACK). Activate it in xplaunch."

zip: build
	@[ -n "$(VER)" ] || { echo "No version. Set VERSION=x.y.z or VERSION.txt."; exit 1; }
	@cp RELEASE.md LICENSE "build/$(PACK)/"
	@rm -f "$(ZIP)"
	@cd build && zip -rq "$(PACK)-$(VER).zip" "$(PACK)" -x '*.DS_Store'
	@echo "Packaged $(ZIP) ($$(du -h "$(ZIP)" | cut -f1))"

# Release notes = the newest "### What's New in v..." section of RELEASE.md. Its version
# must match VERSION (v0.2 or v0.2.0 for 0.2.0), so a release never ships stale notes.
notes:
	@[ -n "$(VERSION)" ] || { echo "Usage: make release VERSION=0.2.0"; exit 1; }
	@mkdir -p build
	@head=$$(grep -m1 "^### What's New in v" RELEASE.md | sed "s/^### What's New in v//"); \
	short=$$(echo "$(VERSION)" | sed -E 's/^([0-9]+\.[0-9]+)\.0$$/\1/'); \
	if [ "$$head" != "$(VERSION)" ] && [ "$$head" != "$$short" ]; then \
	    echo "RELEASE.md: newest section is v$$head, expected v$(VERSION). Add the release notes first."; exit 1; \
	fi
	@awk "/^### What's New in v/{n++} n==1" RELEASE.md > "$(NOTES)"

release:
	@[ -n "$(VERSION)" ] || { echo "Usage: make release VERSION=0.2.0"; exit 1; }
	@command -v gh >/dev/null 2>&1 || { echo "gh not found. Install with: brew install gh"; exit 1; }
	@[ "$$(git rev-parse --abbrev-ref HEAD)" = "main" ] || { echo "Not on main."; exit 1; }
	@if ! git diff --quiet || ! git diff --cached --quiet; then \
	    echo "Uncommitted changes present. Commit or stash first."; exit 1; \
	fi
	@if [ -n "$$(git ls-files --others --exclude-standard)" ]; then \
	    echo "Untracked files present. Commit or clean up first."; exit 1; \
	fi
	@if git rev-parse -q --verify "refs/tags/v$(VERSION)" >/dev/null; then \
	    echo "Tag v$(VERSION) already exists."; exit 1; \
	fi
	@$(MAKE) --no-print-directory notes zip VERSION=$(VERSION)
	@echo "$(VERSION)" > VERSION.txt
	@if ! git diff --quiet VERSION.txt; then \
	    git add VERSION.txt && git commit -q -m "release $(VERSION)"; \
	fi
	git push origin main
	git tag -a "v$(VERSION)" -m "Release $(VERSION)"
	git push origin "v$(VERSION)"
	gh release create "v$(VERSION)" "build/$(PACK)-$(VERSION).zip" \
	    --title "v$(VERSION)" --notes-file "$(NOTES)" --verify-tag
	@echo "Released v$(VERSION)."

cleanup-tags:
	git fetch --prune --prune-tags origin
	@echo "Local tags synced with remote."

clean:
	rm -rf build
