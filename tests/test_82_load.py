"""Load from a Wi-Fi client"""

# Run with `make load`. It uploads up to a few GB from the client.

import time

import pytest

from devtest.vlan_names import RenamedVlans

pytestmark = pytest.mark.load

CLIENT_IS_HERE_MB = 100  # the stations sent this much during the load, so it did come through this device


def test_nss_takes_every_connection_of_a_loaded_client(settings, client_load, report):
    """The NSS refuses no connection while a client opens hundreds of them"""
    load = client_load()
    assert not load["refused"], f"{load['refused']} refused, {load['offered']} offered"
    if load["offered"] < settings["load_min_connections"]:
        said = f"only {load['offered']} connections were offered to the NSS for {load['uploads']} uploads"
        assert load["received_mb"] < CLIENT_IS_HERE_MB, f"{said}, yet {load['received_mb']} MB came in over Wi-Fi"
        pytest.skip(f"{said}: is the client on this device?")
    assert load["succeeded"], f"none of {load['uploads']} uploads finished; does load_url answer?"
    report.note(f"{load['offered']} connections, none refused; "
                f"{load['succeeded']} of {load['uploads']} uploads done")


def vlan_of(device, mac):
    """The dynamic VLAN hostapd gave the client, 0 for none, or None while it is on no access point here."""
    for bss in device.bss_configs:
        vid = device.bss_client_vlans(bss).get(mac)
        if vid is not None:
            return vid
    return None


def wait_until(true, seconds):
    deadline = time.monotonic() + seconds
    while not (found := true()) and time.monotonic() < deadline:
        time.sleep(3)
    return found


@pytest.fixture
def renamed_vlans(device, settings):
    """The client's VLAN interfaces under names without a number, and back."""
    mac = settings["client_mac"].lower()
    if not mac:
        pytest.skip("the client's Wi-Fi MAC is not given (client_mac)")
    if not wait_until(lambda: vlan_of(device, mac) is not None, settings["client_wait_s"]):
        pytest.skip(f"the client {mac} is not on this device")
    vid = vlan_of(device, mac)
    if not vid:
        pytest.skip(f"the client {mac} is on no dynamic VLAN")
    renamed = RenamedVlans(device, vid)
    try:
        wrong = renamed.rename()
        assert not wrong, wrong
        yield renamed
    finally:
        still_wrong = renamed.put_back()
    assert not still_wrong, still_wrong


def test_a_vlan_interface_needs_no_number_in_its_name(device, settings, renamed_vlans, client_load, report):
    """A client's connections are accelerated on a VLAN interface with no number in its name"""
    mac, names = settings["client_mac"].lower(), renamed_vlans.names.values()
    log = device.uptime_s()

    def its_interface():
        return next((name for name in names if device.station_on(name, mac)), None)
    interface = wait_until(its_interface, settings["client_wait_s"])
    assert interface, f"the client did not come to {' or '.join(names)}"
    load = client_load()
    refused_node = [line for line in device.kernel_log_after(log) if "NSS node for" in line]
    assert not refused_node, refused_node[-1].split("] ", 1)[-1]
    if not its_interface():
        pytest.skip(f"the client left {interface} during the load")
    assert load["offered"] >= settings["load_min_connections"], \
        f"only {load['offered']} connections were offered to the NSS for {load['uploads']} uploads"
    assert not load["refused"], f"{load['refused']} refused, {load['offered']} offered"
    report.note(f"VLAN {renamed_vlans.vid} as {interface}: {load['offered']} connections, none refused")
