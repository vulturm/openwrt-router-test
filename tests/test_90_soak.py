"""Memory soak"""

import time

import pytest

pytestmark = pytest.mark.soak


def loss_per_hour(samples):
    """MB of available memory lost per hour, from a least-squares line through
    (seconds, MB) samples; a gain counts as no loss."""
    n = len(samples)
    if n < 2:
        return 0.0
    sx = sum(t for t, _ in samples)
    sy = sum(m for _, m in samples)
    sxx = sum(t * t for t, _ in samples)
    sxy = sum(t * m for t, m in samples)
    denominator = n * sxx - sx * sx
    slope = (n * sxy - sx * sy) / denominator if denominator else 0.0
    return max(0.0, -slope * 3600)


def test_available_memory_holds_steady(device, settings, report, request, capsys):
    """Available memory holds steady under the usual traffic"""
    minutes, every = request.config.getoption("--soak-minutes"), settings["soak_every_s"]
    count = minutes * 60 // every + 1
    samples, start = [], time.monotonic()
    with capsys.disabled():
        print(f"\n  sampling every {every} s for {minutes} min; Ctrl-C stops early and still reports")
        try:
            for i in range(count):
                memory, elapsed = device.memory_mb(), time.monotonic() - start
                samples.append((elapsed, memory["available"]))
                print(f"  {elapsed:6.0f} s  {memory['available']:4d} MB available  {memory['slab']:4d} MB slab"
                      f"  ({memory['available'] - samples[0][1]:+d} MB since start)")
                if i + 1 < count:
                    time.sleep(every)
        except KeyboardInterrupt:
            print("  stopped early")
    loss, limit = loss_per_hour(samples), settings["soak_max_loss_mb_per_hour"]
    assert loss <= limit, f"losing {loss:.1f} MB/hour, over {limit} MB/hour"
    report.note(f"{loss:.1f} MB/hour lost over {len(samples)} samples")
