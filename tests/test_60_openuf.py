"""openUF"""

import pytest

STATUS = "/tmp/openuf-status"


@pytest.fixture(scope="module")
def status(device):
    if not device.has(STATUS):
        pytest.skip("openUF is not installed")
    return dict(line.split("=", 1) for line in device.lines(f"cat {STATUS}") if "=" in line)


def test_openuf_is_running(device, status, report):
    """openUF is running"""
    assert device.ok('pgrep -f "lua inform.lua" >/dev/null'), "inform.lua is not running"
    report.note(status.get("build", ""))


def test_controller_answered_recently(device, status, settings, report):
    """The controller answered its last inform"""
    assert status.get("last_ok", "").isdigit(), f"no last_ok in {STATUS}"
    age = device.clock() - int(status["last_ok"])
    assert age <= settings["max_inform_age_s"], f"last answered {age} s ago"
    report.note(f"{age} s ago")


def test_unifi_key_sharing(device):
    """802.11r key sharing with other vendors' APs (rrb-unifi) is healthy"""
    if not device.has("/etc/init.d/rrb-unifi"):
        pytest.skip("rrb-unifi is not installed")
    last = device.sh("/etc/init.d/rrb-unifi check | tail -1")
    assert "OK" in last, last


def test_openuf_reports_power_save(device, status, report):
    """openUF reports each client's power save state to the controller"""
    stations = [(interface, mac) for interface, mac, state in device.station_power_save()
                if state in ("0", "1")]
    if not stations:
        pytest.skip("no client with a tracked power save state")
    answers = device.openuf_power_save(stations)
    unknown = [mac for (interface, mac) in stations if answers.get((interface, mac), "nil") == "nil"]
    assert not unknown, f"openUF reports nothing for: {', '.join(unknown)}"
    report.note(f"{len(stations)} clients")
