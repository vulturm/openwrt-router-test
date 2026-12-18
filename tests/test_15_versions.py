"""Versions: kernel modules and firmware belong together"""

import pytest

TAINT_FORCED_LOAD = 1 << 1
TAINT_FORCED_UNLOAD = 1 << 3


def test_no_module_was_forced_into_this_kernel(device):
    """No module was forced past the kernel's version check"""
    taint = device.kernel_taint()
    assert not taint & TAINT_FORCED_LOAD, "a module was loaded with --force (vermagic or symbol versions differ)"
    assert not taint & TAINT_FORCED_UNLOAD, "a module was unloaded with --force"


def test_no_module_tree_of_another_kernel(device, report):
    """/lib/modules holds only the running kernel's modules"""
    other = [release for release in device.module_trees() if release != device.kernel]
    if other:
        report.warn(f"left over: {', '.join(other)}")


def test_every_kmod_package_is_for_this_kernel(device, report):
    """Every installed kmod package is versioned for the running kernel"""
    versions = device.kmod_package_versions()
    if not versions:
        pytest.skip("no kmod package listed")
    wrong = [f"{name} {version}" for name, version in versions.items()
             if not version.startswith(device.kernel)]
    assert not wrong, f"for another kernel: {', '.join(wrong)}"
    report.note(f"{len(versions)} packages")


def test_every_wifi_device_runs_one_firmware_build(device, report):
    """Every Wi-Fi device loaded the same firmware build each time since boot"""
    builds = device.wifi_firmware_builds()
    if not builds:
        pytest.skip("no firmware build in the kernel log")
    by_device = {}
    for wifi_device, build in builds:
        by_device.setdefault(wifi_device, set()).add(build)
    mixed = [f"{d}: {', '.join(sorted(b))}" for d, b in by_device.items() if len(b) > 1]
    assert not mixed, f"changed since boot: {'; '.join(mixed)}"
    report.note(", ".join(sorted({build for _, build in builds})))


def test_nss_runs_the_installed_firmware(device, report):
    """The NSS runs the firmware the image installs as its default"""
    loaded = device.nss_firmware_loaded()
    if loaded is None:
        pytest.skip("the NSS driver names no firmware file")
    running, default = loaded
    assert running == default, f"runs {running}, the default is {default}"
    report.note(running)
