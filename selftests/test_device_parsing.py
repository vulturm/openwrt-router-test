"""Device's parsers against output captured from a real device, no device needed."""

from types import SimpleNamespace

from devtest.device import Device

SOC_DP_STATS = """SOC RX STATS:

err ring pkts: 0
RXDMA errors:
Overflow: 3
FCS: 0

REO errors:
Frame OOR: 7

RX refill ring found empty: 2 2 2
"""

FLOWS = """bound 0 pushed 0 last-ifindex 0
destroy records early 160 late 0 lost 2
rejected not-ours 0 key 1 interface 0 action 0 no-mac 0 no-ct 0 firmware 0
bridged rejected port 0 vlan 0 ct 0 full 4 firmware 0 prio 0
"""

NSS_LOG_FIRST = "[12440 lines arrived faster than they could be kept]"
NSS_LOG_LAST = "[1024] Warn: trap[739]: Calling handler 40096E80."


class FakeHost:
    """Answers each command with the output of the first key it contains."""

    def __init__(self, answers):
        self.answers = answers

    def run(self, command):
        for key, out in self.answers.items():
            if key in command:
                return SimpleNamespace(stdout=out, rc=0)
        return SimpleNamespace(stdout="", rc=1)


def test_soc_dp_counters_are_named_by_section():
    counters = Device(FakeHost({"soc_dp_stats": SOC_DP_STATS})).soc_dp_counters()
    assert counters["RXDMA errors Overflow"] == 3
    assert counters["REO errors Frame OOR"] == 7
    assert counters["SOC RX STATS err ring pkts"] == 0
    assert not any("refill" in k for k in counters)


def test_nss_flow_counters_keep_rejections_and_losses():
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss", "flows": FLOWS}))
    counters = device.nss_flow_counters()
    assert counters["destroy lost"] == 2
    assert counters["rejected key"] == 1
    assert counters["bridged full"] == 4


def test_nss_log_position_counts_dropped_lines():
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss",
                                  "head -1": NSS_LOG_FIRST, "tail -1": NSS_LOG_LAST}))
    assert device.nss_log_position() == 12440 + 1024


HOSTAPD_CONF = """interface=wlan0
ssid2=686f6d6520f09f8fa0
ieee80211w=2
wpa_key_mgmt=WPA-EAP-SHA256 FT-EAP
r0kh=ff:ff:ff:ff:ff:ff * 00
r0kh=02:00:00:00:00:01 nas1 00
bss=wlan0-1
ssid2="guest"
ieee80211w=1
wpa_key_mgmt=WPA-PSK FT-PSK WPA-PSK-SHA256
wpa_key_mgmt=WPA-PSK FT-PSK
"""


def test_bss_configs_keep_the_last_value_and_every_key_holder():
    device = Device(FakeHost({"hostapd-": HOSTAPD_CONF}))
    assert device.bss_configs["wlan0-1"]["wpa_key_mgmt"] == "WPA-PSK FT-PSK"
    assert len(device.bss_configs["wlan0"]["r0kh"]) == 2
    assert device.bss_pmf("wlan0") == 2 and device.bss_pmf("wlan0-1") == 1


def test_ssids_are_read_quoted_or_in_hex():
    device = Device(FakeHost({"hostapd-": HOSTAPD_CONF}))
    assert device.bss_ssid("wlan0") == "home \U0001F3E0"
    assert device.bss_ssid("wlan0-1") == "guest"
