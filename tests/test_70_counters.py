"""Error counters while the device carries its traffic"""

# Counters that only ever grow say little on their own: a few from boot are
# normal. These tests read them, wait, and read them again, so what fails is an
# error that is still happening now.

import time

import pytest

# soc_dp_stats sections whose counts are errors.
ERROR_SECTIONS = ("RXDMA errors", "REO errors", "HAL REO errors", "TCL Ring Full Failures")
QUIET_REO = ("Frame OOR", "BAR OOR", "Frame 2k jump", "BAR 2k jump")  # roaming and power save cause a few
WDS_ERRORS = ("refused", "wmi_failed", "no_room")  # a host behind a 4-address link that the firmware was not told of
PPE_ERRORS = ("hardware_op_failed", "xmit_drop")  # a flow command that failed or timed out; an offloaded frame dropped


def grew(before, after):
    return {k: after[k] - before.get(k, 0) for k in after if after[k] > before.get(k, 0)}


@pytest.fixture(scope="module")
def window(device, settings):
    """Two readings of every counter, `delta_window_s` apart."""
    def read():
        return {"dp": device.soc_dp_counters(),
                "nss_log": device.nss_log_position() if device.nss_debugfs else None,
                "flows": device.nss_flow_counters() if device.nss_debugfs else {},
                "ppe": device.ppe_offload_counters(),
                "wds": (device.wds_table() or {}).get("counters", {}),
                "kernel": device.kernel_log_position()}
    before = read()
    time.sleep(settings["delta_window_s"])
    return before, read(), settings["delta_window_s"]


def test_no_new_datapath_errors(window, report):
    """No new ath11k datapath errors"""
    before, after, seconds = window
    if not after["dp"]:
        pytest.skip("no soc_dp_stats on this build")
    errors = grew(before["dp"], after["dp"])
    hard = {k: v for k, v in errors.items()
            if k.startswith(ERROR_SECTIONS) and not k.endswith(QUIET_REO)}
    assert not hard, f"in {seconds} s: " + ", ".join(f"{k} +{v}" for k, v in hard.items())
    if errors:
        report.warn(f"in {seconds} s: " + ", ".join(f"{k} +{v}" for k, v in errors.items()))
    else:
        report.note(f"none in {seconds} s")


def test_no_new_kernel_warnings(device, window):
    """No new kernel warnings"""
    before, after, seconds = window
    new = [line for line in device.kernel_log_since(before["kernel"])
           if any(w in line for w in ("WARNING:", "cut here", "Oops", "BUG:"))]
    assert not new, f"in {seconds} s: {new[0][:90]}"


def test_nss_firmware_does_not_trap(device, window, report):
    """The NSS firmware raises no traps"""
    before, after, seconds = window
    if after["nss_log"] is None:
        pytest.skip("no NSS debugfs")
    logged = after["nss_log"] - before["nss_log"]
    if logged:
        traps = [line for line in device.nss_log_tail(min(logged, 200)) if "Trap" in line]
        assert not traps, f"{len(traps)} trap lines in {seconds} s, e.g. {traps[0][:80]}"
        report.note(f"{logged} log lines in {seconds} s, no trap")


def test_nss_flows_are_not_refused(window, report):
    """The NSS firmware takes every flow offered"""
    before, after, seconds = window
    if not after["flows"]:
        pytest.skip("no NSS flow table")
    refused = {k: v for k, v in grew(before["flows"], after["flows"]).items()
               if k.split()[0] in ("rejected", "bridged") or k.endswith("lost")}
    assert not refused, f"in {seconds} s: " + ", ".join(f"{k} +{v}" for k, v in refused.items())


def test_no_host_behind_a_four_address_link_is_refused(window):
    """Every new host behind a 4-address link goes into the table"""
    before, after, seconds = window
    if not after["wds"]:
        pytest.skip("this build has no table of hosts behind 4-address links")
    failed = {k: v for k, v in grew(before["wds"], after["wds"]).items() if k in WDS_ERRORS}
    assert not failed, f"in {seconds} s: " + ", ".join(f"{k} +{v}" for k, v in failed.items())


def test_ppe_offload_has_no_new_errors(window, report):
    """The PPE completes every flow command and drops no offloaded frame"""
    before, after, seconds = window
    if not after["ppe"].get("offloaded"):
        pytest.skip("no flow offloaded to the PPE since boot")
    grown = grew(before["ppe"], after["ppe"])
    errors = {k: v for k, v in grown.items() if k in PPE_ERRORS}
    assert not errors, f"in {seconds} s: " + ", ".join(f"{k} +{v}" for k, v in errors.items())
    if "table_full" in grown:
        report.warn(f"flow table full {grown['table_full']} times in {seconds} s")
    else:
        report.note(f"none in {seconds} s")
