"""Firmware crash recovery"""

# Run with `make crash`. It makes the Wi-Fi firmware assert, again during a scan,
# and then twice in a row, the second time while the radios still restart: every
# client drops for about 20 s each time. The device runs the test on its own,
# because the SSH session drops with the uplink; the guard reboots it if the
# network stays away.

import pytest

from devtest import recovery
from devtest.device import FIRMWARE_CRASH

pytestmark = pytest.mark.crash

CRASHES = ("idle", "scanning", "restarting")

SETTLE_S = 15
RESTART_MS = 400
NSS_RESTART_S = 5  # it takes 2 to 3 s

SCRIPT = f"SETTLE={SETTLE_S}\nRESTART_MS={RESTART_MS}\nFIRMWARE_CRASH='{FIRMWARE_CRASH}'" + r"""
measure() {
    catch_up_kernel_log
    crashes=$(since_start "$FIRMWARE_CRASH")
    bad=$(since_start 'Oops|BUG:|Unable to handle|leaving it halted|failed to give vdev|pagealloc:')
    echo "$1 back=$2 started=$start crashes=$crashes bad=$bad scans=$scanning nss=$(nss_restart_s) gaps=$(log_gaps)" >> "$RESULT.part"
}

assert_firmware() {
    echo assert > "$(ls /sys/kernel/debug/ath11k/*/simulate_fw_crash | head -1)"
}

crash() {
    assert_firmware
    sleep 5
    wait_network
    sleep "$SETTLE"
}

# An assert before the last radio restarts is lost; one RESTART_MS after it comes while that radio is set up again.
crash_during_restart() {
    radios=$(ls /sys/class/ieee80211 | wc -l)
    assert_firmware
    tries=0
    while [ "$(since_start 'Hardware restart was requested')" -lt "$radios" ] && [ $tries -lt 300 ]; do
        ucode -e 'sleep(30)'
        tries=$((tries + 1))
    done
    ucode -e "sleep($RESTART_MS)"
    crash
}

start=0
measure before
mark_crash "the Wi-Fi firmware crashed"
crash
measure idle "$back"

mark_crash "the Wi-Fi firmware crashed during a scan"
start_scans
crash
measure scanning "$back"

mark_crash "the Wi-Fi firmware crashed again while the radios restarted"
crash_during_restart
measure restarting "$back"
mv "$RESULT.part" "$RESULT"
"""


@pytest.fixture(scope="module")
def crash(device, settings):
    """Crash the firmware idle, during a scan and during a restart; what the device looked like before, and how long each took."""
    if not device.has("/sys/kernel/debug/ath11k"):
        pytest.skip("no ath11k debugfs")
    recovery.wait_since_last_crash(device)
    before = {"uptime": device.uptime_s(), "power": device.tx_powers(), "bsses": device.bsses(),
              "shapers": set(device.nss_shapers())}
    result = recovery.run_detached(device, "crash", settings["gateway"] or device.default_gateway(), SCRIPT)
    return before, recovery.parse_steps(result)


def test_network_comes_back(crash, settings, report):
    """The network comes back after a firmware crash, also one during a scan or a restart"""
    _, steps = crash
    back = [steps[name]["back"] for name in CRASHES]
    assert max(back) <= settings["max_crash_recovery_s"], f"back after {back} s"
    report.note(f"back after {', '.join(map(str, back))} s")


def test_the_firmware_really_crashed(crash, report):
    """The firmware did crash each time, also during a scan and a restart (the test itself worked)"""
    _, steps = crash
    wanted = {name: 2 if name == "restarting" else 1 for name in CRASHES}
    unseen = [f"{name} ({steps[name]['crashes']} of {n})" for name, n in wanted.items() if steps[name]["crashes"] < n]
    assert not unseen, f"the kernel log misses firmware crashes: {', '.join(unseen)}"
    if not steps["scanning"]["scans"]:
        report.warn("no radio was scanning at the second crash")


def test_the_nss_restarts_soon(crash, report):
    """The NSS firmware is back soon when it crashes with the Wi-Fi firmware"""
    _, steps = crash
    took = {name: steps[name]["nss"] for name in CRASHES if "nss" in steps[name]}
    said = ", ".join(f"{name} {s} s" for name, s in took.items())
    if any(s > NSS_RESTART_S for s in took.values()):
        report.warn(f"slow: {said}")
    else:
        report.note(f"it crashed too: {said}" if took else "it did not crash")


def test_every_bss_is_back(device, crash):
    """Every BSS is enabled again"""
    before, _ = crash
    off = [b for b in before["bsses"] if not device.bss_enabled(b)]
    assert not off, f"not enabled: {', '.join(off)}"


def test_tx_power_is_unchanged(device, crash):
    """The TX power is what it was before the crash"""
    before, _ = crash
    after = device.tx_powers()
    changed = {i: f"{p} -> {after.get(i)}" for i, p in before["power"].items() if after.get(i) != p}
    assert not changed, ", ".join(f"{i} {c} dBm" for i, c in changed.items())


def test_every_shaper_is_back(device, crash, report):
    """Every NSS shaper is set up again after the crash"""
    before, _ = crash
    if not before["shapers"]:
        pytest.skip("no NSS shaper before the crash")
    missing = recovery.shapers_missing(device, before["shapers"])
    assert not missing, f"not set up again: {', '.join(sorted(missing))}"
    report.note(", ".join(sorted(before["shapers"])))


def test_no_kernel_oops_in_the_recovery(crash, report):
    """The recovery left no oops, BUG, halted NSS firmware or interface the NSS firmware did not take"""
    _, steps = crash
    seen = [name for name in CRASHES if steps[name]["bad"]]
    assert not seen, f"in the kernel log after: {', '.join(seen)}"
    recovery.warn_of_log_gaps(steps, report)
