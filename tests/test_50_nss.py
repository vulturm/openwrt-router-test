"""NSS offload"""

import pytest


def test_nss_firmware_is_running(device):
    """The NSS firmware is running"""
    if not (device.module_loaded("qca_nss_drv") or device.module_loaded("nss_wifi_drv")):
        pytest.skip("no NSS on this build")
    assert not device.syslog_has("leaving it halted"), "the NSS firmware was left halted"


def test_wifi_goes_through_the_nss(device):
    """Wi-Fi data goes through the NSS"""
    if not device.module_loaded("nss_wifi_drv"):
        pytest.skip("nss-wifi-drv is not loaded")
    assert device.module_param("ath11k", "nss_offload") == "Y", "ath11k runs without nss_offload"
