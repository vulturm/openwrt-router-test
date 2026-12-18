"""System"""

import time

KERNEL_TROUBLE = "cut here|Oops|BUG:|Unable to handle|Kernel panic"


def test_kernel_has_no_oops(device):
    """No kernel oops, BUG or panic since boot"""
    hits = device.dmesg(KERNEL_TROUBLE)
    assert not hits, f"{len(hits)} lines, first: {hits[0][:90]}"


def test_no_out_of_memory_kills(device):
    """No out-of-memory kills since boot"""
    kills = device.dmesg("Out of memory|oom-kill")
    assert not kills, f"{len(kills)} out-of-memory kills since boot"


def test_enough_memory_available(device, settings, report):
    """Enough memory is available"""
    memory = device.memory_mb()
    assert memory["available"] >= settings["min_free_mb"], \
        f"{memory['available']} MB available, under {settings['min_free_mb']} MB"
    report.note(f"{memory['available']} MB available, {memory['slab']} MB slab")


def test_clock_is_set(device, settings, report):
    """The clock is set"""
    skew = abs(device.clock() - int(time.time()))
    assert skew <= settings["max_clock_skew_s"], f"{skew} s off this machine's clock"
    report.note(f"{skew} s off")
