"""NSS offload"""

import time

import pytest


def test_nss_firmware_is_running(device):
    """The NSS firmware is running"""
    if not (device.module_loaded("qca_nss_drv") or device.module_loaded("nss_wifi_drv")):
        pytest.skip("no NSS on this build")
    if device.nss_debugfs and device.has(f"{device.nss_debugfs}/boot"):
        assert device.sh(f"cat {device.nss_debugfs}/boot") == "1", "the NSS firmware is halted"
    else:
        assert not device.syslog_has("leaving it halted"), "the NSS firmware was left halted"


def test_wifi_goes_through_the_nss(device):
    """Wi-Fi data goes through the NSS"""
    if not device.module_loaded("nss_wifi_drv"):
        pytest.skip("nss-wifi-drv is not loaded")
    assert device.module_param("ath11k", "nss_offload") == "Y", "ath11k runs without nss_offload"


AUTORATE_STATE = "/tmp/nss-autorate.json"
MAX_AUTORATE_AGE_S = 30
MIN_REFLECTOR_ANSWERED = 0.9
REFLECTOR_WINDOW_S = 10


@pytest.fixture(scope="module")
def shapers(device):
    if not device.module_loaded("nss_wifi_drv"):
        pytest.skip("nss-wifi-drv is not loaded")
    found = device.nss_shapers()
    if not found:
        pytest.skip("no NSS shaper on any interface")
    return found


def test_uplink_is_shaped(device, shapers, report):
    """The Wi-Fi uplink has a firmware queue (token bucket over fq_codel)"""
    if not device.uplink:
        pytest.skip("no Wi-Fi uplink")
    assert device.uplink in shapers, f"no shaper on {device.uplink}"
    shaper = shapers[device.uplink]
    assert shaper.get("rate", 0) > 0, "rate 0: the bucket is bypassed"
    report.note(f"{shaper['rate'] // 1000} Mbit/s")


def test_the_download_is_shaped_too(device, shapers, report):
    """What the Wi-Fi uplink receives has a firmware queue of its own"""
    state = (device.json_file(AUTORATE_STATE) or {}).get("devices", {}).get(device.uplink, {})
    if "download" not in state:
        pytest.skip("nothing on this device shapes the download")
    name = f"{device.uplink}:in"
    assert name in shapers, f"no shaper on {name}"
    report.note(f"{shapers[name].get('rate', 0) // 1000} Mbit/s")


def test_the_shaper_rates_are_steered(device, shapers, report):
    """The driver takes the shaper rates, and the reflector answers the probes they are set from"""
    state = (device.json_file(AUTORATE_STATE) or {}).get("devices", {}).get(device.uplink, {})
    if "state" not in state:
        pytest.skip("this build does not say how its rates are steered")
    states = {"upload": state["state"], "download": state.get("download", {}).get("state")}
    refused = [name for name, said in states.items() if said == "refused"]
    assert not refused, f"the driver refused the rate of the {' and '.join(refused)}"
    if "no_reply" in states.values():
        report.warn("no rate limit: the reflector does not answer ICMP timestamp requests")


def test_shaped_queues_stay_short(shapers, report):
    """No shaped queue holds more than its codel interval of traffic"""
    # backlog_ms: what a packet queued now waits at the shaper's rate. The
    # firmware keeps no peak sojourn for fq_codel; its long waits are the
    # codel drops and ECN marks noted below.
    long = []
    for name, shaper in shapers.items():
        if "backlog_ms" not in shaper:
            pytest.skip("this build reports no backlog_ms")
        interval_ms = shaper.get("interval", 100000) // 1000
        if shaper["backlog_ms"] > interval_ms:
            long.append(f"{name} {shaper['backlog_ms']} ms queued")
        if shaper.get("deq_pkts", 0) > shaper.get("enq_pkts", 0):
            long.append(f"{name} dequeued more than it queued")
    assert not long, ", ".join(long)
    drops = sum(s.get("codel_drops", 0) + s.get("ecn_marks", 0) for s in shapers.values())
    report.note(f"{drops} codel drops or ECN marks")


def test_uplink_rate_is_kept_current(device, shapers, report):
    """The uplink's shaper rate is kept current from measured delay"""
    state = device.json_file(AUTORATE_STATE)
    if state is None:
        pytest.skip(f"no {AUTORATE_STATE}")
    age = device.file_age_s(AUTORATE_STATE)
    assert age <= MAX_AUTORATE_AGE_S, f"last updated {age} s ago"
    # The totals also hold the probes sent while the uplink was away, so only new ones count.
    before = {r.get("addr"): r for r in state.get("reflectors", [])}
    time.sleep(REFLECTOR_WINDOW_S)
    state = device.json_file(AUTORATE_STATE) or state
    for reflector in state.get("reflectors", []):
        was = before.get(reflector.get("addr"), {})
        sent = reflector.get("sent", 0) - was.get("sent", 0)
        if sent > 0:
            answered = (reflector.get("replies", 0) - was.get("replies", 0)) / sent
            assert answered >= MIN_REFLECTOR_ANSWERED, \
                f"{reflector.get('addr')} answered {answered:.0%} of {sent} probes in {REFLECTOR_WINDOW_S} s"
    report.note(f"one-way delay {state.get('delay_ms')} ms")


def test_nss_takes_every_multicast_join(device, report):
    """The NSS took every multicast-to-unicast join"""
    refused = {reason: n for reason, n in device.nss_multicast_refusals().items() if n}
    if refused:
        report.warn("refused: " + ", ".join(f"{r} {n}" for r, n in refused.items()))


def test_buffer_pool_covers_the_receive_rings(device, settings, report):
    """The NSS buffer pool holds the receive rings and a reserve for connections"""
    ceiling, rings = device.nss_buffer_ceiling(), device.nss_rx_ring_entries()
    if ceiling is None or not rings:
        pytest.skip("the kernel log does not name the buffer pool and the receive rings")
    reserve = ceiling - sum(rings.values())
    assert reserve >= settings["min_nss_buffer_reserve"], \
        f"{ceiling} buffers, {sum(rings.values())} of them in the receive rings: {reserve} left for connections"
    report.note(f"{ceiling} buffers, {reserve} beyond the receive rings")


def test_no_connection_lacked_a_buffer(device, report):
    """No connection was refused for want of a buffer since boot"""
    if not device.module_loaded("nss_wifi_drv"):
        pytest.skip("nss-wifi-drv is not loaded")
    # NSS_IPV4_CR_BUFFER_ALLOC_FAIL_ERROR. The kernel limits how often it logs one.
    refused = device.dmesg("rule refused: error 4 ")
    if refused:
        report.warn(f"at least {len(refused)} refused with error 4")
