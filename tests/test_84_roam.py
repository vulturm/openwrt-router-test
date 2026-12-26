"""A Wi-Fi client moves to another access point and comes back"""

# Run with `make roam`. The client needs another access point of the same network in range.

import re
import subprocess
import time

import pytest

from devtest.refusal import Refusal
from devtest.stream import ClientStream, longest_silence
from devtest.waiting import wait_until

pytestmark = pytest.mark.roam

FOLLOWS_S = 5
SETTLE_S = 75
BACK_S = 300


def bss_of(device, mac):
    return next((bss for bss in device.bss_configs
                 if re.search(r"^flags=.*\[ASSOC\]", device.sh(f"hostapd_cli -i {bss} sta {mac}"), re.M)), None)


def bridge_entries(device, mac):
    """(port, whether it is permanent) of each bridge table entry of the client."""
    return [(re.search(r"dev (\S+)", line).group(1), "permanent" in line)
            for line in device.lines(f"bridge fdb show | grep -i '^{mac} '")]


def client_ports(device):
    """The Wi-Fi interfaces that serve clients. A client that roamed may be behind the uplink or a 4-address station."""
    wireless = device.lines("ls -d /sys/class/net/*/phy80211 | cut -d/ -f5")
    return set(wireless) - {device.uplink} - set(device.wds_station_interfaces().values())


@pytest.fixture
def client(device, settings):
    mac = settings["client_mac"].lower()
    if not settings["client"] or not mac:
        pytest.skip("no Wi-Fi client named (client, client_mac)")
    if not device.ok("command -v bridge"):
        pytest.skip("the device has no `bridge` command (package ip-bridge)")
    if not wait_until(lambda: bss_of(device, mac), settings["client_wait_s"]):
        pytest.skip(f"the client {mac} is not on this device")
    return mac


@pytest.fixture
def refusal(device, client):
    refused = Refusal(device, client)
    if refused.overruled_by():
        pytest.skip(f"the client is in the accept list of {', '.join(refused.overruled_by())}, so it cannot be sent away")
    yield refused
    refused.lift()


def send_away(device, mac, refusal):
    """Ask the client to roam, then refuse it here: a client close by ignores the request. True once it is gone."""
    device.sh(f"hostapd_cli -i {bss_of(device, mac)} bss_tm_req {mac} abridged=1")
    wait_until(lambda: not bss_of(device, mac), FOLLOWS_S)
    assert refusal.start(), "could not refuse the client"
    return wait_until(lambda: not bss_of(device, mac), FOLLOWS_S)


def answers(client):
    try:
        return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", client, "true"],
                              capture_output=True, timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def test_a_client_that_roams_away_and_back_keeps_its_network(device, settings, client, refusal, report):
    """A client that moves to another access point and back leaves nothing stale here"""
    with ClientStream(settings["client"]) as stream:
        if not wait_until(stream.flowing, 15):
            pytest.skip(f"{settings['client']} sends nothing")
        before = bridge_entries(device, client)
        if not before:
            pytest.skip("the client is not in the bridge table, so nothing can go stale there")
        time.sleep(5)
        asked = time.monotonic()
        assert send_away(device, client, refusal), "the client is still here after it was refused"
        left = time.monotonic()
        resumed = wait_until(lambda: stream.flowing() and time.monotonic() - left > 5, SETTLE_S)
        silence = longest_silence(stream.arrivals, asked, time.monotonic())
        closed = stream.ended()
    away = bridge_entries(device, client)
    stayed_away = not bss_of(device, client)

    refusal.lift()
    returned = wait_until(lambda: bss_of(device, client), BACK_S)
    back_at = time.monotonic()
    works = returned and wait_until(lambda: answers(settings["client"]), 30)
    works_after = time.monotonic() - back_at

    report.note(f"bridge entries before {before}, away {away}; open connection silent for {silence:.1f} s"
                f"{' and closed' if closed else ''}")
    if not stayed_away:
        pytest.skip("the client came back although it was refused")
    if resumed or closed:
        stale = sorted({port for port, _ in away} & client_ports(device))
        assert not stale, f"after the client left, its address is still on {', '.join(stale)}"
    assert resumed, f"the open connection did not come back within {SETTLE_S} s of the move"
    if not returned:
        pytest.skip(f"moved away in good order, did not come back within {BACK_S} s")
    assert works, "the client is back here, but does not answer"
    report.note(f"back here, answers after {works_after:.0f} s")
