"""Dynamic VLANs"""

import pytest


@pytest.fixture(scope="module")
def vlans(device):
    found = device.bss_vlans()
    if not found:
        pytest.skip("no BSS has dynamic VLANs")
    return found


def test_every_vlan_interface_is_up_in_a_bridge(device, vlans, report):
    """Every dynamic VLAN interface is up and in a bridge"""
    problems = []
    count = 0
    for bss, by_vid in vlans.items():
        for vid, interface in by_vid.items():
            count += 1
            if not device.interface_up(interface):
                problems.append(f"{interface} down")
            elif not device.bridge_of(interface):
                problems.append(f"{interface} in no bridge")
    assert not problems, ", ".join(problems)
    report.note(f"{count} interfaces")


def test_one_bridge_per_vlan(device, vlans):
    """Each VLAN's interfaces share one bridge, and no two VLANs share it"""
    bridges_by_vid = {}
    for by_vid in vlans.values():
        for vid, interface in by_vid.items():
            bridges_by_vid.setdefault(vid, set()).add(device.bridge_of(interface))
    split = [f"VLAN {vid}: {', '.join(sorted(map(str, b)))}"
             for vid, b in bridges_by_vid.items() if len(b) > 1]
    assert not split, f"split across bridges: {'; '.join(split)}"
    vids_by_bridge = {}
    for vid, bridges in bridges_by_vid.items():
        for bridge in bridges:
            vids_by_bridge.setdefault(bridge, []).append(vid)
    shared = [f"{bridge}: {vids}" for bridge, vids in vids_by_bridge.items() if len(vids) > 1]
    assert not shared, f"VLANs mixed in one bridge: {'; '.join(shared)}"


def test_every_vlan_bridge_has_a_way_out(device, vlans):
    """Every VLAN bridge has a port besides its Wi-Fi clients' interfaces"""
    wifi_interfaces = {i for by_vid in vlans.values() for i in by_vid.values()}
    bridges = {device.bridge_of(i) for i in wifi_interfaces} - {None}
    closed = []
    for bridge in sorted(bridges):
        others = [p for p in device.bridge_ports(bridge) if p not in wifi_interfaces]
        if not others:
            closed.append(bridge)
    assert not closed, f"only Wi-Fi ports in {', '.join(closed)}"


def test_every_client_is_on_its_vlan(device, vlans, report):
    """Every client is on the VLAN interface and bridge of the VLAN hostapd gave it"""
    checked, wrong = 0, []
    for bss, by_vid in vlans.items():
        for mac, vid in device.bss_client_vlans(bss).items():
            if vid == 0:
                continue
            checked += 1
            interface = by_vid.get(vid)
            if not interface:
                wrong.append(f"{mac}: VLAN {vid} has no interface on {bss}")
            elif not device.station_on(interface, mac):
                wrong.append(f"{mac}: VLAN {vid}, not on {interface}")
    if not checked:
        pytest.skip("no client on a dynamic VLAN")
    assert not wrong, "; ".join(wrong)
    report.note(f"{checked} clients")
