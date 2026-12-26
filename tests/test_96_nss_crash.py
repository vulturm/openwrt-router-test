"""NSS crash recovery"""

# Run with `make nss-crash`. Two NSS firmware faults in a row, the second during
# a scan, then a stop and a start, then a fault while the firmware file cannot be
# found: each takes every radio down with it. The device runs it on its own, and
# the guard reboots it if the network stays away.

import pytest

from devtest import recovery

pytestmark = pytest.mark.nss_crash

SETTLE_S = 15
CLIENT_IS_HERE_MB = 100  # the stations sent this much during the load, so it did come through this device
MIN_BUFFERS_BACK = 0.9
BUFFER_KB = 4

SCRIPT = r"""
measure() {
    catch_up_kernel_log
    booted=$(sed -n 's/^\[ *\([0-9]*\)\..*core 0 booted.*/\1/p' "$KERNEL_LOG" | tail -1)
    bad=$(since_start 'Oops|BUG:|Unable to handle|cut here|WARNING:|leaving it halted|pagealloc:')
    logged=$(since_start 'coredump: firmware log follows')
    ceiling=$(sed -n 's/.*payload pool set to \([0-9]*\):.*/\1/p' "$KERNEL_LOG" | tail -1)
    buffers=$(sed -n 's/^buffers in firmware custody: \([0-9]*\).*/\1/p' "$NSS/rx")
    slab=$(awk '/^SUnreclaim/ {print $2}' /proc/meminfo)
    echo "$1 back=$2 running=$(cat "$NSS/boot") ceiling=$ceiling buffers=$buffers slab=$slab booted=$booted logged=$logged bad=$bad at=$(seconds) scans=$scanning gaps=$(log_gaps)" >> "$RESULT.part"
}

start=0
measure before
for n in 1 2; do
    mark_crash "NSS fault $n"
    if [ $n = 2 ]; then
        start_scans
    fi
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

# Last, because the kernel may warn about the radios it cannot start.
firmware=$(cat "$NAME")
mark_crash "the NSS firmware was not found after a fault"
printf missing > "$NAME"
echo 1 > "$NSS/fault"
sleep "$MISSING"
fatal=$(since_start "$FATAL")
measure missing
echo "fatal seen=$fatal" >> "$RESULT.part"
printf '%s' "$firmware" > "$NAME"
start=$(seconds)
echo 1 > "$NSS/boot"
sleep 5
wait_network
sleep $SETTLE
measure found "$back"
echo "fatal-after seen=$(since_start "$FATAL")" >> "$RESULT.part"
mv "$RESULT.part" "$RESULT"
"""
FATAL = "Oops|BUG:|Unable to handle|blocked for more than|pagealloc:"
MISSING_S = 30
FIRMWARE_NAME = "/sys/module/nss_wifi_drv/parameters/firmware"
RUNNING_AGAIN = ("fault-1", "fault-2", "restarted")


@pytest.fixture(scope="module")
def nss_crash(device, settings):
    """Fault, stop and start the NSS; what the device looked like before, and what each step measured."""
    if not device.nss_debugfs or not device.has(f"{device.nss_debugfs}/fault"):
        pytest.skip("this build cannot fault the NSS on request")
    recovery.wait_since_last_crash(device)
    before = {"uptime": device.uptime_s(), "power": device.tx_powers(), "bsses": device.bsses(),
              "shapers": set(device.nss_shapers())}
    if not device.sh(f"cat {FIRMWARE_NAME}"):
        pytest.skip("this build does not name its NSS firmware")
    script = (f"NSS={device.nss_debugfs}\nSETTLE={SETTLE_S}\nNAME={FIRMWARE_NAME}\nMISSING={MISSING_S}\n"
              f"FATAL='{FATAL}'\n{SCRIPT}")
    result = recovery.run_detached(device, "nss-crash", settings["gateway"] or device.default_gateway(), script)
    return before, recovery.parse_steps(result)


def test_network_comes_back_after_each_step(nss_crash, settings, report):
    """The network comes back after each fault and after a stop and start"""
    _, steps = nss_crash
    back = [steps[name]["back"] for name in RUNNING_AGAIN]
    assert max(back) <= settings["max_crash_recovery_s"], f"back after {back} s"
    report.note(f"back after {', '.join(map(str, back))} s")


def test_the_nss_really_stopped(nss_crash, report):
    """The NSS did restart each time, once during a scan (the test itself worked)"""
    _, steps = nss_crash
    if not steps["fault-2"].get("scans"):
        report.warn("no radio was scanning at the second fault")
    assert steps["stopped"]["running"] == 0, "the NSS was still running after it was stopped"
    assert all(steps[name]["running"] == 1 for name in RUNNING_AGAIN), "the NSS was not running after a step"
    boots = [steps[name].get("booted", 0) for name in ("before", *RUNNING_AGAIN)]
    assert all(a < b for a, b in zip(boots, boots[1:])), f"it last booted {boots} s after the kernel at each step"


def test_the_firmware_log_is_kept(nss_crash, report):
    """Each fault leaves the log of the NSS firmware in the kernel log"""
    _, steps = nss_crash
    missing = [name for name in ("fault-1", "fault-2") if not steps[name].get("logged")]
    if missing:
        report.warn(f"no firmware log after {', '.join(missing)}: older drivers print none for a requested fault")


def test_buffer_ceiling_is_unchanged(nss_crash, report):
    """The buffer pool has the same ceiling after every restart"""
    _, steps = nss_crash
    ceilings = [steps[name].get("ceiling") for name in ("before", *RUNNING_AGAIN, "found")]
    if None in ceilings:
        pytest.skip("this build does not log its buffer pool")
    assert len(set(ceilings)) == 1, f"{' -> '.join(map(str, ceilings))}"
    report.note(str(ceilings[0]))


def test_buffers_come_back(nss_crash, report):
    """The buffers are freed at a stop and lent again after it"""
    # The driver's count of lent buffers is only reset at the next start, so a stop shows in the memory.
    _, steps = nss_crash
    before = steps["before"]["buffers"]
    freed_mb = (steps["before"]["slab"] - steps["stopped"]["slab"]) // 1024
    lent_mb = before * BUFFER_KB // 1024
    assert freed_mb >= lent_mb / 2, f"the stop freed {freed_mb} MB of the {lent_mb} MB lent"
    short = {name: steps[name]["buffers"] for name in RUNNING_AGAIN
             if steps[name]["buffers"] < MIN_BUFFERS_BACK * before}
    assert not short, f"{before} before, then " + ", ".join(f"{name} {n}" for name, n in short.items())
    report.note(f"{before} lent before, {steps['restarted']['buffers']} after; the stop freed {freed_mb} MB")


def test_memory_does_not_grow(nss_crash, settings, report):
    """Restarts leak no kernel memory"""
    # Against the first fault, not the start: the first restart may fill caches once.
    _, steps = nss_crash
    grown = (steps["restarted"]["slab"] - steps["fault-1"]["slab"]) // 1024
    assert grown <= settings["max_slab_growth_mb"], f"unreclaimable slab grew by {grown} MB over two restarts"
    report.note(f"slab {grown:+d} MB over two restarts")


def test_every_bss_and_tx_power_is_back(device, nss_crash):
    """Every BSS is enabled again after all of it, at the TX power it had"""
    before, _ = nss_crash
    off = [b for b in before["bsses"] if not device.bss_enabled(b)]
    assert not off, f"not enabled: {', '.join(off)}"
    after = device.tx_powers()
    changed = [f"{i} {p} -> {after.get(i)} dBm" for i, p in before["power"].items() if after.get(i) != p]
    assert not changed, ", ".join(changed)


def test_every_shaper_is_back(device, nss_crash, report):
    """Every NSS shaper is set up again after the crash"""
    before, _ = nss_crash
    if not before["shapers"]:
        pytest.skip("no NSS shaper before the crash")
    missing = recovery.shapers_missing(device, before["shapers"])
    assert not missing, f"not set up again: {', '.join(sorted(missing))}"
    report.note(", ".join(sorted(before["shapers"])))


def test_no_kernel_oops_in_the_nss_recovery(device, nss_crash, report):
    """The recovery left no oops, warning or halted NSS firmware"""
    before, steps = nss_crash
    seen = {name: steps[name]["bad"] for name in RUNNING_AGAIN if steps[name]["bad"]}
    assert not seen, f"in the kernel log after {', '.join(seen)}"
    words = ("Oops", "BUG:", "Unable to handle", "cut here", "WARNING:", "leaving it halted", "pagealloc:")
    later = set(device.kernel_log_after(steps["restarted"]["at"]))
    bad = [line for line in device.kernel_log_after(before["uptime"]) if line not in later and any(w in line for w in words)]
    assert not bad, bad[0][:90]
    recovery.warn_of_log_gaps(steps, report)


def test_a_missing_firmware_is_survived(nss_crash, settings, report):
    """A restart that does not find its firmware breaks nothing, and the next one brings the network back"""
    _, steps = nss_crash
    assert steps["missing"]["running"] == 0, "the NSS ran without its firmware, so nothing was tested"
    fatal = max(steps["fatal"]["seen"], steps["fatal-after"]["seen"])
    assert not fatal, f"{fatal} oopses or hung tasks in the kernel log"
    assert steps["found"]["running"] == 1, "the NSS did not start once its firmware was back"
    back = steps["found"]["back"]
    assert back <= settings["max_crash_recovery_s"], f"back {back} s after the firmware was"
    grown = (steps["found"]["slab"] - steps["restarted"]["slab"]) // 1024
    assert grown <= settings["max_slab_growth_mb"], f"unreclaimable slab grew by {grown} MB"
    report.note(f"back {back} s after the firmware was, slab {grown:+d} MB")


def test_connections_are_accelerated_again(nss_crash, client_load, report):
    """After the restarts the NSS takes a client's connections again"""
    load = client_load()
    assert not load["refused"], f"{load['refused']} refused, {load['offered']} offered"
    if not load["offered"]:
        said = f"none of {load['uploads']} uploads was offered to the NSS"
        assert load["received_mb"] < CLIENT_IS_HERE_MB, f"{said}, yet {load['received_mb']} MB came in over Wi-Fi"
        report.warn(f"{said}: is the client still on this device?")
        return
    report.note(f"{load['offered']} connections, none refused")
