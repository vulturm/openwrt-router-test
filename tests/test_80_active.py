"""Active checks (change something briefly, then put it back)"""

# Run with `make active`. Each check undoes what it changes, and none
# drops a client, but the uplink may stall for a moment.

import statistics
import time

import pytest

from devtest.waiting import wait_until

pytestmark = pytest.mark.active

IPERF_SECONDS = 5
MIN_UPLOAD_KEPT = 0.6     # after the reset, at least this share of the upload before it
UPLOAD_RUNS = 3           # the mesh uplink varies about 2x between runs: their median
BLOCK_ACK_TID = 0
BLOCK_ACK_WINDOW = 256
AUTORATE_STATE = "/tmp/nss-autorate.json"
NO_REPLY_S = 40           # 15 s without an answer, and the state is written every 5
ANSWERS_AGAIN_S = 20
MIN_RATE_BACK = 0.3       # the first rates after the answers are back, against those before


@pytest.fixture(scope="module")
def uplink_station(device):
    if not device.uplink:
        pytest.skip("no wireless uplink")
    peer = device.uplink_peer()
    path = peer and device.station_debugfs(device.uplink, peer)
    if not path or not device.has(f"{path}/delba"):
        pytest.skip("the uplink has no ath11k station debugfs")
    return path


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
    started = device.uptime_s()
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
    failures = [line for line in device.kernel_log_after(started)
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


def test_a_download_shaper_on_an_access_point_is_refused(device):
    """A download shaper on an access point is refused and leaves nothing behind"""
    if f"{device.uplink}:in" not in device.nss_shapers() or not device.bsses():
        pytest.skip("no download shaper, or no access point")
    name = f"{device.bsses()[0]}:in"
    assert not device.write(f"{device.nss_debugfs}/shaper", f"{name} rate=50000"), f"{name} was accepted"
    assert name not in device.nss_shapers(), f"{name} was refused, yet its shaper is there"


def steered(device):
    """direction -> what the rate control says of it, or None on a build that does not say."""
    state = (device.json_file(AUTORATE_STATE) or {}).get("devices", {}).get(device.uplink, {})
    if "state" not in state:
        return None
    return {"upload": state, **({"download": state["download"]} if "download" in state else {})}


def all_say(device, state):
    now = steered(device)
    return bool(now) and all(d["state"] == state for d in now.values())


def test_without_answers_the_rate_is_not_limited(device, report):
    """The shaper lifts its limit when nothing answers its probes, and sets it again after"""
    before = steered(device)
    if not all_say(device, "active"):
        pytest.skip("no shaper steered by probes")
    drop = ("nft add table inet devtest_probes && "
            "nft 'add chain inet devtest_probes in { type filter hook input priority -300; }' && "
            "nft add rule inet devtest_probes in icmp type timestamp-reply drop")
    allow = "nft delete table inet devtest_probes 2>/dev/null"
    # The device takes the rule back itself, should the tests be cut off.
    device.ok(f"setsid sh -c 'sleep {NO_REPLY_S + 30}; {allow}' >/dev/null 2>&1 </dev/null &")
    try:
        if not device.ok(drop):
            pytest.skip("no nftables on the device")
        lifted = wait_until(lambda: all_say(device, "no_reply"), NO_REPLY_S)
        limits = {name: s.get("rate") for name, s in device.nss_shapers().items() if s.get("rate")}
    finally:
        device.ok(allow)
    assert lifted, f"still limited {NO_REPLY_S} s after the last answer"
    assert not limits, f"no answers, yet the driver still limits {', '.join(limits)}"
    assert wait_until(lambda: all_say(device, "active"), ANSWERS_AGAIN_S), \
        f"no limit {ANSWERS_AGAIN_S} s after the answers came back"
    after = steered(device)
    low = [f"{name} {after[name]['rate_kbit'] // 1000} of {before[name]['rate_kbit'] // 1000} Mbit/s"
           for name in before if after[name]["rate_kbit"] < MIN_RATE_BACK * before[name]["rate_kbit"]]
    assert not low, f"the limit came back too low: {', '.join(low)}"
    report.note(", ".join(f"{name} {d['rate_kbit'] // 1000} Mbit/s again" for name, d in after.items()))
