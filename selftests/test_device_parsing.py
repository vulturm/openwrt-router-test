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

PPE_OFFLOAD = """offloaded                12
xmit_drop                3
ul_port                  -1
hardware_op_failed       1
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

    def file(self, path):
        return SimpleNamespace(exists=True)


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


def test_nss_log_position_when_the_newest_lines_are_kept():
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss",
                              "head -1": "[12440 lines not kept]", "tail -1": "[13464] Warn: trap[739]: Calling handler."}))
    assert device.nss_log_position() == 13464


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


def test_station_power_save_leaves_out_the_uplink():
    device = Device(FakeHost({
        "peer_ps_state": "phy0-ap0 00:00:5e:00:53:01 1\nphy2-sta0 00:00:5e:00:53:02 0\n",
    }))
    device.__dict__["uplink"] = "phy2-sta0"
    assert device.station_power_save() == [("phy0-ap0", "00:00:5e:00:53:01", "1")]


def test_openuf_power_save_answers_per_station():
    device = Device(FakeHost({"sta_powersave": "phy0-ap0 00:00:5e:00:53:01 true\n"
                                               "phy1-ap0 00:00:5e:00:53:02 nil\n"}))
    answers = device.openuf_power_save([("phy0-ap0", "00:00:5e:00:53:01"),
                                        ("phy1-ap0", "00:00:5e:00:53:02")])
    assert answers == {("phy0-ap0", "00:00:5e:00:53:01"): "true",
                       ("phy1-ap0", "00:00:5e:00:53:02"): "nil"}


SURVEY = """Survey data from phy0-ap0
	frequency:			5200 MHz
	noise:				-105 dBm
Survey data from phy0-ap0
	frequency:			5220 MHz [in use]
	noise:				-110 dBm
	channel active time:		2363061 ms
	channel busy time:		138076 ms
	channel transmit time:		8271 ms
Survey data from phy0-ap0
	frequency:			5240 MHz
"""


def test_operating_channel_survey_reads_only_the_channel_in_use():
    survey = Device(FakeHost({"survey dump": SURVEY})).operating_channel_survey("phy0-ap0")
    assert survey == {"noise": -110, "channel active time": 2363061,
                      "channel busy time": 138076, "channel transmit time": 8271}


def test_client_station_dumps_name_each_clients_fields():
    dump = ("Station 00:00:5e:00:53:01 (on phy1-ap2-20)\n"
            "\tinactive time:\t203120 ms\n\tsignal:  \t-40 dBm\n"
            "\ttx bitrate:\t206.5 MBit/s HE-MCS 8\n")
    device = Device(FakeHost({"station dump": dump}))
    device.__dict__["uplink"] = "phy2-sta0"
    assert device.client_station_dumps() == {
        "00:00:5e:00:53:01": {"inactive time", "signal", "tx bitrate"}}


def test_nss_shapers_are_read_per_device():
    line = ("phy2-sta0 if=35 rate=403480 burst=201740 target=5000 interval=100000 "
            "codel_drops=0 peak_sojourn_ms=1\n")
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss", "shaper": line}))
    shaper = device.nss_shapers()["phy2-sta0"]
    assert shaper["rate"] == 403480
    assert shaper["interval"] == 100000
    assert shaper["peak_sojourn_ms"] == 1


def test_the_shaper_of_what_an_uplink_receives_has_a_name_of_its_own():
    lines = "phy2-sta0 if=35 rate=403480\nphy2-sta0:in if=39 rate=292297\n"
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss", "shaper": lines}))
    assert {name: shaper["rate"] for name, shaper in device.nss_shapers().items()} == {
        "phy2-sta0": 403480, "phy2-sta0:in": 292297}


def test_nss_multicast_refusals_are_read_by_reason():
    text = "joins 0 leaves 0\nrefused: no_core 0 no_peer 2 host 0\nvdevs 31-32\n"
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss", "wifi_me": text}))
    assert device.nss_multicast_refusals() == {"no_core": 0, "no_peer": 2, "host": 0}


def test_bss_vlans_come_from_each_vlan_file():
    device = Device(FakeHost({
        "hostapd-*.conf": "interface=phy0-ap0\nvlan_file=/var/run/hostapd-phy0-ap0.vlan\n"
                          "bss=phy0-ap1\n",
        "hostapd-phy0-ap0.vlan": "20 phy0-ap0-20\n21 phy0-ap0-21\n",
    }))
    assert device.bss_vlans() == {"phy0-ap0": {20: "phy0-ap0-20", 21: "phy0-ap0-21"}}


def test_kmod_package_versions_from_apk():
    listing = ("kmod-ath11k-7.3.8.7.2-r37\nkmod-nss-wifi-drv-7.3.8-r13\n")
    device = Device(FakeHost({"command -v apk": "", "apk list": listing}))
    assert device.kmod_package_versions() == {"kmod-ath11k": "7.3.8.7.2",
                                              "kmod-nss-wifi-drv": "7.3.8"}


def test_wifi_firmware_builds_name_device_and_build():
    log = ("[   17.9] ath11k c000000.wifi: fw_version 0x2c0204a5 fw_build_timestamp "
           "2024-10-04 16:07 fw_build_id WLAN.HK.2.12-01460-QCAHKSWPL_SILICONZ-1\n")
    device = Device(FakeHost({"fw_build_id": log}))
    assert device.wifi_firmware_builds() == [("c000000.wifi",
                                              "WLAN.HK.2.12-01460-QCAHKSWPL_SILICONZ-1")]


def test_nss_firmware_loaded_against_the_default_link():
    log = ("[ 23.0] nss-wifi-drv 39000000.nss: loaded qca-nss0-retail-11.4.bin, line 11.4\n"
           "[ 99.0] nss-wifi-drv 39000000.nss: loaded qca-nss0-retail-12.5.bin, line 12.5\n")
    device = Device(FakeHost({"readlink": "qca-nss0-retail-12.5.bin", "retail": log}))
    assert device.nss_firmware_loaded() == ("qca-nss0-retail-12.5.bin", "qca-nss0-retail-12.5.bin")


def test_bss_client_vlans_per_station():
    out = ("00:00:5e:00:53:01\nflags=[AUTH][ASSOC]\nvlan_id=20\n"
           "00:00:5e:00:53:02\nflags=[AUTH][ASSOC]\n")
    device = Device(FakeHost({"all_sta": out}))
    assert device.bss_client_vlans("phy1-ap2") == {"00:00:5e:00:53:01": 20, "00:00:5e:00:53:02": 0}


def test_upload_mbps_reads_the_receivers_sum():
    out = ("[SUM]   0.00-5.00   sec   250 MBytes   419 Mbits/sec    0             sender\n"
           "[SUM]   0.00-5.03   sec   247 MBytes   412 Mbits/sec                  receiver\n")
    device = Device(FakeHost({"command -v iperf3": "", "iperf3 -c": out}))
    assert device.upload_mbps("192.0.2.1", 5299, 5) == 412.0


def test_ppe_offload_counters_are_read_by_name():
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/3a000000.ppe", "offload": PPE_OFFLOAD}))
    counters = device.ppe_offload_counters()
    assert counters == {"offloaded": 12, "xmit_drop": 3, "hardware_op_failed": 1}


NSS_KERNEL_LOG = """[   17.8] nss-wifi-drv: radio 0 rxdma id 128 base 0x47b30000 x4096 hw 0xc000000/0xc000000 swdesc 12288
[   17.9] nss-wifi-drv: radio 1 rxdma id 143 base 0x48bb0000 x4096 hw 0xc000000/0xc000000 swdesc 12288
[   22.0] nss-wifi-drv 39000000.nss: wifili: radio 0 rxdma id 128 base 0x47b30000 x4096 hw 0xc000000/0xc000000 swdesc 12288
[   22.1] nss-wifi-drv 39000000.nss: payload pool set to 16384: 0
[  682.3] nss-wifi-drv 39000000.nss: payload pool set to 18432: 0
"""


def test_nss_buffer_pool_is_read_from_the_kernel_log():
    device = Device(FakeHost({"dmesg": NSS_KERNEL_LOG}))
    assert device.nss_buffer_ceiling() == 18432
    assert device.nss_rx_ring_entries() == {0: 4096, 1: 4096}
    assert Device(FakeHost({})).nss_buffer_ceiling() is None


def test_kernel_log_after_an_uptime():
    device = Device(FakeHost({"dmesg": NSS_KERNEL_LOG}))
    assert len(device.kernel_log_after(22)) == 3
    assert len(device.kernel_log_after(23)) == 1


def test_firmware_crashes_on_a_soc_and_on_pci():
    log = """[  208.869549] ath11k c000000.wifi: simulating firmware assert crash
[  209.168747] remoteproc remoteproc0: crash detected in q6wcss: type fatal error
[  209.168755] remoteproc remoteproc0: handling crash #1 in q6wcss
[  300.000001] ath11k_pci 0000:01:00.0: firmware crashed: MHI_CB_EE_RDDM
"""
    device = Device(FakeHost({"dmesg": log}))
    assert len(device.firmware_crashes()) == 2
    assert len(device.firmware_crashes(250)) == 1


def test_nss_connections_pushed_adds_routed_and_bridged():
    flows = "bound 0 pushed 7\nbridged on 1 pushed 3565\n"
    device = Device(FakeHost({"ls -d": "/sys/kernel/debug/39000000.nss", "flows": flows}))
    assert device.nss_connections_pushed() == 3572


WDS = """learned 12 group 3 mec 33 ap 0
added 4 moved 1 readded 0 refused 0 map_refused 1 wmi_failed 0 no_room 0 echo_dropped 161
active 374 aged 0
entries 2 of 512
02:00:00:00:00:01 via 02:00:00:00:00:10 peer 13 vdev 5 wds downstream ast 429 idle 9s
02:00:00:00:00:02 via 02:00:00:00:00:20 peer 15 vdev 6 mec ast 219 unmapped idle 0s
"""


def test_wds_table():
    table = Device(FakeHost({"wds": WDS})).wds_table()
    assert table["counters"]["map_refused"] == 1 and table["counters"]["aged"] == 0
    assert (table["used"], table["room"]) == (2, 512)
    assert table["entries"]["02:00:00:00:00:01"] == {
        "via": "02:00:00:00:00:10", "peer": 13, "downstream": True, "idle": 9}
    assert not table["entries"]["02:00:00:00:00:02"]["downstream"]
    assert Device(FakeHost({})).wds_table() is None


def test_stations_of_a_bss():
    out = "02:00:00:00:00:01\nflags=[AUTH]\nconnected_time=40\n02:00:00:00:00:02\nconnected_time=3\n"
    assert Device(FakeHost({"all_sta": out})).bss_stations("wlan0") == [
        ("02:00:00:00:00:01", 40), ("02:00:00:00:00:02", 3)]


def test_an_address_behind_another_bridge_port_is_not_beyond_the_uplink():
    def beyond(port, route="192.0.2.9 dev br-lan src 192.0.2.8"):
        return Device(FakeHost({
            "route get 192.0.2.9": route, "route get 192.0.2.1": "192.0.2.1 dev br-lan src 192.0.2.8",
            "awk '{print $3; exit}'": "192.0.2.1", "type managed": "phy2-sta0", "below()": "br-lan\nphy2-sta0",
            "neigh show": "192.0.2.9 dev br-lan lladdr aa:bb:cc:dd:ee:ff REACHABLE", "sed -n 's/.* dev": "br-lan",
            "fdb show": port and f"aa:bb:cc:dd:ee:ff dev {port} master br-lan"})).beyond_uplink("192.0.2.9")
    assert beyond("phy2-sta0") is True
    assert beyond("lan1") is False
    assert beyond("") is None
    assert beyond("phy2-sta0", route="192.0.2.9 dev eth1 src 192.0.2.8") is False
