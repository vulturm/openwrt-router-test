"""The WDS peer's helpers, no device needed."""

import socket
import subprocess

from devtest import responder, wds_peer

IW_DEV = """phy#2
\tInterface wlan2-sta0
\t\taddr 02:00:00:00:00:01
\t\tssid mesh
\t\ttype managed
\t\tchannel 124 (5620 MHz), width: 80 MHz
\tInterface wlan2-ap0
\t\taddr 02:00:00:00:00:02
\t\tssid mesh
\t\ttype AP
\t\tchannel 124 (5620 MHz), width: 80 MHz
"""
MAC, ASKER = bytes.fromhex("025ad5000001"), bytes.fromhex("020000000009")
HOST, ASKER_IP = socket.inet_aton("10.254.254.1"), socket.inet_aton("10.254.254.3")


class IwDev:
    bss_configs = {"wlan2-ap0": {"wds_sta": "1"}}

    def sh(self, command):
        return IW_DEV


def test_the_access_point_is_found_by_ssid():
    assert wds_peer.access_point_for(IwDev(), "mesh", 5180) == {
        "interface": "wlan2-ap0", "bssid": "02:00:00:00:00:02", "ssid": "mesh", "frequency": 5620}
    assert wds_peer.access_point_for(IwDev(), "mes", 5180) is None


def test_an_access_point_the_peer_cannot_join_is_not_chosen():
    plain = IwDev()
    plain.bss_configs = {}
    assert wds_peer.access_point_for(IwDev(), "mesh", 2437) is None
    assert wds_peer.access_point_for(plain, "mesh", 5180) is None


def test_the_pin_script_parses():
    assert subprocess.run(["sh", "-n"], input=wds_peer.pin_script(), text=True).returncode == 0


def test_the_made_up_host_answers_arp_for_itself_only():
    ask = b"\xff" * 6 + ASKER + bytes.fromhex("0806000108000604" + "0001") + ASKER + ASKER_IP + bytes(6)
    answer = responder.reply(ask + HOST, MAC, HOST)
    assert answer[:12] == ASKER + MAC and answer[20:42] == b"\0\2" + MAC + HOST + ASKER + ASKER_IP
    assert responder.reply(ask + ASKER_IP, MAC, HOST) is None


def test_the_made_up_host_answers_a_ping():
    header = bytes.fromhex("4500001c000100004001") + bytes(2) + ASKER_IP + HOST
    answer = responder.reply(MAC + ASKER + b"\x08\0" + header + bytes.fromhex("0800f7fd00010001"), MAC, HOST)
    assert answer[26:34] == HOST + ASKER_IP and answer[34] == 0
    assert responder.checksum(answer[14:34]) == 0 and responder.checksum(answer[34:]) == 0
