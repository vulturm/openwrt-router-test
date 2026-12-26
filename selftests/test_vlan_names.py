"""The config that renames VLAN interfaces, no device needed."""

from devtest.vlan_names import renamed_config

CONFIG = """interface=phy1-ap0
vlan_file=/var/run/hostapd-phy1-ap0.vlan
bss=phy1-ap1
max_num_sta=10
vlan_file=/var/run/hostapd-phy1-ap1.vlan
dynamic_vlan=1
"""


def test_only_the_named_bss_gets_another_vlan_file():
    assert renamed_config(CONFIG, {"phy1-ap1": "/tmp/x.vlan"}) == """interface=phy1-ap0
vlan_file=/var/run/hostapd-phy1-ap0.vlan
bss=phy1-ap1
vlan_file=/tmp/x.vlan
max_num_sta=2000
dynamic_vlan=1
"""


def test_the_same_config_comes_back_when_nothing_is_renamed():
    assert renamed_config(CONFIG, {}) == CONFIG
