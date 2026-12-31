# Checks an OpenWrt router after a deploy. The router is `host` in
# devtest.local.toml, or HOST=user@address on the command line, which wins.

HOST ?=
CLIENT ?=
WDS_PEER ?=
ONLY ?=
ACTIVE ?=
MINUTES ?= 30
ROUNDS ?= 6
VENV := .venv
NAMED := $(if $(CLIENT),DEVTEST_CLIENT="$(CLIENT)") $(if $(WDS_PEER),DEVTEST_WDS_PEER="$(WDS_PEER)")
PYTEST := $(NAMED) $(VENV)/bin/pytest
RUN := $(PYTEST) -q --device "$(HOST)" $(if $(ONLY),-k "$(ONLY)")
WITH_ACTIVE := -m "not soak and not crash and not nss_crash and not stress and not wds and not load and not roam and not latency"

.PHONY: help test active load latency roam wds aging crash nss-crash stress soak list selftest clean

help: ## list the commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-9s %s\n", $$1, $$2}'

$(VENV): requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements.txt
	@touch $(VENV)

test: $(VENV) ## read the state of everything, change nothing
	@$(RUN) $(if $(ACTIVE),$(WITH_ACTIVE))

active: $(VENV) ## the same, and break small things and put them back
	@$(RUN) $(WITH_ACTIVE)

load: $(VENV) ## open many connections from a phone or laptop (client)
	@$(RUN) -m load

roam: $(VENV) ## send a phone or laptop to another access point and check it comes back (client)
	@$(RUN) -m roam

latency: $(VENV) ## measure the latency while the uplink is loaded (iperf3)
	@$(RUN) -m latency

wds: $(VENV) ## move a second router behind this one and test the 4-address link and client isolation (wds_peer)
	@$(RUN) -m "wds and not aging"

aging: $(VENV) ## check that a silent host behind that router is kept (8 min)
	@$(RUN) -m aging

crash: $(VENV) ## crash the Wi-Fi firmware and check it recovers
	@$(RUN) -m crash

nss-crash: $(VENV) ## crash and restart the NSS firmware and check it recovers
	@$(RUN) -m nss_crash

stress: $(VENV) ## crash both ROUNDS times in turn while a phone or laptop sends and receives (client, 35 min)
	@ROUNDS=$(ROUNDS) $(RUN) -m stress

soak: $(VENV) ## watch the memory for MINUTES for a leak
	@$(RUN) -m soak --soak-minutes $(MINUTES)

list: $(VENV) ## list the checks without running them
	@$(PYTEST) -q --collect-only -m "" | grep '::'

selftest: $(VENV) ## test this tool itself, no router needed
	@$(PYTEST) -q -p no:randomly selftests

clean: ## remove the virtualenv
	rm -rf $(VENV)
