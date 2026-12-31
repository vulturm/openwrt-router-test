"""ath11k"""

import pytest

STUCK_STATION = r"station [0-9a-f:]+ acknowledged none"


@pytest.fixture(scope="module", autouse=True)
def ath11k(device):
    if not device.module_loaded("ath11k"):
        pytest.skip("ath11k is not loaded")


def test_firmware_has_not_crashed(device, report):
    """The Wi-Fi firmware has not crashed since boot"""
    crashes = device.firmware_crashes()
    if crashes:
        report.warn(f"{len(crashes)} crashes since boot (expected only after a crash test)")


def test_station_power_save_is_tracked(device, report):
    """Station power save is tracked on every radio"""
    if device.module_param("ath11k", "peer_ps_state") is None:
        pytest.skip("this build has no peer_ps_state")
    settings = device.ath11k_radio_settings("ps_state_enable")
    off = [phy for phy, value in settings.items() if value != "1"]
    assert settings, "no radio has ps_state_enable"
    assert not off, f"off on {', '.join(off)}"
    report.note(f"{len(settings)} radios")


def test_airtime_is_shared_on_every_radio(device, report):
    """Airtime is shared equally among the stations of every radio"""
    if device.module_param("ath11k", "atf") != "Y":
        pytest.skip("ath11k runs without atf")
    settings = device.ath11k_radio_settings("airtime_fairness")
    assert settings, "atf is set, but the firmware offers no airtime fairness"
    off = [phy for phy, value in settings.items() if value != "1"]
    assert not off, f"turned off on {', '.join(off)}"
    report.note(f"{len(settings)} radios")


def test_every_client_power_save_is_known(device, report):
    """The power save state of clients is known (awake or dozing)"""
    stations = device.station_power_save()
    if not stations:
        pytest.skip("no client has peer_ps_state")
    # The firmware reports changes only: a router behind a 4-address link never dozes, and neither
    # do some clients. One of those is told from tracking that does not work by the rest of its radio.
    routers = device.wds_station_interfaces()
    radio = lambda interface: interface.split("-")[0]
    tracked = {radio(interface) for interface, _, state in stations if state in ("0", "1")}
    silent = [(interface, mac) for interface, mac, state in stations
              if state not in ("0", "1") and mac not in routers]
    untracked = [mac for interface, mac in silent if radio(interface) not in tracked]
    assert not untracked, f"not tracked, nor is any client of the same radio: {', '.join(untracked)}"
    if silent:
        report.note(f"never dozed: {', '.join(mac for _, mac in silent)}")
    dozing = sum(1 for _, _, state in stations if state == "1")
    report.note(f"{dozing} of {len(stations)} dozing")


def test_no_station_stopped_acknowledging(device, report):
    """No station stopped acknowledging what the NSS sends"""
    stuck = sorted({line.split("station ")[1].split()[0] for line in device.dmesg(STUCK_STATION)})
    if stuck:
        report.warn(f"stuck at least once since boot: {', '.join(stuck)}")


def test_rx_refill_rings(device, report):
    """RX refill rings kept buffers"""
    counts = device.rx_refill_empty()
    if counts is None:
        pytest.skip("this build does not count it")
    radios = device.lines("ls -d /sys/kernel/debug/ieee80211/phy*/ath11k")
    assert len(counts) == len(radios), f"{len(counts)} counts for {len(radios)} ath11k radios"
    report.note(f"found empty {'/'.join(map(str, counts))} times per radio; a few at boot are normal")
