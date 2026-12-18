"""Firmware crash recovery"""

# Run with `make crash`. It makes the Wi-Fi firmware assert: every client
# drops for about 20 s. The device runs the
# test on its own, because the SSH session drops with the uplink, and reboots
# itself if its network is not back within 5 minutes.

import time

import pytest

pytestmark = pytest.mark.crash

# More than 3 NSS errors in 10 minutes leave the NSS firmware halted, so crash
# tests keep this far apart; any crash tool can share /tmp/last-crash-test.
PAUSE_S = 630
RESULT = "/tmp/devtest-crash.result"
# Back means 20 pings in a row answered; `back` is when the first of them was.
SCRIPT = """
seconds() {{
    cut -d. -f1 /proc/uptime
}}

rm -f {result}
seconds > /tmp/last-crash-test
start=$(seconds)
echo assert > "$(ls /sys/kernel/debug/ath11k/*/simulate_fw_crash | head -1)"
sleep 5

answered=0
while [ $(( $(seconds) - start )) -lt 300 ]; do
    if ping -c1 -W1 {gateway} >/dev/null 2>&1; then
        if [ $answered = 0 ]; then
            back=$(( $(seconds) - start ))
        fi
        answered=$((answered + 1))
        if [ $answered -ge 20 ]; then
            break
        fi
    else
        answered=0
    fi
    sleep 1
done

if [ $answered -lt 20 ]; then
    logread > /root/devtest-crash-failed.log
    sync
    reboot
    exit
fi
echo $back > {result}
"""


@pytest.fixture(scope="module")
def crash(device, settings):
    """Crash the firmware once; what the device looked like before, and how long it took to come back."""
    if not device.has("/sys/kernel/debug/ath11k"):
        pytest.skip("no ath11k debugfs")
    since = device.uptime_s() - int(device.sh("cat /tmp/last-crash-test 2>/dev/null") or -PAUSE_S)
    if since < PAUSE_S:
        pytest.skip(f"the last crash test was {since} s ago; wait {PAUSE_S - since} s more")
    before = {"boot": device.boot_id(), "kernel": device.kernel_log_position(),
              "power": device.tx_powers(), "bsses": device.bsses()}
    script = SCRIPT.format(result=RESULT, gateway=settings["gateway"] or device.default_gateway())
    copied = device.ok(f"cat > /tmp/devtest-crash.sh <<'END'\n{script}\nEND\nsh -n /tmp/devtest-crash.sh")
    assert copied, "could not copy the crash script to the device"
    # Detached, so it outlives this SSH session, which drops with the network.
    started = device.ok("setsid sh /tmp/devtest-crash.sh >/dev/null 2>&1 </dev/null &")
    assert started, "could not start the crash on the device"
    deadline = time.monotonic() + 900
    while not device.ok(f"test -s {RESULT}"):
        boot = device.boot_id()
        if boot and boot != before["boot"]:
            pytest.fail("the device rebooted: its network did not come back; see /root/devtest-crash-failed.log")
        if time.monotonic() > deadline:
            pytest.fail("the device has not answered for 15 minutes")
        time.sleep(4)
    return before, int(device.sh(f"cat {RESULT}"))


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
