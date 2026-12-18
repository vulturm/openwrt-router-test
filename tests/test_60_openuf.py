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
