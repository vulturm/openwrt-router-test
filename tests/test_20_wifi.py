"""Wi-Fi"""

import pytest


@pytest.fixture(scope="module")
def bsses(device):
    found = device.bsses()
    assert found, "hostapd has no BSS"
    return found


def test_every_radio_has_an_interface_up(device, report):
    """Every radio has an interface up"""
    down = device.radios_without_interface_up()
    assert not down, f"no interface up on {', '.join(down)}"
    report.note(f"{len(device.radios())} radios")


def test_every_bss_is_enabled(device, bsses, report):
    """Every hostapd BSS is enabled"""
    off = [b for b in bsses if not device.bss_enabled(b)]
    assert not off, f"not enabled: {', '.join(off)}"
    report.note(f"{len(bsses)} BSSes")


def test_wpa2_bsses_offer_no_sha256_akm(device, bsses):
    """WPA2 BSSes with optional PMF offer no SHA256 AKM"""
    # OpenWrt adds WPA-*-SHA256 when PMF is optional; many vendor APs do not, so
    # a client that picked it here could not roam to them, and scanners report
    # the network as mixed. With PMF required (WPA3) SHA256 is the norm.
    odd = []
    for bss in bsses:
        akms = device.bss_key_mgmt(bss)
        if device.bss_pmf(bss) == 1 and any(a.endswith("-SHA256") for a in akms):
            odd.append(f"{bss} ({' '.join(akms)})")
    assert not odd, f"SHA256 AKM offered on {', '.join(odd)}"
