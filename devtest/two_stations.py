"""Two Wi-Fi clients of one dynamic VLAN, made on a radio a second OpenWrt router does not use."""

import re
import time

from devtest.vlan_names import CONFIGS, load_config, write_private

STATIONS = ("devtest-sta0", "devtest-sta1")
SENDER, NOBODY = "10.254.253.1", "10.254.253.9"
PINGS, SIZE = 40, 1000
JOIN_S = 60
ANY_MAC = "00:00:00:00:00:00"
# busybox's ip cannot set a neighbour. Run with INTERFACE ADDRESS MAC.
SET_NEIGHBOUR = """import * as rtnl from "rtnl"; let c = rtnl.const;
rtnl.request(c.RTM_NEWNEIGH, c.NLM_F_CREATE | c.NLM_F_REPLACE,
    { family: c.AF_INET, dev: ARGV[0], dst: ARGV[1], lladdr: ARGV[2], state: c.NUD_PERMANENT });"""


def with_isolation(config, bss, on):
    """hostapd's config text with ap_isolate of one BSS set, without proxy_arp: hostapd starts that only on an isolated BSS."""
    lines, here = [], False
    for line in config.splitlines():
        key, _, value = line.partition("=")
        if here and key in ("ap_isolate", "proxy_arp"):
            continue
        lines.append(line)
        if key in ("interface", "bss"):
            here = value == bss
            if here:
                lines.append(f"ap_isolate={int(on)}")
    return "\n".join(lines) + "\n"


def passphrase_for(psk_file, vid):
    """The passphrase in hostapd's wpa_psk_file that puts any station on that VLAN, or None."""
    for line in psk_file.splitlines():
        row = re.match(rf"((?:\w+=\S+\s+)*){ANY_MAC}\s+(.+)$", line.strip())
        if row and f"vlanid={vid}" in row.group(1).split():
            return row.group(2)
    return None


def station_macs(radio_mac):
    """Two addresses of our own next to the radio's."""
    first, rest = int(radio_mac[:2], 16) | 2, radio_mac[2:]
    return [f"{first ^ change:02x}{rest}" for change in (0x40, 0x80)]


def idle_radios(router):
    """phy -> the frequencies it may use, of the radios without any interface."""
    phys = router.lines("""for phy in /sys/class/ieee80211/*; do
        [ -n "$(ls "$phy/device/net" 2>/dev/null)" ] || basename "$phy"; done""")
    return {phy: {int(mhz) for mhz in re.findall(r"\* (\d+)(?:\.\d+)? MHz(?!.*disabled)", router.sh(f"iw phy {phy} info"))}
            for phy in phys}


def frequency_of(device, bss):
    match = re.search(r"channel \d+ \((\d+) MHz", device.sh(f"iw dev {bss} info"))
    return int(match.group(1)) if match else None


def find_network(device, router):
    """{'bss', 'vid', 'interface', 'phy', 'frequency', 'passphrase'} the stations can join, or None."""
    radios = idle_radios(router)
    for bss, vlans in device.bss_vlans().items():
        frequency, path = frequency_of(device, bss), device.bss_configs[bss].get("wpa_psk_file")
        phy = next((phy for phy, usable in radios.items() if frequency in usable), None)
        if not phy or not path:
            continue
        psk_file = device.sh(f"cat {path}")
        for vid, interface in sorted(vlans.items(), reverse=True):
            passphrase = passphrase_for(psk_file, vid)
            if passphrase:
                return {"bss": bss, "vid": vid, "interface": interface, "phy": phy,
                        "frequency": frequency, "passphrase": passphrase}
    return None


class TwoStations:
    def __init__(self, device, router, network):
        self.device, self.router, self.network = device, router, network
        self.macs = station_macs(router.sh(f"cat /sys/class/ieee80211/{network['phy']}/macaddress"))
        bss = network["bss"]
        self.bridge = device.bridge_of(network["interface"])
        self.config = next(path for path in device.lines(f"ls {CONFIGS}")
                           if device.ok(f"grep -qxE '(interface|bss)={bss}' {path}"))
        self.copy = "/tmp/devtest-isolation.conf"

    def join(self):
        """Make both stations and start their supplicants."""
        self.leave()
        key = self.network["passphrase"]
        psk = key if re.fullmatch(r"[0-9a-fA-F]{64}", key) else f'"{key}"'
        ssid = self.device.bss_ssid(self.network["bss"]).encode().hex()
        config = (f"network={{\nssid={ssid}\nscan_ssid=1\nfreq_list={self.network['frequency']}\n"
                  f"key_mgmt=WPA-PSK WPA-PSK-SHA256\nieee80211w=1\npsk={psk}\n}}\n")
        write_private(self.router, "/tmp/devtest-sta.conf", config)
        try:
            for name, mac in zip(STATIONS, self.macs):
                assert self.router.ok(
                    f"iw phy {self.network['phy']} interface add {name} type managed addr {mac} && "
                    f"echo 1 > /proc/sys/net/ipv6/conf/{name}/disable_ipv6 && ip link set {name} up && "
                    f"wpa_supplicant -B -P /var/run/{name}.pid -D nl80211 -i {name} -c /tmp/devtest-sta.conf >/dev/null"
                    ), f"could not start {name} on the second router"
        finally:
            self.router.sh("rm -f /tmp/devtest-sta.conf")
        assert self.router.ok(
            f"ip addr add {SENDER}/24 dev {STATIONS[0]}"), "could not give the sender an address"

    def leave(self):
        for name in STATIONS:
            self.router.sh(f"[ -e /var/run/{name}.pid ] && kill $(cat /var/run/{name}.pid); rm -f /var/run/{name}.pid; "
                           f"iw dev {name} del 2>/dev/null")

    def wait_until_joined(self):
        """True once hostapd has authorized both on the VLAN."""
        deadline = time.monotonic() + JOIN_S
        while time.monotonic() < deadline:
            if all(self.device.ok(f"iw dev {self.network['interface']} station get {mac} 2>/dev/null"
                                  " | grep -q 'authorized:.*yes'") for mac in self.macs):
                return True
            time.sleep(2)
        return False

    def isolate(self, on):
        """Set ap_isolate for the BSS; its stations connect again."""
        write_private(self.device, self.copy, with_isolation(
            self.device.sh(f"cat {self.config}"), self.network["bss"], on))
        assert load_config(self.device, self.config, self.copy), "hostapd did not take the config"
        time.sleep(3)
        assert self.wait_until_joined(), f"the stations did not come to {self.network['interface']}"
        # Where OpenWrt forces isolation on, it has the bridge send frames back out of their port.
        self.device.sh(f"echo 0 > /sys/class/net/{self.network['interface']}/brport/hairpin_mode")
        time.sleep(2)

    def put_back(self):
        """The BSS as it was; None, or what is wrong."""
        self.leave()
        load_config(self.device, self.config, self.config)
        self.device.sh(f"rm -f {self.copy}")
        interface, deadline = self.network["interface"], time.monotonic() + 30
        while self.device.bridge_of(interface) != self.bridge:
            if time.monotonic() > deadline:
                return f"{interface} is not back in {self.bridge}"
            time.sleep(1)
        return None

    def share_received(self, to):
        """Percent of the frames the first station sends to the MAC `to` that the second receives."""
        sent, received = (f"/sys/class/net/{name}/statistics/{way}_bytes" for name, way in zip(STATIONS, ("tx", "rx")))
        out = self.router.sh(f"""
            ucode -e '{SET_NEIGHBOUR}' {STATIONS[0]} {NOBODY} {to}
            sent=$(cat {sent}); received=$(cat {received})
            for n in $(seq {PINGS}); do ping -c 1 -W 1 -s {SIZE} -I {STATIONS[0]} {NOBODY} >/dev/null 2>&1 & done
            wait; sleep 1
            echo $(($(cat {sent}) - sent)) $(($(cat {received}) - received))""")
        sent, received = (int(n) // SIZE for n in out.split())
        assert sent >= PINGS * 0.9, f"the first station sent only {sent} of {PINGS} frames"
        return min(100, 100 * received // PINGS)
