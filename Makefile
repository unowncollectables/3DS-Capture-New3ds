# Convenience entry points. Everything real lives in the per-tree
# build.sh / Makefiles and tools/run_all_selftests.py.
PYTHON ?= python3

.PHONY: test test-all console hosttest clean sdpackage
test:            ## every PC-side self-test (no devkitPro needed)
	$(PYTHON) tools/run_all_selftests.py
test-all:        ## the above + build all console trees and gate the CXIs
	$(PYTHON) tools/run_all_selftests.py --console
console:         ## build module-stream, module-probe(2) and the launcher
	for t in module-stream module-probe module-probe2 launcher; do sh $$t/build.sh || exit 1; done
sdpackage:       ## build + stage + zip + verify the SD test package (../3ds-capture-out/)
	$(PYTHON) tools/make_sdpackage.py
hosttest:        ## module-stream C host tests only
	$(MAKE) -C module-stream/hosttest test
clean:
	for t in module-stream module-probe module-probe2 launcher; do sh $$t/build.sh clean; done
	$(MAKE) -C module-stream/hosttest clean
	$(MAKE) -C tools clean
