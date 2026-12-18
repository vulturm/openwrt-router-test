"""Wi-Fi control: what a management agent on the AP reads and drives"""

import pytest

BSS_METHODS = ("get_clients", "del_client", "rrm_nr_set", "rrm_nr_list",
               "rrm_beacon_req", "bss_transition_request", "bss_mgmt_enable")
CLIENT_FIELDS = ("signal", "tx bitrate", "rx bitrate", "tx retries", "tx failed",
                 "inactive time", "connected time")
CHANNEL_TIMES = ("channel active time", "channel busy time", "channel transmit time")


@pytest.fixture(scope="module")
def bsses(device):
    found = device.bsses()
    assert found, "hostapd has no BSS"
    return found


def test_every_bss_takes_requests_over_ubus(device, bsses, report):
    """Every BSS takes 802.11k/v and client requests over ubus"""
    missing = []
    for bss in bsses:
        methods = device.bss_ubus_methods(bss)
        for method in BSS_METHODS:
            if method not in methods:
                missing.append(f"{bss} {method}")
    assert not missing, f"missing: {', '.join(missing)}"
    report.note(f"{len(BSS_METHODS)} methods on {len(bsses)} BSSes")


def test_every_bss_control_socket_answers(device, bsses):
    """Every BSS's hostapd control socket answers"""
    silent = [bss for bss in bsses if not device.bss_control_answers(bss)]
    assert not silent, f"no answer from {', '.join(silent)}"


def test_every_bss_reports_its_channel_time(device, bsses):
    """Every BSS reports active, busy and transmit time on its channel"""
    missing = []
    for bss in bsses:
        survey = device.operating_channel_survey(bss)
        if not survey:
            missing.append(f"{bss} (no channel in use)")
            continue
        for name in CHANNEL_TIMES:
            if name not in survey:
                missing.append(f"{bss} {name}")
    assert not missing, f"missing: {', '.join(missing)}"


def test_every_client_has_link_statistics(device, report):
    """Every client has signal, bitrates, retries and times in its station dump"""
    clients = device.client_station_dumps()
    if not clients:
        pytest.skip("no client associated")
    missing = []
    for mac, fields in clients.items():
        absent = [name for name in CLIENT_FIELDS if name not in fields]
        if absent:
            missing.append(f"{mac} ({', '.join(absent)})")
    assert not missing, f"missing: {'; '.join(missing)}"
    report.note(f"{len(clients)} clients")


def test_regulatory_country_is_set(device, report):
    """A regulatory country is set, not the world domain"""
    country = device.regulatory_country()
    assert country, "iw reg get names no country"
    assert country != "00", "world domain: channels and power are at their most restricted"
    report.note(country)


def test_firewall_and_shaping_tools_answer(device):
    """nftables and tc answer"""
    assert device.ok("nft list tables >/dev/null"), "nft list tables failed"
    assert device.ok("tc qdisc show >/dev/null"), "tc qdisc show failed"
