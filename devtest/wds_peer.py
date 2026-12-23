"""A second OpenWrt device whose 4-address uplink is moved onto the device under test for a while."""

import re
import time

import pytest

PIN_PATH = "/tmp/devtest-pin.sh"
PIN_PID = "/tmp/devtest-pin.pid"
PIN_LIFE_S = 1200       # the peer frees itself after this, whatever happened to the tests
LOST_S = 60             # and after this long without the pinned access point, which may have rebooted
MOVE_S = 120
TEST_HOST = "dtest0"

# Run as: sh pin.sh UPLINK BSSID SSID FREQUENCY, detached, because the SSH session runs over the link it moves.
PIN = r"""
ask() {
    ubus call "wpa_supplicant.$1" control "{\"command\":\"$2\"}"
}

# The network's number changes each time the pin makes the station associate again.
pin() {
    network=$(ask "$uplink" LIST_NETWORKS | grep -o '\\n[0-9]*\\t' | head -1 | tr -dc 0-9)
    ask "$uplink" "BSSID $network $1"
}

# Not done until wpa_supplicant shows it: a pin left behind would cut the peer off once this device is gone.
unpin() {
    tries=0
    while [ $tries -lt 100 ]; do
        pin 00:00:00:00:00:00
        if networks=$(ask "$uplink" LIST_NETWORKS) && ! echo "$networks" | grep -q "$target"; then
            break
        fi
        tries=$((tries + 1))
        sleep 3
    done
}

connected() {
    iw dev "$uplink" link | grep -q "^Connected to $1"
}

# On a radar channel the peer only listens, so one scan often misses the beacon.
roam() {
    tries=0
    while [ $tries -lt 15 ] && ! connected "$1"; do
        if iw dev "$uplink" scan freq "$2" ap-force ssid "$ssid" 2>/dev/null | grep -q "$1"; then
            ask "$uplink" "ROAM $1"
            sleep 6
        fi
        tries=$((tries + 1))
        sleep 2
    done
}

seconds() {
    cut -d. -f1 /proc/uptime
}

trap '' HUP
echo $$ > "$PID"
uplink=$1 target=$2 ssid=$3
home=$(iw dev "$uplink" link | sed -n 's/^Connected to \([0-9a-f:]*\).*/\1/p')
home_frequency=$(iw dev "$uplink" link | sed -n 's/^[[:space:]]*freq: \([0-9]*\).*/\1/p')
started=$(seconds)
seen=$started
if ! connected "$target"; then
    roam "$target" "$4"
fi
if connected "$target"; then
    pin "$target"
    while [ "$(cat "$PID" 2>/dev/null)" = $$ ]; do
        now=$(seconds)
        if connected "$target"; then
            seen=$now
        fi
        if [ $((now - seen)) -ge "$LOST_S" ] || [ $((now - started)) -ge "$LIFE_S" ]; then
            break
        fi
        sleep 2
    done
    unpin
    sleep 8
fi
if [ -n "$home" ] && ! connected "$home"; then
    roam "$home" "$home_frequency"
fi
rm -f "$PID" "$SELF"
"""


def pin_script(pid=PIN_PID, self_path=PIN_PATH, lost_s=LOST_S, life_s=PIN_LIFE_S):
    return f"PID={pid}\nSELF={self_path}\nLOST_S={lost_s}\nLIFE_S={life_s}\n{PIN}"


def patiently(ask, seconds=MOVE_S):
    """Ask something of the peer whose link may be moving; None when it stays away."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            return ask()
        except RuntimeError:
            time.sleep(3)  # testinfra raises when SSH cannot connect
    return None


def let_go(router):
    """End the pin script of this run or of one that was interrupted; True once it has cleaned up."""
    patiently(lambda: router.sh(f"rm -f {PIN_PID}"))
    deadline = time.monotonic() + MOVE_S
    while time.monotonic() < deadline:
        if patiently(lambda: router.ok(f"test ! -e {PIN_PATH}"), 10):
            return True
        time.sleep(3)
    return False


class WdsPeer:
    """The WDS peer, seen from the tests: its own Device, and where the device under test has it."""

    def __init__(self, device, router, access_point):
        self.device, self.router, self.access_point = device, router, access_point
        self.mac = router.sh(f"cat /sys/class/net/{router.uplink}/address")
        self.address = router.sh("echo $SSH_CONNECTION").split()[2]
        self.bridge = router.bridge_of(router.uplink)
        self.home = router.uplink_peer()

    def patiently(self, ask, seconds=MOVE_S):
        return patiently(ask, seconds)

    def on_device(self):
        return self.device.ok(f"hostapd_cli -i {self.access_point['interface']} sta {self.mac} | grep -q AUTHORIZED")

    def wait_on_device(self, seconds):
        """Seconds until the peer is authorized on the device and answers a ping, or None."""
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            if self.on_device() and self.device.ping_loss(self.address, 2) == 0:
                return round(time.monotonic() - started)
            time.sleep(1)
        return None

    def move_here(self):
        """Move the peer onto the device and hold it there."""
        point = self.access_point
        started = self.router.ok(
            f"cat > {PIN_PATH} <<'END'\n{pin_script()}\nEND\nsh -n {PIN_PATH} && "
            f"(setsid sh {PIN_PATH} {self.router.uplink} {point['bssid']} '{point['ssid']}' {point['frequency']} "
            ">/dev/null 2>&1 </dev/null &)")
        if not started:
            pytest.fail("could not start the move on the peer")
        deadline = time.monotonic() + MOVE_S
        here = False
        while not here and time.monotonic() < deadline:
            here = self.wait_on_device(20) is not None and \
                self.patiently(self.pinned, 20)
        # Setting the pin makes the peer associate once more.
        time.sleep(3)
        if not here or self.wait_on_device(30) is None:
            self.release()
            pytest.fail(f"the peer did not come to {point['interface']} within {MOVE_S} s")

    def pinned(self):
        """True while the peer's supplicant may only use the device's access point. Raises RuntimeError without it."""
        return self.router.ok(f"ubus call wpa_supplicant.{self.router.uplink} control "
                              f"'{{\"command\":\"LIST_NETWORKS\"}}' | grep -q {self.access_point['bssid']}")

    def release(self):
        """Let the peer go back where it was; returns what is wrong when it did not, or None."""
        if not let_go(self.router):
            return f"the peer is still held; it frees itself within {PIN_LIFE_S // 60} minutes"
        if self.patiently(self.pinned) is not False:
            return f"the peer may still be pinned to {self.access_point['bssid']}: check it with wpa_cli list_networks"
        if self.home != self.access_point["bssid"] and self.router.uplink_peer() == self.access_point["bssid"]:
            return f"the peer is free, but stayed on the device; it came from {self.home}"
        return None

    def add_host(self, mac, address=None):
        """A made-up host behind the peer: one end of a veth pair whose other end is in the peer's bridge."""
        assert self.router.ok(f"""
            ip link add {TEST_HOST} type veth && ip link set {TEST_HOST} address {mac} &&
            for port in /sys/class/net/*; do
                if [ "$(cat "$port/ifindex")" = "$(cat /sys/class/net/{TEST_HOST}/iflink)" ]; then
                    peer=$(basename "$port")
                fi
            done
            for port in {TEST_HOST} "$peer"; do echo 1 > "/proc/sys/net/ipv6/conf/$port/disable_ipv6"; done
            ip link set "$peer" master {self.bridge} && ip link set "$peer" up && ip link set {TEST_HOST} up
            """), "could not add a host behind the peer"
        if address:
            assert self.router.ok(f"ip addr add {address} dev {TEST_HOST}"), "could not give that host an address"

    def remove_host(self):
        self.patiently(lambda: self.router.ok(f"ip link del {TEST_HOST} 2>/dev/null"))


def band(frequency):
    return 2 if frequency < 3000 else 5 if frequency < 5925 else 6


def access_point_for(device, ssid, peer_frequency):
    """{'interface', 'bssid', 'ssid', 'frequency'} of the device's access point with that SSID which takes
    4-address stations on the band the peer's uplink is on, or None."""
    for block in re.split(r"^\s*Interface ", device.sh("iw dev"), flags=re.M)[1:]:
        if not re.search(r"^\s*type AP$", block, re.M) or not re.search(rf"^\s*ssid {re.escape(ssid)}$", block, re.M):
            continue
        address = re.search(r"addr ([0-9a-f:]{17})", block)
        frequency = re.search(r"channel \d+ \((\d+) MHz", block)
        interface = block.split()[0]
        if address and frequency and band(int(frequency.group(1))) == band(peer_frequency) \
                and device.bss_configs.get(interface, {}).get("wds_sta") == "1":
            return {"interface": interface, "bssid": address.group(1), "ssid": ssid,
                    "frequency": int(frequency.group(1))}
    return None
