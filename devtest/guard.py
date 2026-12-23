"""A guard on the device that reboots it when a check leaves it without its network.

A device reached over its own Wi-Fi uplink is cut off when a check breaks that
uplink. The guard is a process of its own, so it also works when the check's
script hangs. It cannot help a kernel that has stopped: that takes a hardware
watchdog or the power plug.
"""

import time

import pytest

SCRIPT_PATH = "/tmp/devtest-guard.sh"
PID = "/tmp/devtest-guard.pid"
STEP = "/tmp/devtest-step"
FAILED = "/root/devtest-failed.log"
SILENCE_S = 300        # the gateway has not answered for this long: reboot
LIFE_S = 1800          # the guard leaves by itself after this, once the gateway answers
MAX_AWAY_S = 900

# Run as: sh guard.sh GATEWAY. A new guard replaces the last one through the PID file.
SCRIPT = r"""
trap '' TERM HUP
echo $$ > "$PID"

seconds() {
    cut -d. -f1 /proc/uptime
}

save_logs() {
    { echo "the network did not come back after $(cat "$STEP")"
      cat /tmp/devtest-*.part
      dmesg
      logread
    } > "$FAILED" 2>/dev/null
    sync
}

started=$(seconds)
answered=$started
while [ "$(cat "$PID" 2>/dev/null)" = $$ ]; do
    if ping -c1 -W1 "$1" >/dev/null 2>&1; then
        answered=$(seconds)
        if [ $((answered - started)) -ge "$LIFE_S" ]; then
            break
        fi
    elif [ $(( $(seconds) - answered )) -ge "$SILENCE_S" ]; then
        # In the background: a hung disk or init must not keep the last line from running.
        save_logs &
        sleep "$GRACE_S"
        reboot &
        sleep "$GRACE_S"
        echo b > "$SYSRQ"
        exit
    fi
    sleep "$EVERY_S"
done
# Not when the PID file is gone or names a new guard: whoever did that owns the files.
if [ "$(cat "$PID" 2>/dev/null)" = $$ ]; then
    rm -f "$PID" "$STEP" "$SELF"
fi
"""


def script(pid=PID, step=STEP, failed=FAILED, self_path=SCRIPT_PATH, sysrq="/proc/sysrq-trigger",
           silence_s=SILENCE_S, life_s=LIFE_S, grace_s=30, every_s=5):
    settings = {"PID": pid, "STEP": step, "FAILED": failed, "SELF": self_path, "SYSRQ": sysrq,
                "SILENCE_S": silence_s, "LIFE_S": life_s, "GRACE_S": grace_s, "EVERY_S": every_s}
    return "".join(f"{name}={value}\n" for name, value in settings.items()) + SCRIPT


def start(device, gateway, step):
    """Start the guard on the device, or fail so that nothing runs without it."""
    if not gateway or device.ping_loss(gateway, 3) == 100:
        pytest.fail("the gateway does not answer, so the guard would reboot a healthy device")
    copied = device.ok(f"rm -f {PID} {FAILED}; echo '{step}' > {STEP}; "
                       f"cat > {SCRIPT_PATH} <<'END'\n{script()}\nEND\nsh -n {SCRIPT_PATH}")
    running = copied and device.ok(f"setsid sh {SCRIPT_PATH} {gateway} >/dev/null 2>&1 </dev/null & "
                                   f"sleep 1; kill -0 $(cat {PID})")
    if not running:
        pytest.fail("the guard did not start on the device, so nothing that may cut it off was run")


def reboot_reason(device, boot_before):
    """Why the device rebooted since `boot_before`, or None if it did not. Raises RuntimeError without a network."""
    if device.boot_id() in ("", boot_before):
        return None
    why = device.sh(f"head -1 {FAILED} 2>/dev/null")
    if why:
        return f"{why}; see {FAILED} on the device"
    return "the device rebooted on its own (a kernel crash? see /sys/fs/pstore)"


def stop(device, boot_before):
    """Once the device answers, stop the guard and clear /tmp; returns why the device rebooted meanwhile, or None."""
    deadline = time.monotonic() + MAX_AWAY_S
    while time.monotonic() < deadline:
        try:
            if device.ok(f"rm -f {PID} /tmp/devtest-*"):
                return reboot_reason(device, boot_before)
        except RuntimeError:
            pass  # testinfra raises when SSH cannot connect: the network is still down
        time.sleep(4)
    return f"the device has not answered for {MAX_AWAY_S // 60} minutes"
