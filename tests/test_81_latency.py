"""Latency under load (bufferbloat)"""

# Run with `make latency`. It fills the link between the router and an iperf3 server.

import statistics
import time

import pytest

from devtest import latency
from devtest.shaper import Shaper

pytestmark = pytest.mark.latency

SHAPER_SETTLE_S = 8   # a shaper that measures its rate needs a moment after its start
SHAPER_PAIRS = 3      # without and with it in turn: a Wi-Fi uplink varies about 2x between runs
WORTH_SHAPING_MS = 20  # less than this added by the load leaves a shaper nothing to gain
SHAPER_TOLERANCE = 1.25
SHAPED_PACKETS = 1000  # far fewer than any loaded download brings


@pytest.fixture(scope="module")
def measured(device, settings, request):
    """Measures one direction of load, `latency_rounds` times; returns the median of each value."""
    if not device.ok("command -v iperf3 >/dev/null"):
        pytest.skip("no iperf3 on the device")
    server, _, port = settings["latency_server"].partition(":")
    if not server:
        server, port = device.ssh_client_address(), request.getfixturevalue("iperf_server")
        if port is None:
            pytest.skip("no iperf3 server on this machine, and no latency_server named")
        if device.beyond_uplink(server) is False:
            pytest.skip("this machine is not beyond the uplink of the device: name a latency_server that is")

    def run(direction):
        try:
            rounds = [latency.measure(device, direction, server, server, port or 5201, settings["latency_seconds"])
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
    lost = f", {result['lost']:.0f} pings lost" if result["lost"] else ""
    return f"{result['p50']:.0f}/{result['p95']:.0f} ms at {result['mbps']:.0f} Mbit/s{lost}"


@pytest.mark.parametrize("direction", ["upload", "download", "both"])
def test_latency_stays_low_under_load(settings, measured, idle, direction, report):
    """A loaded link keeps its latency low"""
    loaded = measured(direction)
    added = loaded["p95"] - idle["p95"]
    said = f"{direction}: median/p95 {described(loaded)}, idle {idle['p50']:.0f}/{idle['p95']:.0f} ms"
    assert added <= settings["max_added_latency_ms"], f"{added:.0f} ms more than idle; {said}"
    report.note(said)


@pytest.fixture
def shaper(device, settings):
    """The shaper, running again at the end whatever the test did."""
    if not settings["shaper_off"] or not settings["shaper_on"]:
        pytest.skip("the commands that switch the shaper are not given (shaper_off, shaper_on)")
    switched = Shaper(device, settings["shaper_off"], settings["shaper_on"])
    yield switched
    if not switched.on():
        pytest.fail("shaper_on failed: the shaper may still be off")


@pytest.mark.parametrize("direction", ["upload", "download", "both"])
def test_the_shaper_lowers_latency(device, settings, measured, idle, shaper, direction, report):
    """The shaper lowers the latency of a loaded link"""
    if direction == "download" and f"{device.uplink}:in" not in device.nss_shapers():
        pytest.skip("only the upload is shaped")
    # The NSS shapes what it forwards; a download that ends at the device may pass it by.
    def seen():
        return device.nss_shapers().get(f"{device.uplink}:in", {}).get("enq_pkts", 0)

    if direction == "download":
        before = seen()
        measured("download")
        if seen() - before < SHAPED_PACKETS:
            pytest.skip("a download that ends at this device does not pass its download shaper")
    at_most_s = 60 + settings["latency_rounds"] * (settings["latency_seconds"] + 30)
    runs = {"without": [], "with": []}
    for _ in range(SHAPER_PAIRS):
        assert shaper.off(at_most_s), "shaper_off failed"
        time.sleep(SHAPER_SETTLE_S)
        runs["without"].append(measured(direction))
        assert shaper.on(), "shaper_on failed: the shaper may still be off"
        time.sleep(SHAPER_SETTLE_S)
        runs["with"].append(measured(direction))
    without, shaped = ({name: statistics.median(run[name] for run in runs[which]) for name in runs[which][0]}
                       for which in ("without", "with"))
    said = f"{direction}: median/p95 {described(without)} without, {described(shaped)} with"
    assert shaped["p95"] <= max(without["p95"] * SHAPER_TOLERANCE, idle["p95"] + WORTH_SHAPING_MS), said
    if without["p95"] - idle["p95"] < WORTH_SHAPING_MS:
        report.note(f"nothing to gain: {said}")
    elif shaped["p95"] >= without["p95"]:
        report.warn(f"no gain: {said}")
    else:
        report.note(said)
