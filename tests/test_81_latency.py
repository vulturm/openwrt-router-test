"""Latency under load (bufferbloat)"""

# Run with `make latency`. It fills the link between the router and an iperf3 server.

import statistics
import time

import pytest

from devtest import latency

pytestmark = pytest.mark.latency

SHAPER_SETTLE_S = 8   # a shaper that measures its rate needs a moment after its start


@pytest.fixture(scope="module")
def measured(device, settings, iperf_server):
    """Measures one direction of load, `latency_rounds` times; returns the median of each value."""
    if not device.ok("command -v iperf3 >/dev/null"):
        pytest.skip("no iperf3 on the device")
    server, _, port = settings["latency_server"].partition(":")
    if not server:
        if iperf_server is None:
            pytest.skip("no iperf3 on this machine, and no latency_server named")
        server, port = device.ssh_client_address(), iperf_server
    address = settings["gateway"] or device.default_gateway()
    if not address:
        pytest.skip("no gateway to ping")

    def run(direction):
        try:
            rounds = [latency.measure(device, direction, address, server, port or 5201, settings["latency_seconds"])
                      for _ in range(settings["latency_rounds"])]
        except latency.LoadFailed as error:
            pytest.skip(str(error))
        return {name: None if direction == "idle" and name == "mbps" else
                statistics.median(one[name] for one in rounds) for name in rounds[0]}
    return run


@pytest.fixture(scope="module")
def idle(measured):
    return measured("idle")


def described(result):
    return f"{result['p50']:.0f}/{result['p95']:.0f} ms at {result['mbps']:.0f} Mbit/s"


@pytest.mark.parametrize("direction", ["upload", "download", "both"])
def test_latency_stays_low_under_load(settings, measured, idle, direction, report):
    """A loaded link keeps its latency low"""
    loaded = measured(direction)
    added = loaded["p95"] - idle["p95"]
    said = f"{direction}: median/p95 {described(loaded)}, idle {idle['p50']:.0f}/{idle['p95']:.0f} ms"
    assert added <= settings["max_added_latency_ms"], f"{added:.0f} ms more than idle; {said}"
    report.note(said)


def test_the_shaper_lowers_latency(device, settings, measured, report):
    """The shaper lowers the latency of a loaded upload"""
    turn_off, turn_on = settings["shaper_off"], settings["shaper_on"]
    if not turn_off or not turn_on:
        pytest.skip("the commands that switch the shaper are not given (shaper_off, shaper_on)")
    try:
        assert device.ok(turn_off), "shaper_off failed"
        time.sleep(SHAPER_SETTLE_S)
        without = measured("upload")
    finally:
        back_on = device.ok(turn_on)
    assert back_on, "shaper_on failed: the shaper may still be off"
    time.sleep(SHAPER_SETTLE_S)
    shaped = measured("upload")
    said = f"median/p95 {described(without)} without, {described(shaped)} with"
    assert shaped["p95"] < without["p95"], said
    report.note(said)
