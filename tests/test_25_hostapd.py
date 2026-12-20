"""hostapd"""

import json
from collections import defaultdict

import pytest


@pytest.fixture(scope="module")
def bsses(device):
    found = device.bsses()
    if not found:
        pytest.skip("hostapd has no BSS")
    return found


@pytest.fixture(scope="module")
def by_ssid(device, bsses):
    """ssid -> its BSSes on this device, for the SSIDs served on more than one radio."""
    groups = defaultdict(list)
    for bss in bsses:
        groups[device.bss_ssid(bss)].append(bss)
    return {ssid: group for ssid, group in groups.items() if len(group) > 1}


def is_ft(akms):
    return any(a.startswith("FT-") for a in akms)


def test_hostapd_answers_on_every_bss(device, bsses):
    """hostapd answers on every BSS's control socket"""
    silent = [b for b in bsses if device.sh(f"hostapd_cli -i {b} ping") != "PONG"]
    assert not silent, f"no answer from {', '.join(silent)}"


def test_one_ssid_has_one_security(device, by_ssid, report):
    """An SSID offers the same security on every radio"""
    # A client roams between the radios of one SSID; if they differ in AKMs,
    # PMF or mobility domain, a fast roam is refused or the client stays put.
    if not by_ssid:
        pytest.skip("no SSID is served on more than one radio")
    differ = []
    for ssid, group in by_ssid.items():
        shapes = {b: (frozenset(device.bss_key_mgmt(b)), device.bss_pmf(b),
                      device.bss_configs[b].get("mobility_domain")) for b in group}
        if len(set(shapes.values())) > 1:
            differ.append(f"{ssid!r} ({', '.join(group)})")
    assert not differ, f"differ between radios: {'; '.join(differ)}"
    report.note(f"{len(by_ssid)} SSIDs on several radios")


def test_fast_transition_is_complete(device, bsses):
    """Every 802.11r BSS has what a fast roam needs"""
    problems = []
    for bss in bsses:
        if not is_ft(device.bss_key_mgmt(bss)):
            continue
        config = device.bss_configs.get(bss, {})
        if not config.get("mobility_domain"):
            problems.append(f"{bss}: no mobility_domain")
        if not config.get("nas_identifier"):
            problems.append(f"{bss}: no nas_identifier")
        psk_local = config.get("ft_psk_generate_local") == "1" and "FT-PSK" in device.bss_key_mgmt(bss)
        if not psk_local and not (config.get("r0kh") and config.get("r1kh")):
            problems.append(f"{bss}: no r0kh/r1kh to fetch keys from other APs")
    assert not problems, "; ".join(problems)


def test_nas_identifiers_are_unique(device, bsses):
    """Every 802.11r BSS has its own NAS identifier"""
    # hostapd uses it as the R0 key holder ID: two BSSes sharing one answer
    # each other's key requests without the key.
    seen = defaultdict(list)
    for bss in bsses:
        nas = device.bss_configs.get(bss, {}).get("nas_identifier")
        if nas and is_ft(device.bss_key_mgmt(bss)):
            seen[nas].append(bss)
    shared = [", ".join(group) for group in seen.values() if len(group) > 1]
    assert not shared, f"shared by {'; '.join(shared)}"


NEI_REP_BSSID_INFO_MOBILITY_DOMAIN = 1 << 10


def own_bssid_info(device, bss):
    """The BSSID Information field of a BSS's own neighbor report, or None."""
    value = json.loads(device.sh(f"ubus call hostapd.{bss} rrm_nr_get_own") or "{}").get("value", [])
    report_hex = value[2] if len(value) > 2 else ""
    return int.from_bytes(bytes.fromhex(report_hex[12:20]), "little") if len(report_hex) >= 20 else None


def test_own_neighbor_report_offers_fast_transition(device, bsses, report):
    """An 802.11r BSS reports itself as one of its mobility domain"""
    # Other APs pass this report on to their clients, which roam with FT only
    # to an AP whose report has the Mobility Domain bit.
    ft = [b for b in bsses if is_ft(device.bss_key_mgmt(b))
          and device.bss_configs.get(b, {}).get("rrm_neighbor_report") == "1"]
    if not ft:
        pytest.skip("no 802.11r BSS with neighbor reports on")
    infos = {b: own_bssid_info(device, b) for b in ft}
    without = [b for b, info in infos.items() if info is None or not info & NEI_REP_BSSID_INFO_MOBILITY_DOMAIN]
    assert not without, f"no Mobility Domain bit on {', '.join(without)}"
    report.note(f"{len(ft)} BSSes")


def test_neighbor_reports_are_ready(device, bsses, report):
    """802.11k BSSes have neighbors to report"""
    on = [b for b in bsses if device.bss_configs.get(b, {}).get("rrm_neighbor_report") == "1"]
    if not on:
        pytest.skip("no BSS has 802.11k neighbor reports on")
    without_own = [b for b in on if "value" not in device.sh(f"ubus call hostapd.{b} rrm_nr_get_own")]
    assert not without_own, f"no own neighbor report on {', '.join(without_own)}"
    neighbors = {b: len(json.loads(device.sh(f"ubus call hostapd.{b} rrm_nr_list") or "{}").get("list", []))
                 for b in on}
    empty = [b for b, count in neighbors.items() if not count]
    if empty and device.uptime_s() < 600:
        report.note(f"empty on {', '.join(empty)}, but the device is only {device.uptime_s() // 60} min up")
    elif empty:
        report.warn(f"an empty neighbor list on {', '.join(empty)}: clients learn of no other AP")
    else:
        report.note(f"{len(on)} BSSes, {min(neighbors.values())}-{max(neighbors.values())} neighbors each")
