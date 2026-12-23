"""Hosts behind 4-address (WDS) links"""

import re

import pytest

OWN_ADDRESS = "received packet on .* with own address as source address"
MAX_ECHOES = 3          # a roam may let one through; lldpd alone sends one every 30 s when the filter is broken
RECENT_S = 600
FIRST_FRAME_S = 30


@pytest.fixture(scope="module")
def table(device):
    found = device.wds_table()
    if found is None:
        pytest.skip("this build has no table of hosts behind 4-address links")
    return found


def test_every_host_was_entered(table, report):
    """Every host behind a 4-address link went into the table"""
    counters = table["counters"]
    failed = {name: counters[name] for name in ("refused", "wmi_failed", "no_room") if counters.get(name)}
    assert table["used"] < table["room"], f"the table is full, {table['used']} hosts"
    if failed:
        # A restart of the firmware may cost one; test_70_counters fails when it still happens.
        report.warn("since boot: " + ", ".join(f"{name} {n}" for name, n in failed.items()))
        return
    # A refused map leaves the host reachable: the firmware still knows it by its last index.
    report.note(f"{table['used']} of {table['room']} entries, {counters.get('map_refused', 0)} maps refused")


def test_own_frames_do_not_come_back(device, report):
    """The bridge does not get the device's own frames back"""
    if not device.uplink:
        pytest.skip("no wireless uplink")
    seen = device.dmesg(OWN_ADDRESS)
    recent = [line for line in device.kernel_log_after(device.uptime_s() - RECENT_S) if re.search(OWN_ADDRESS, line)]
    assert len(recent) <= MAX_ECHOES, \
        f"{len(recent)} times in the last {RECENT_S // 60} minutes, last: {recent[-1][:90]}"
    if seen:
        report.warn(f"{len(seen)} times since boot")


def test_every_four_address_station_has_its_interface(device, report):
    """Every station of a 4-address access point has its own interface in a bridge"""
    access_points = [bss for bss, config in device.bss_configs.items() if config.get("wds_sta") == "1"]
    if not access_points:
        pytest.skip("no access point takes 4-address stations")
    stations = [(bss, *station) for bss in access_points for station in device.bss_stations(bss)]
    if not stations:
        pytest.skip("no station on a 4-address access point")
    own = device.wds_station_interfaces()
    silent = []
    for bss, mac, connected_s in stations:
        interface = own.get(mac)
        if interface:
            assert device.bridge_of(interface), f"{interface} of {mac} is in no bridge"
        elif connected_s > FIRST_FRAME_S:
            silent.append(f"{mac} on {bss} for {connected_s} s")
    if silent:
        # hostapd makes the interface at the first 4-address frame; a plain client never sends one.
        report.warn("without an interface of its own: " + ", ".join(silent))
    else:
        report.note(f"{len(stations)} stations")
