"""Active checks (change something briefly, then put it back)"""

# Run with `make test ACTIVE=1`. Each check undoes what it changes, and none
# drops a client, but the uplink may stall for a moment.

import pytest

pytestmark = pytest.mark.active


@pytest.fixture(scope="module")
def uplink_station(device):
    if not device.uplink:
        pytest.skip("no wireless uplink")
    peer = device.uplink_peer()
    path = peer and device.station_debugfs(device.uplink, peer)
    if not path or not device.has(f"{path}/delba"):
        pytest.skip("the uplink has no ath11k station debugfs")
    return path


def test_uplink_recovers_from_a_block_ack_reset(device, settings, uplink_station, report):
    """The uplink recovers after its block-ack session is torn down"""
    # The same reset a stuck session would need: the firmware must set up a
    # new session by itself and the traffic must not notice. aggr_mode has to
    # be manual for ath11k to send a delba, and goes back to auto right after.
    if device.module_param("ath11k", "peer_ps_state") is None:
        pytest.skip("this build's ath11k may hang on an aggr_mode write")
    kernel_before = device.kernel_log_position()
    try:
        assert device.write(f"{uplink_station}/aggr_mode", 1), "could not switch aggr_mode to manual"
        assert device.write(f"{uplink_station}/delba", "0 1 1"), "could not send the delba"
    finally:
        restored = device.write(f"{uplink_station}/aggr_mode", 0)
    assert restored, "could not put aggr_mode back to auto"
    loss = device.ping_loss(settings["gateway"] or device.default_gateway(), settings["ping_count"])
    assert loss == 0, f"{loss:g}% of pings lost after the reset"
    failures = [line for line in device.kernel_log_since(kernel_before) if "failed to send delba" in line]
    assert not failures, failures[0][:90]
    report.note(f"{settings['ping_count']} pings after the reset, none lost")
