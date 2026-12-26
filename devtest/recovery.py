"""Runs a script on the device that takes the device's own network down, and waits for its result.

The script runs detached, because the SSH session drops with the uplink. The
guard (devtest/guard.py) reboots the device when its network stays away.
"""

import time

import pytest

from devtest import guard
from devtest.waiting import wait_until

SHAPERS_BACK_S = 30  # whoever sets them up looks for the interface every few seconds

# More than 3 NSS errors in 10 minutes leave the NSS firmware halted, so crash
# tests keep this far apart; any crash tool can share /tmp/last-crash-test.
PAUSE_S = 630
LAST_CRASH = "/tmp/last-crash-test"
MAX_SILENCE_S = 900
LOG_STOPPED = "kernel-log-stopped"
GIVE_UP_S = 400         # a link that answers now and then keeps the guard quiet; past its 300 s all the same

# For the scripts: `mark_crash STEP` right before a crash, then `wait_network`,
# which sets $back, the seconds from the crash to the first of 20 pings in a row.
# Both end the script once the guard is gone: the tests were stopped, and nothing
# would bring the device back after another crash.
FUNCTIONS = r"""
seconds() {
    cut -d. -f1 /proc/uptime
}

stop_without_guard() {
    if [ ! -s "$GUARD" ]; then
        exit
    fi
}

# The sync: a kernel that panics leaves files still being written empty, such as an agent's saved state.
mark_crash() {
    stop_without_guard
    sync
    echo "$1" > "$STEP"
    seconds > /tmp/last-crash-test
    start=$(seconds)
}

wait_network() {
    answered=0
    while [ $answered -lt 20 ]; do
        stop_without_guard
        if [ $(( $(seconds) - start )) -ge "$GIVE_UP_S" ]; then
            back=$GIVE_UP_S
            break
        fi
        if ping -c1 -W1 "$GATEWAY" >/dev/null 2>&1; then
            if [ $answered = 0 ]; then
                back=$(( $(seconds) - start ))
            fi
            answered=$((answered + 1))
        else
            answered=0
        fi
        sleep 1
    done
}

# The kernel log without the lines the NSS firmware leaves when it crashes: up to a thousand, enough to
# push everything else out of dmesg.
follow_kernel_log() {
    mkfifo "$KERNEL_LOG.pipe"
    read_kernel_log > "$KERNEL_LOG.pipe" &
    follower=$!
    trap 'kill $follower; rm -f "$KERNEL_LOG.pipe"' EXIT
    awk '/^[0-9]/ {
        split($0, field, ",")
        number = field[2] + 0
        if (seen && number <= newest) next
        stamp = sprintf("[%d.%06d]", int(field[3] / 1000000), field[3] % 1000000)
        if (seen && number > newest + 1) print stamp " devtest: " number - newest - 1 " lines overwritten unread"
        seen = 1
        newest = number
        if ($0 !~ /;.*  fw\[[0-9]+\]/) print stamp " " substr($0, index($0, ";") + 1)
        fflush()
    }' < "$KERNEL_LOG.pipe" > "$KERNEL_LOG" &
}

# cat ends when the kernel overwrites the line it was about to read; a new one starts at the oldest line left.
read_kernel_log() {
    trap 'kill $reader; exit' TERM
    while :; do
        cat /dev/kmsg &
        reader=$!
        wait $reader
    done
}

# Wait until $KERNEL_LOG holds everything logged so far; leaves LOG_STOPPED in the result when it does not get there.
catch_up_kernel_log() {
    marks=$((marks + 1))
    echo "<7>devtest: mark $$-$marks." > /dev/kmsg
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        if grep -q "devtest: mark $$-$marks\." "$KERNEL_LOG"; then
            return
        fi
        sleep 1
    done
    echo "$LOG_STOPPED" >> "$RESULT.part"
}

# How many times since $start lines were lost before they could be read.
log_gaps() {
    since_start 'devtest: [0-9]+ lines overwritten unread'
}

# How many kernel log lines since $start match.
since_start() {
    grep -E "$1" "$KERNEL_LOG" | awk -v start="$start" 'substr($0, 2) + 0 >= start' | wc -l
}

# The longest the NSS firmware took to start again after it crashed since $start; empty when it did not crash.
nss_restart_s() {
    awk -v start="$start" '{ at = substr($0, 2) + 0 }
        at < start { next }
        /core [0-9]+ has crashed/ { crashed = at; longest += 0; seen = 1 }
        /core [0-9]+ booted/ && crashed { if (at - crashed > longest) longest = at - crashed; crashed = 0 }
        END { if (crashed) longest = 999; if (seen) printf "%d", longest + 0.5 }' "$KERNEL_LOG"
}

# Scan every channel on $SCAN_ON. That takes over a second, so the scans still run when this returns;
# $scanning is how many do, 0 if every radio refused.
start_scans() {
    pids=
    for bss in $SCAN_ON; do
        iw dev "$bss" scan ap-force >/dev/null 2>&1 &
        pids="$pids $!"
    done
    sleep 1
    scanning=0
    for pid in $pids; do
        if kill -0 "$pid" 2>/dev/null; then
            scanning=$((scanning + 1))
        fi
    done
}
"""


def scan_interfaces(bsses, uplink):
    """One BSS of every radio that does not carry the uplink."""
    first = {}
    for bss in sorted(bsses):
        first.setdefault(bss.partition("-")[0], bss)
    first.pop((uplink or "").partition("-")[0], None)
    return list(first.values())


def wait_since_last_crash(device):
    """Skip when the last crash test is too recent for another."""
    since = device.uptime_s() - int(device.sh(f"cat {LAST_CRASH} 2>/dev/null") or -PAUSE_S)
    if since < PAUSE_S:
        pytest.skip(f"the last crash test was {since} s ago; wait {PAUSE_S - since} s more")


def run_detached(device, name, gateway, script):
    """Run `script` on the device and return what it left in $RESULT."""
    path = f"/tmp/devtest-{name}"
    head = (f"GATEWAY={gateway}\nRESULT={path}.result\nSTEP={guard.STEP}\nKERNEL_LOG={path}.log\n"
            f"GUARD={guard.PID}\nGIVE_UP_S={GIVE_UP_S}\nLOG_STOPPED={LOG_STOPPED}\n"
            f"SCAN_ON='{' '.join(scan_interfaces(device.bsses(), device.uplink))}'\n")
    copied = device.ok(f"rm -f {path}.result {path}.result.part {path}.log {path}.log.pipe; "
                       f"cat > {path}.sh <<'END'\n{head}{FUNCTIONS}follow_kernel_log\n{script}\nEND\nsh -n {path}.sh")
    assert copied, "could not copy the script to the device"
    boot_before = device.boot_id()
    assert device.ok(f"setsid sh {path}.sh >/dev/null 2>&1 </dev/null &"), "could not start the script on the device"
    result = wait_result(device, name, boot_before)
    if LOG_STOPPED in result:
        pytest.fail("the copy of the kernel log stopped during the test, so what happened is not known")
    return result


def wait_result(device, name, boot_before):
    """What the script left in $RESULT; fails when the device rebooted instead, with the reason it saved."""
    result = f"/tmp/devtest-{name}.result"
    deadline = time.monotonic() + MAX_SILENCE_S
    while time.monotonic() < deadline:
        try:
            if device.ok(f"test -s {result}"):
                return device.sh(f"cat {result}")
            why = guard.reboot_reason(device, boot_before)
            if why:
                pytest.fail(why)
        except RuntimeError:
            pass  # testinfra raises when SSH cannot connect: the network is still down
        time.sleep(4)
    pytest.fail(f"no result after {MAX_SILENCE_S // 60} minutes")


def warn_of_log_gaps(steps, report):
    """Say so when the kernel log is incomplete: what is missing may be an oops."""
    gaps = [name for name, step in steps.items() if step.get("gaps")]
    if gaps:
        report.warn(f"kernel log lines were lost before they could be read, by: {', '.join(gaps)}")


def shapers_missing(device, before, seconds=SHAPERS_BACK_S):
    """The names in `before` that still have no NSS shaper after `seconds`."""
    wait_until(lambda: before <= set(device.nss_shapers()), seconds)
    return before - set(device.nss_shapers())


def parse_steps(text):
    """{'fault-1': {'back': 12, ...}} from lines of `step name=value ...`; a value that was not read is left out."""
    steps = {}
    for line in text.splitlines():
        step, *fields = line.split()
        pairs = (field.partition("=") for field in fields)
        steps[step] = {name: int(value) for name, _, value in pairs if value.isdigit()}
    return steps
