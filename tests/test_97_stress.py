"""Crashes under traffic"""

# Run with `make stress`. The Wi-Fi and the NSS firmware crash in turn while a
# client sends and receives through this device. A client that loses its network
# may go to another access point and stay there, and a crash without traffic is
# what `make crash` already tests: so each one waits until the traffic flows here.

import os
import subprocess
import time

import pytest

from devtest import guard, recovery
from devtest.device import FIRMWARE_CRASH
from devtest.traffic import ClientTraffic, TrafficError, mbps, wait_for_client

pytestmark = pytest.mark.stress

ROUNDS = int(os.environ.get("ROUNDS") or 6)
APART_S = 330            # the driver halts the NSS firmware at the 4th error in 10 minutes
CLIENT_BACK_S = 300
CLIENT_AWAY_S = 75       # then its Wi-Fi is restarted
WIFI_RESTART_S = 120
SAMPLE_S = 4
MIN_MBPS = 5             # each way, right before the crash
SETTLE_S = 15
FATAL = "Oops|BUG:|Unable to handle|refcount_t|leaving it halted|failed to give vdev|pagealloc:"

CRASH = {
    "wifi": 'echo assert > "$(ls /sys/kernel/debug/ath11k/*/simulate_fw_crash | head -1)"',
    "nss": 'echo 1 > "$NSS/fault"',
}
HAPPENED = {"wifi": FIRMWARE_CRASH, "nss": "core 0 booted"}

SCRIPT = r"""
start=0
sleep 2    # until the SSH that started this has ended: the crash cuts it off
mark_crash "$WHAT under traffic"
crash
sleep 5
wait_network
sleep $SETTLE
catch_up_kernel_log
echo "crash back=$back happened=$(since_start "$HAPPENED") fatal=$(since_start "$FATAL") warned=$(since_start 'WARNING:') slab=$(awk '/^SUnreclaim/ {print $2}' /proc/meminfo) free=$(awk '/^MemAvailable/ {print $2}' /proc/meminfo) gaps=$(log_gaps)" >> "$RESULT.part"
mv "$RESULT.part" "$RESULT"
"""


def script(kind, nss_debugfs):
    return (f"NSS={nss_debugfs}\nSETTLE={SETTLE_S}\nWHAT='a crash of the {kind} firmware'\nHAPPENED='{HAPPENED[kind]}'\n"
            f"FATAL='{FATAL}'\ncrash() {{\n    {CRASH[kind]}\n}}\n{SCRIPT}")


def traffic_here(device, mac):
    """(received, sent) in Mbit/s of the client on this device, or None while it is not here."""
    try:
        before = device.station_bytes(mac)
        time.sleep(SAMPLE_S)
        after = device.station_bytes(mac)
    except RuntimeError:
        return None  # testinfra raises when SSH cannot connect
    return mbps(before, after, SAMPLE_S) if before and after else None


def loaded(device, mac):
    now = traffic_here(device, mac)
    return now if now and min(now) >= MIN_MBPS else None


def may_be_here(device, mac):
    """False only when the device answers and does not have the client."""
    try:
        return device.client_connected_s(mac) is not None
    except RuntimeError:
        return True


def run_here(command):
    """Run `command` on this machine; a failure shows as a client that stays away."""
    try:
        subprocess.run(command, shell=True, timeout=WIFI_RESTART_S,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        pass


@pytest.fixture(scope="module")
def stress(device, settings):
    """What the device looked like before, and for each crash its kind, the traffic before it and what came after."""
    client, mac = settings["client"], settings["client_mac"].lower()
    if not client or not mac:
        pytest.skip("no Wi-Fi client named (client, client_mac)")
    kinds = [kind for kind, path in (("wifi", "/sys/kernel/debug/ath11k"), ("nss", f"{device.nss_debugfs}/fault"))
             if device.has(path)]
    if not kinds:
        pytest.skip("this build cannot crash a firmware on request")
    recovery.wait_since_last_crash(device)
    gateway = settings["gateway"] or device.default_gateway()
    before = {"bsses": device.bsses(), "power": device.tx_powers(), "shapers": set(device.nss_shapers())}
    rounds, next_at = [], 0
    try:
        with ClientTraffic(client):
            for n in range(ROUNDS):
                time.sleep(max(0, next_at - time.monotonic()))
                kind = kinds[n % len(kinds)]
                restart = settings["client_wifi_restart"]
                traffic, restarts = wait_for_client(
                    lambda: loaded(device, mac), lambda: not restart or may_be_here(device, mac),
                    lambda: run_here(restart), CLIENT_BACK_S, CLIENT_AWAY_S)
                if not traffic:
                    break
                guard.start(device, gateway, "the crashes under traffic")  # it lives for 30 minutes
                next_at = time.monotonic() + APART_S
                result = recovery.run_detached(device, "stress", gateway, script(kind, device.nss_debugfs))
                rounds.append({"kind": kind, "traffic": traffic, "restarts": restarts, **recovery.parse_steps(result)["crash"]})
    except TrafficError as error:
        pytest.skip(str(error))
    if not rounds:
        pytest.skip(f"the client {mac} sent and received nothing here in {CLIENT_BACK_S} s")
    return before, rounds


def named(rounds, wanted):
    return ", ".join(f"{n} ({r['kind']})" for n, r in enumerate(rounds, 1) if wanted(r))


def test_every_crash_came_under_traffic(stress, report):
    """Each firmware did crash, and with traffic both ways (the test itself worked)"""
    _, rounds = stress
    unseen = named(rounds, lambda r: not r["happened"])
    assert not unseen, f"the kernel log misses crash {unseen}"
    assert len(rounds) == ROUNDS, f"only {len(rounds)} of {ROUNDS}: the client did not come back to this device"
    restarts = sum(r["restarts"] for r in rounds)
    report.note("; ".join(f"{r['kind']} at {r['traffic'][0]:.0f} up, {r['traffic'][1]:.0f} down" for r in rounds) + " Mbit/s"
                + (f"; the client's Wi-Fi was restarted {restarts} times" if restarts else ""))


def test_network_comes_back(stress, settings, report):
    """The network comes back after each crash"""
    _, rounds = stress
    back = [r["back"] for r in rounds]
    assert max(back) <= settings["max_crash_recovery_s"], f"back after {back} s"
    report.note(f"back after {', '.join(map(str, back))} s")


def test_the_kernel_log_is_clean(stress, report):
    """The crashes left no oops, BUG or halted NSS firmware"""
    _, rounds = stress
    fatal = named(rounds, lambda r: r["fatal"])
    assert not fatal, f"in the kernel log after crash {fatal}"
    warned = named(rounds, lambda r: r["warned"])
    if warned:
        report.warn(f"kernel warnings after crash {warned}")
    recovery.warn_of_log_gaps({str(n): r for n, r in enumerate(rounds, 1)}, report)


def test_memory_does_not_grow(stress, settings, report):
    """The crashes leak no kernel memory"""
    # Against the first crash of the same kind: the first of each may fill caches once.
    _, rounds = stress
    grown = {}
    for kind in CRASH:
        slabs = [r["slab"] for r in rounds if r["kind"] == kind]
        if len(slabs) > 1:
            grown[kind] = (slabs[-1] - slabs[0]) // 1024
    if not grown:
        pytest.skip("it takes two crashes of a kind to compare")
    said = ", ".join(f"{kind} {mb:+d} MB" for kind, mb in grown.items())
    assert max(grown.values()) <= settings["max_slab_growth_mb"], f"unreclaimable slab grew: {said}"
    low = min(r["free"] for r in rounds) // 1024
    assert low >= settings["min_free_mb"], f"only {low} MB available after a crash"
    report.note(f"slab {said}; at least {low} MB available")


def test_everything_is_back(device, stress):
    """Every BSS, its TX power and every NSS shaper is back after all of it"""
    before, _ = stress
    off = [b for b in before["bsses"] if not device.bss_enabled(b)]
    assert not off, f"not enabled: {', '.join(off)}"
    after = device.tx_powers()
    changed = [f"{i} {p} -> {after.get(i)} dBm" for i, p in before["power"].items() if after.get(i) != p]
    assert not changed, ", ".join(changed)
    missing = recovery.shapers_missing(device, before["shapers"])
    assert not missing, f"not set up again: {', '.join(sorted(missing))}"
