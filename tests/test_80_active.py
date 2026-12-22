"""Active checks (change something briefly, then put it back)"""

# Run with `make test ACTIVE=1`. Each check undoes what it changes, and none
# drops a client, but the uplink may stall for a moment.

import shutil
import statistics
import subprocess
import time

import pytest

pytestmark = pytest.mark.active

IPERF_PORT = 5299
IPERF_SECONDS = 5
MIN_UPLOAD_KEPT = 0.6     # after the reset, at least this share of the upload before it
UPLOAD_RUNS = 3           # the mesh uplink varies about 2x between runs: their median
BLOCK_ACK_TID = 0
BLOCK_ACK_WINDOW = 256


@pytest.fixture(scope="module")
def uplink_station(device):
    if not device.uplink:
        pytest.skip("no wireless uplink")
    peer = device.uplink_peer()
    path = peer and device.station_debugfs(device.uplink, peer)
    if not path or not device.has(f"{path}/delba"):
        pytest.skip("the uplink has no ath11k station debugfs")
    return path


@pytest.fixture(scope="module")
def iperf_server():
    """An iperf3 server on this machine for the device to send to, or None without iperf3 here."""
    if not shutil.which("iperf3"):
        yield None
        return
    server = subprocess.Popen(["iperf3", "-s", "-p", str(IPERF_PORT)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    try:
        yield IPERF_PORT
    finally:
        server.terminate()
        server.wait(timeout=5)


def upload(device, port):
    if port is None:
        return None
    address = device.ssh_client_address()
    return address and device.upload_mbps(address, port, IPERF_SECONDS)


def median_upload(device, port):
    """The median of UPLOAD_RUNS uploads, or None if any could not be measured."""
    runs = [upload(device, port) for _ in range(UPLOAD_RUNS)]
    return None if None in runs else statistics.median(runs)


def test_uplink_recovers_from_a_block_ack_reset(device, settings, uplink_station, iperf_server, report):
    """The uplink keeps its speed after its block-ack session is torn down and set up again"""
    # The reset a stuck session would need. ath11k sends a delba or an addba
    # only in manual aggr_mode, which goes back to auto right after. Under NSS
    # the firmware does not set the session up again by itself after a delba:
    # the upload stays without aggregation, about a fifth of its speed, so the
    # addba is sent here, and the upload is measured before and after.
    if device.module_param("ath11k", "peer_ps_state") is None:
        pytest.skip("this build's ath11k may hang on an aggr_mode write")
    before = median_upload(device, iperf_server)
    kernel_before = device.kernel_log_position()
    try:
        assert device.write(f"{uplink_station}/aggr_mode", 1), "could not switch aggr_mode to manual"
        assert device.write(f"{uplink_station}/delba", f"{BLOCK_ACK_TID} 1 1"), "could not send the delba"
        time.sleep(1)
        assert device.write(f"{uplink_station}/addba", f"{BLOCK_ACK_TID} {BLOCK_ACK_WINDOW}"), \
            "could not send the addba"
        time.sleep(1)
    finally:
        restored = device.write(f"{uplink_station}/aggr_mode", 0)
    assert restored, "could not put aggr_mode back to auto"
    loss = device.ping_loss(settings["gateway"] or device.default_gateway(), settings["ping_count"])
    assert loss == 0, f"{loss:g}% of pings lost after the reset"
    failures = [line for line in device.kernel_log_since(kernel_before)
                if "failed to send delba" in line or "failed to send addba" in line]
    assert not failures, failures[0][:90]
    after = median_upload(device, iperf_server)
    if before is None or after is None:
        report.warn("upload not measured (iperf3 missing here or on the device): only pings checked")
        return
    assert after >= MIN_UPLOAD_KEPT * before, \
        f"upload {after:.0f} Mbit/s after the reset, {before:.0f} before: the block-ack session is not back"
    report.note(f"median upload {before:.0f} -> {after:.0f} Mbit/s of {UPLOAD_RUNS} runs, "
                f"{settings['ping_count']} pings, none lost")


def test_uplink_carries_a_fair_share_of_its_phy_rate(device, settings, iperf_server, report):
    """The uplink sends at a fair share of its PHY rate (block-ack aggregation works)"""
    # Without aggregation each frame waits for its own acknowledgement: a link
    # at 650 Mbit/s PHY then carries about 100. With it, half or more.
    if not device.uplink:
        pytest.skip("no wireless uplink")
    if iperf_server is None:
        pytest.skip("no iperf3 on this machine")
    phy = device.uplink_station().get("tx_bitrate")
    mbps = upload(device, iperf_server)
    if phy is None or mbps is None:
        pytest.skip("the uplink's PHY rate or the upload could not be read")
    share = mbps / phy
    assert share >= settings["min_uplink_share"], \
        f"{mbps:.0f} of {phy:.0f} Mbit/s PHY ({share:.0%}): aggregation is probably off"
    report.note(f"{mbps:.0f} of {phy:.0f} Mbit/s PHY ({share:.0%})")


def test_nss_takes_every_connection_of_a_loaded_client(settings, client_load, report):
    """The NSS refuses no connection while a client opens hundreds of them"""
    load = client_load()
    if load["accelerated"] < settings["load_min_connections"]:
        pytest.skip(f"only {load['accelerated']} connections reached the NSS of {load['uploads']} uploads: "
                    "is the client on this device?")
    assert not load["refused"], f"{load['refused']} of {load['accelerated']} refused"
    report.note(f"{load['accelerated']} connections, none refused; "
                f"{load['succeeded']} of {load['uploads']} uploads done")
