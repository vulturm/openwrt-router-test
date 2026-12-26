"""The two clients of the isolation check, no device needed."""

from devtest.two_stations import passphrase_for, station_macs, with_isolation

CONFIG = "interface=a\nap_isolate=1\nssid=x\nbss=b\nssid=y\nap_isolate=1\nproxy_arp=1\nbss=c\nap_isolate=1\n"


def test_only_the_named_bss_changes_its_isolation():
    assert with_isolation(CONFIG, "b", False) == \
        "interface=a\nap_isolate=1\nssid=x\nbss=b\nap_isolate=0\nssid=y\nbss=c\nap_isolate=1\n"


def test_the_passphrase_of_the_vlan_is_found():
    rows = ("# comment\nvlanid=20 00:00:00:00:00:00 for twenty\n"
            "keyid=k vlanid=21 02:00:00:00:00:01 for one station\nkeyid=k vlanid=21 00:00:00:00:00:00 with a space\n")
    assert passphrase_for(rows, 21) == "with a space"
    assert passphrase_for(rows, 2) is None


def test_the_stations_have_local_addresses_of_their_own():
    macs = station_macs("48:8f:5a:00:00:01")
    assert len({*macs, "48:8f:5a:00:00:01"}) == 3
    assert all(int(mac[:2], 16) & 3 == 2 for mac in macs)
