"""Compared with the previous image"""

# Each run keeps what it measured (devtest/history.py). A check here compares
# this image with the last other image measured at a similar uptime, so the
# first run of a new image after a run of the old one is what makes them work.

import pytest

from devtest import history

KB_PER_MB = 1024


@pytest.fixture(scope="module")
def runs(device, request):
    """(this run's record, the previous image's), recorded once per run."""
    path = history.path_for(request.config.getoption("--device"))
    records = history.load(path)
    current = history.snapshot(device)
    history.append(path, current)
    return current, history.previous_image(records, current)


@pytest.fixture(scope="module")
def previous(runs):
    current, before = runs
    if before is None:
        hours = current["uptime_s"] / 3600
        pytest.skip(f"no other image measured at an uptime like this one ({hours:.1f} h) yet")
    return before


def since(before):
    return f"{before['uptime_s'] // 60} min up, {before['image'].split()[0]}"


def test_unreclaimable_kernel_memory_has_not_grown(runs, previous, settings, report):
    """Unreclaimable kernel memory is no higher than on the previous image"""
    # SUnreclaim is the slab that cannot be freed under pressure: where a
    # driver's leak shows. Page cache and MemFree swing with traffic.
    now, before = runs[0]["memory_kb"].get("SUnreclaim"), previous["memory_kb"].get("SUnreclaim")
    if now is None or before is None:
        pytest.skip("no SUnreclaim in /proc/meminfo")
    allowed = settings["max_slab_growth_mb"] * KB_PER_MB
    grown = now - before
    assert grown <= allowed, (f"{now // KB_PER_MB} MB, {grown // KB_PER_MB} MB more than "
                              f"{before // KB_PER_MB} MB ({since(previous)})")
    report.note(f"{now // KB_PER_MB} MB, was {before // KB_PER_MB} MB ({since(previous)})")


def test_available_memory_has_not_dropped(runs, previous, settings, report):
    """Available memory is no lower than on the previous image"""
    now, before = runs[0]["memory_kb"].get("MemAvailable"), previous["memory_kb"].get("MemAvailable")
    if now is None or before is None:
        pytest.skip("no MemAvailable in /proc/meminfo")
    dropped = before - now
    if dropped > settings["max_slab_growth_mb"] * KB_PER_MB:
        report.warn(f"{now // KB_PER_MB} MB, {dropped // KB_PER_MB} MB less than before ({since(previous)})")
    else:
        report.note(f"{now // KB_PER_MB} MB, was {before // KB_PER_MB} MB")


def test_uplink_is_as_good_as_before(runs, previous, settings, report):
    """The uplink is as fast and clean as on the previous image"""
    # The uplink's geometry does not move, so unlike a client's link its rate
    # and retries say something about the build. Only at a like signal,
    # though: a parent that changed channel or power is not a regression.
    now, before = runs[0].get("uplink"), previous.get("uplink")
    if not (now and before and now["signal"] is not None and before["signal"] is not None):
        pytest.skip("no wireless uplink measured on both images")
    if abs(now["signal"] - before["signal"]) > settings["uplink_signal_tolerance_db"]:
        pytest.skip(f"the signal moved ({before['signal']:g} -> {now['signal']:g} dBm): not comparable")
    worse = []
    for key, label in (("tx_bitrate", "TX"), ("rx_bitrate", "RX")):
        if now[key] and before[key] and now[key] < before[key] * (1 - settings["uplink_rate_tolerance"]):
            worse.append(f"{label} {before[key]:g} -> {now[key]:g} Mbit/s")
    if now["tx_retry_pct"] is not None and before["tx_retry_pct"] is not None \
            and now["tx_retry_pct"] > before["tx_retry_pct"] + settings["uplink_retry_tolerance_pct"]:
        worse.append(f"retries {before['tx_retry_pct']:g}% -> {now['tx_retry_pct']:g}%")
    if worse:
        report.warn(", ".join(worse) + f" at {now['signal']:g} dBm ({since(previous)})")
    else:
        report.note(f"TX {now['tx_bitrate']:g} Mbit/s, retries {now['tx_retry_pct']}% at {now['signal']:g} dBm")
