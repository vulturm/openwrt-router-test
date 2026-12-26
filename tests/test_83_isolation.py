"""Isolation of clients"""

# Run with `make wds`. The second router's unused radio plays two clients of a dynamic VLAN.

import pytest

from devtest.two_stations import TwoStations, find_network

pytestmark = pytest.mark.wds

EVERYONE = "ff:ff:ff:ff:ff:ff"


@pytest.fixture
def stations(device, settings, connect_to):
    if not settings["wds_peer"]:
        pytest.skip("no second router named (wds_peer)")
    router = connect_to(settings["wds_peer"])
    network = find_network(device, router)
    if not network:
        pytest.skip("no dynamic VLAN with a passphrase on a band where the second router has an unused radio")
    pair = TwoStations(device, router, network)
    try:
        pair.join()
        yield pair
    finally:
        wrong = pair.put_back()
    assert not wrong, wrong


def test_isolation_holds_on_a_dynamic_vlan(stations, report):
    """Two clients of one dynamic VLAN reach each other without isolation, and not with it"""
    share = {}
    for isolated in (False, True):
        stations.isolate(isolated)
        share[isolated] = {"unicast": stations.share_received(stations.macs[1]),
                           "broadcast": stations.share_received(EVERYONE)}
    lost = [kind for kind, percent in share[False].items() if percent < 50]
    assert not lost, f"without isolation the {' and '.join(lost)} did not arrive: {share[False]}"
    leaked = {kind: percent for kind, percent in share[True].items() if percent > 10}
    assert not leaked, "isolated, yet it got " + ", ".join(f"{p}% of the {kind}" for kind, p in leaked.items())
    report.note(f"VLAN {stations.network['vid']}: {share[False]['unicast']}% of the unicast and "
                f"{share[False]['broadcast']}% of the broadcast arrived, isolated "
                f"{share[True]['unicast']}% and {share[True]['broadcast']}%")
