"""Backhaul"""

import pytest


@pytest.fixture(scope="module")
def uplink(device):
    if not device.uplink:
        pytest.skip("no wireless uplink")
    return device.uplink


def test_uplink_is_associated(device, uplink, report):
    """The uplink station is associated"""
    link = device.uplink_link()
    assert link["connected"], f"{uplink} is not associated"
    report.note(f"{uplink}, {link['signal']} dBm, {link['bitrate']} Mbit/s")


def test_uplink_is_four_address(device, uplink):
    """The uplink is a 4-address station"""
    assert device.ok(f"iw dev {uplink} info | grep -q '4addr: on'"), f"{uplink} runs without 4-address mode"


def test_gateway_answers_every_ping(device, settings, report):
    """The gateway answers every ping"""
    gateway = settings["gateway"] or device.default_gateway()
    if not gateway:
        pytest.skip("no default route and no gateway set")
    loss = device.ping_loss(gateway, settings["ping_count"])
    assert loss == 0, f"{loss:g}% of {settings['ping_count']} pings to {gateway} lost"
    report.note(f"{settings['ping_count']} pings to {gateway}")
