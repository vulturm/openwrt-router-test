"""Firmware crash recovery"""

# Run with `make crash`. It makes the Wi-Fi firmware assert: every client
# drops for about 20 s. The device runs the test on its own, because the SSH
# session drops with the uplink; the guard reboots it if the network stays away.

import pytest

from devtest import recovery

pytestmark = pytest.mark.crash

SCRIPT = """
mark_crash "the Wi-Fi firmware crashed"
echo assert > "$(ls /sys/kernel/debug/ath11k/*/simulate_fw_crash | head -1)"
sleep 5
wait_network
echo $back > $RESULT
"""


@pytest.fixture(scope="module")
def crash(device, settings):
    """Crash the firmware once; what the device looked like before, and how long it took to come back."""
    if not device.has("/sys/kernel/debug/ath11k"):
        pytest.skip("no ath11k debugfs")
    recovery.wait_since_last_crash(device)
    before = {"kernel": device.kernel_log_position(), "power": device.tx_powers(), "bsses": device.bsses()}
    back = recovery.run_detached(device, "crash", settings["gateway"] or device.default_gateway(), SCRIPT)
    return before, int(back)


def test_network_comes_back(crash, settings, report):
    """The network comes back after a firmware crash"""
    _, back = crash
    assert back <= settings["max_crash_recovery_s"], f"back after {back} s"
    report.note(f"back after {back} s")


def test_the_firmware_really_crashed(device, crash):
    """The firmware did crash (the test itself worked)"""
    before, _ = crash
    assert any("firmware crashed" in line for line in device.kernel_log_since(before["kernel"])), \
        "no 'firmware crashed' in the kernel log"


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


def test_no_kernel_oops_in_the_recovery(device, crash):
    """The recovery left no oops, BUG or halted NSS firmware"""
    before, _ = crash
    bad = [line for line in device.kernel_log_since(before["kernel"])
           if any(w in line for w in ("Oops", "BUG:", "Unable to handle", "leaving it halted"))]
    assert not bad, bad[0][:90]
