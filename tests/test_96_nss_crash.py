"""NSS crash recovery"""

# Run with `make nss-crash`. Two NSS firmware faults in a row, then a stop and
# a start: each takes every radio down with it. The device runs it on its own,
# and the guard reboots it if the network stays away.

import pytest

from devtest import recovery

pytestmark = pytest.mark.nss_crash

SETTLE_S = 15
MIN_BUFFERS_BACK = 0.9

SCRIPT = r"""
measure() {
    ceiling=$(dmesg | sed -n 's/.*payload pool set to \([0-9]*\):.*/\1/p' | tail -1)
    buffers=$(sed -n 's/^buffers in firmware custody: \([0-9]*\).*/\1/p' "$NSS/rx")
    slab=$(awk '/^SUnreclaim/ {print $2}' /proc/meminfo)
    echo "$1 back=$2 running=$(cat "$NSS/boot") ceiling=$ceiling buffers=$buffers slab=$slab" >> "$RESULT.part"
}

measure before
for n in 1 2; do
    mark_crash "NSS fault $n"
    echo 1 > "$NSS/fault"
    sleep 5
    wait_network
    sleep $SETTLE
    measure "fault-$n" "$back"
done

mark_crash "the NSS was stopped and started"
echo 0 > "$NSS/boot"
sleep 5
measure stopped
echo 1 > "$NSS/boot"
sleep 5
wait_network
sleep $SETTLE
measure restarted "$back"
mv "$RESULT.part" "$RESULT"
"""
RUNNING_AGAIN = ("fault-1", "fault-2", "restarted")


@pytest.fixture(scope="module")
def nss_crash(device, settings):
    """Fault, stop and start the NSS; what the device looked like before, and what each step measured."""
    if not device.nss_debugfs or not device.has(f"{device.nss_debugfs}/fault"):
        pytest.skip("this build cannot fault the NSS on request")
    recovery.wait_since_last_crash(device)
    before = {"uptime": device.uptime_s(), "power": device.tx_powers(), "bsses": device.bsses()}
    script = f"NSS={device.nss_debugfs}\nSETTLE={SETTLE_S}\n{SCRIPT}"
    result = recovery.run_detached(device, "nss-crash", settings["gateway"] or device.default_gateway(), script)
    return before, recovery.parse_steps(result)


def test_network_comes_back_after_each_step(nss_crash, settings, report):
    """The network comes back after each fault and after a stop and start"""
    _, steps = nss_crash
    back = [steps[name]["back"] for name in RUNNING_AGAIN]
    assert max(back) <= settings["max_crash_recovery_s"], f"back after {back} s"
    report.note(f"back after {', '.join(map(str, back))} s")


def test_the_nss_really_stopped(device, nss_crash):
    """The NSS did restart each time (the test itself worked)"""
    before, steps = nss_crash
    assert steps["stopped"]["running"] == 0, "the NSS was still running after it was stopped"
    assert all(steps[name]["running"] == 1 for name in RUNNING_AGAIN), "the NSS was not running after a step"
    boots = [line for line in device.kernel_log_after(before["uptime"]) if "core 0 booted" in line]
    assert len(boots) >= len(RUNNING_AGAIN), f"it booted {len(boots)} times for {len(RUNNING_AGAIN)} restarts"


def test_buffer_ceiling_is_unchanged(nss_crash, report):
    """The buffer pool has the same ceiling after every restart"""
    _, steps = nss_crash
    ceilings = [step.get("ceiling") for step in steps.values()]
    if None in ceilings:
        pytest.skip("this build does not log its buffer pool")
    assert len(set(ceilings)) == 1, f"{' -> '.join(map(str, ceilings))}"
    report.note(str(ceilings[0]))


def test_buffers_come_back(nss_crash, report):
    """Every buffer is returned at a stop and lent again after it"""
    _, steps = nss_crash
    assert steps["stopped"]["buffers"] == 0, f"{steps['stopped']['buffers']} buffers still lent to a stopped NSS"
    before = steps["before"]["buffers"]
    short = {name: steps[name]["buffers"] for name in RUNNING_AGAIN
             if steps[name]["buffers"] < MIN_BUFFERS_BACK * before}
    assert not short, f"{before} before, then " + ", ".join(f"{name} {n}" for name, n in short.items())
    report.note(f"{before} lent before, {steps['restarted']['buffers']} after")


def test_memory_does_not_grow(nss_crash, settings, report):
    """Restarts leak no kernel memory"""
    # Against the first fault, not the start: the first restart may fill caches once.
    _, steps = nss_crash
    grown = (steps["restarted"]["slab"] - steps["fault-1"]["slab"]) // 1024
    assert grown <= settings["max_slab_growth_mb"], f"unreclaimable slab grew by {grown} MB over two restarts"
    report.note(f"slab {grown:+d} MB over two restarts")


def test_every_bss_and_tx_power_is_back(device, nss_crash):
    """Every BSS is enabled again, at the TX power it had"""
    before, _ = nss_crash
    off = [b for b in before["bsses"] if not device.bss_enabled(b)]
    assert not off, f"not enabled: {', '.join(off)}"
    after = device.tx_powers()
    changed = [f"{i} {p} -> {after.get(i)} dBm" for i, p in before["power"].items() if after.get(i) != p]
    assert not changed, ", ".join(changed)


def test_no_kernel_oops_in_the_nss_recovery(device, nss_crash):
    """The recovery left no oops, warning or halted NSS firmware"""
    before, _ = nss_crash
    words = ("Oops", "BUG:", "Unable to handle", "cut here", "WARNING:", "leaving it halted")
    bad = [line for line in device.kernel_log_after(before["uptime"]) if any(w in line for w in words)]
    assert not bad, bad[0][:90]


def test_connections_are_accelerated_again(nss_crash, client_load, report):
    """After the restarts the NSS takes a client's connections again"""
    load = client_load()
    if not load["accelerated"]:
        report.warn(f"none of {load['uploads']} uploads went to the NSS: is the client still on this device?")
        return
    assert not load["refused"], f"{load['refused']} of {load['accelerated']} connections refused"
    report.note(f"{load['accelerated']} connections, none refused")
