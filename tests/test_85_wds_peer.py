"""A 4-address station of the device"""

# Run with `make wds`. The peer's uplink is moved onto the
# device and held there, then let go where it was. The hosts are made up.

import random
import re
import subprocess
import time
from pathlib import Path

import pytest

from devtest import wds_peer

pytestmark = pytest.mark.wds

SUBNET = "10.254.254"
UPSTREAM_HOST, DEVICE, PEER, NOBODY = (f"{SUBNET}.{n}" for n in (1, 3, 4, 9))
RECONNECT_S = 60
AGE_S = 300             # ath11k drops a host that has been silent this long; it looks once a minute
AGE_MARGIN_S = 150


@pytest.fixture(scope="module")
def peer(device, settings, connect_to):
    if not settings["wds_peer"]:
        pytest.skip("no 4-address peer named (wds_peer)")
    if device.wds_table() is None:
        pytest.skip("this build has no table of hosts behind 4-address links")
    other = connect_to(settings["wds_peer"])
    if not wds_peer.let_go(other):
        pytest.fail("the peer is still held by an earlier run")
    link = other.sh(f"iw dev {other.uplink} link") if other.uplink else ""
    ssid = re.search(r"^\s*SSID: (.*)$", link, re.M)
    frequency = re.search(r"^\s*freq: (\d+)", link, re.M)
    if not ssid or not frequency:
        pytest.skip("the peer has no Wi-Fi uplink that is connected")
    access_point = wds_peer.access_point_for(device, ssid.group(1), int(frequency.group(1)))
    if not access_point:
        pytest.skip(f"no access point of the device takes 4-address stations for {ssid.group(1)} on the peer's band")
    moved = wds_peer.WdsPeer(device, other, access_point)
    moved.move_here()
    yield moved
    wrong = moved.release()
    if wrong:
        pytest.fail(wrong)


@pytest.fixture
def made_up_mac():
    return "02:5a:d5:" + ":".join(f"{random.randrange(256):02x}" for _ in range(3))


@pytest.fixture
def upstream_host(device, settings, made_up_mac):
    """A function that starts the same host on this machine's wired network."""
    started = []

    def start():
        source = Path(wds_peer.__file__).with_name("responder.py")
        route = subprocess.run(["ip", "route", "get", device.default_gateway()], capture_output=True, text=True)
        interface = route.stdout.split(" dev ", 1)[1].split()[0]
        command = [*settings["raw_python"].split(), interface, made_up_mac, UPSTREAM_HOST, "60"]
        host = subprocess.Popen(command, stdin=source.open(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        started.append(host)
        if host.stdout.readline().strip() != "ready":
            pytest.skip(f"no raw sockets on this machine (raw_python): {host.stderr.read().strip()[-90:]}")
    yield start
    for host in started:
        host.terminate()
        try:
            host.wait(timeout=15)
        except subprocess.TimeoutExpired:
            host.kill()


def test_a_host_that_moves_upstream_is_followed(device, peer, made_up_mac, upstream_host, report):
    """A host that moves from behind the peer to upstream is followed"""
    if not device.uplink:
        pytest.skip("the device has no wireless uplink to move it to")
    bridge = device.bridge_of(device.uplink)
    try:
        peer.add_host(made_up_mac, f"{SUBNET}.2/24")
        peer.router.sh(f"ping -c 3 -W 1 {NOBODY}")
        behind = device.wds_table()["entries"].get(made_up_mac)
        assert behind, "it was not learned behind the peer"
        assert behind["via"] == peer.mac and behind["downstream"], f"learned via {behind['via']}, not the peer"
    finally:
        peer.remove_host()
    upstream_host()
    try:
        assert device.ok(f"ip addr add {DEVICE}/24 dev {bridge}"), "could not add a test address"
        lost_here = device.ping_loss(UPSTREAM_HOST, 6)
        now = device.wds_table()["entries"].get(made_up_mac)
        assert peer.router.ok(f"ip addr add {PEER}/24 dev {peer.bridge}"), "could not add a test address"
        lost_there = peer.router.ping_loss(UPSTREAM_HOST, 6)
    finally:
        device.sh(f"ip addr del {DEVICE}/24 dev {bridge}; ip neigh flush to {SUBNET}.0/24")
        peer.router.sh(f"ip addr del {PEER}/24 dev {peer.bridge}; ip neigh flush to {SUBNET}.0/24")
    assert not (now and now["downstream"]), "it is still entered behind the peer"
    assert lost_here < 100, "the device cannot reach it upstream"
    assert lost_there < 100, "the peer cannot reach it through the device"
    report.note(f"{lost_here:g}% of pings lost from the device while it moved, {lost_there:g}% from the peer")


def test_the_peer_survives_reconnects(device, settings, peer, report):
    """The peer is reachable after every reconnect, and the table does not grow"""
    before, started = device.wds_table(), device.uptime_s()
    rounds = settings["wds_reconnects"]
    took = []
    for n in range(1, rounds + 1):
        device.sh(f"hostapd_cli -i {peer.access_point['interface']} deauthenticate {peer.mac}")
        time.sleep(3)
        back = peer.wait_on_device(RECONNECT_S)
        assert back is not None, f"round {n}: not back within {RECONNECT_S} s"
        took.append(back + 3)
        loss = device.ping_loss(peer.address, 10)
        assert loss == 0, f"round {n}: {loss:g}% of pings to the peer lost"
        peers = {e["peer"] for e in device.wds_table()["entries"].values() if e["via"] == peer.mac}
        assert len(peers) <= 1, f"round {n}: hosts still entered behind the peer's earlier associations"
    after = device.wds_table()
    grown = after["used"] - before["used"]
    assert grown < rounds, f"{grown} more entries after {rounds} reconnects"
    failed = {name: after["counters"][name] - before["counters"][name] for name in ("refused", "wmi_failed", "no_room")}
    assert not any(failed.values()), ", ".join(f"{name} +{n}" for name, n in failed.items() if n)
    bad = [line for line in device.kernel_log_after(started) if "cut here" in line]
    bad += device.firmware_crashes(started)
    assert not bad, bad[0][:90]
    report.note(f"{rounds} rounds, back after at most {max(took)} s, entries {before['used']} -> {after['used']}")


@pytest.mark.aging
def test_a_silent_host_stays_while_there_is_room(device, peer, made_up_mac, report):
    """A host that falls silent stays in the table while that is at most half full"""
    try:
        peer.add_host(made_up_mac, f"{SUBNET}.2/24")
        peer.router.sh(f"ping -c 2 -W 1 {NOBODY}")
        assert made_up_mac in device.wds_table()["entries"], "it was not learned behind the peer"
        started = time.monotonic()
        idle = 0
        while idle < AGE_S + AGE_MARGIN_S:
            assert time.monotonic() - started < 2 * (AGE_S + AGE_MARGIN_S), f"it is not idle, {idle} s at most"
            time.sleep(10)
            table = device.wds_table()
            if table["used"] > table["room"] // 2:
                pytest.skip(f"{table['used']} of {table['room']} entries: silent hosts are dropped")
            entry = table["entries"].get(made_up_mac)
            assert entry, f"it left after {idle} s of silence"
            idle = entry["idle"]
    finally:
        peer.remove_host()
    report.note(f"still there after {idle} s")
