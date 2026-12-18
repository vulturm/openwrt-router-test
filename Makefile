# Checks an OpenWrt device after a deploy. HOST is the device, as user@address.
#
#   make test HOST=root@192.0.2.10                 every check
#   make test HOST=root@192.0.2.10 ONLY=ath11k     checks whose name matches (pytest -k)
#   make test HOST=root@192.0.2.10 ACTIVE=1        also the checks that change something briefly
#   make crash HOST=root@192.0.2.10                crash the Wi-Fi firmware, check the recovery
#   make soak HOST=root@192.0.2.10 MINUTES=60      watch available memory for a leak
#   make list                                        the checks, without running them

HOST ?=
ONLY ?=
ACTIVE ?=
MINUTES ?= 30
VENV := .venv
PYTEST := $(VENV)/bin/pytest

.PHONY: help test crash soak list selftest clean

help: ## list the targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

$(VENV): requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements.txt
	@touch $(VENV)

test: $(VENV) ## run every check on HOST (ONLY= narrows it, as pytest -k; ACTIVE=1 adds the active ones)
	@$(PYTEST) -q --device "$(HOST)" $(if $(ONLY),-k "$(ONLY)") $(if $(ACTIVE),-m "not soak and not crash")

crash: $(VENV) ## crash HOST's Wi-Fi firmware and check it recovers (clients drop ~20 s)
	@$(PYTEST) -q --device "$(HOST)" -m crash

soak: $(VENV) ## watch HOST's available memory for MINUTES and report the trend
	@$(PYTEST) -q --device "$(HOST)" -m soak --soak-minutes $(MINUTES)

list: $(VENV) ## list the checks without running them
	@$(PYTEST) -q --collect-only -m "" | grep '::'

selftest: $(VENV) ## the harness's own unit tests, no device needed
	@$(PYTEST) -q -p no:randomly selftests

clean: ## remove the virtualenv
	rm -rf $(VENV)
