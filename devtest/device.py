"""The device under test, as the checks see it: plain questions with plain answers.

Everything goes through testinfra's SSH backend, which keeps one connection open
for the whole run, so the device only ever runs short BusyBox commands.
"""

import json
import re
from functools import cached_property

OPENUF_DIR = "/usr/lib/openuf"
# ath11k names the crash only on PCI; on a SoC the remoteproc driver does
FIRMWARE_CRASH = "firmware crashed: |crash detected in q6wcss"
MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


class DeviceReadError(Exception):
    """The device did not give an answer a check could read."""


class Device:
    def __init__(self, host):
        self.host = host

    # -- running commands ------------------------------------------------------

    def sh(self, command):
        """stdout of a shell command, stripped; an error exit still returns what it printed."""
        return self.host.run(command).stdout.strip()

    def ok(self, command):
        """True if the command exits 0."""
        return self.host.run(command).rc == 0

    def number(self, command, what):
        """The integer a command prints, or DeviceReadError naming `what`."""
        out = self.sh(command)
        if not re.fullmatch(r"-?\d+", out):
            raise DeviceReadError(f"could not read {what} (got {out!r})")
        return int(out)

    def has(self, path):
        return self.host.file(path).exists

    def lines(self, command):
        return [line for line in self.sh(command).splitlines() if line.strip()]

    # -- facts -----------------------------------------------------------------

    @cached_property
    def hostname(self):
        return self.sh("cat /proc/sys/kernel/hostname")

    @cached_property
    def revision(self):
        return self.sh(". /etc/openwrt_release; echo $DISTRIB_REVISION")

    @cached_property
    def kernel(self):
        return self.sh("uname -r")

    def uptime_s(self):
        return self.number("cut -d. -f1 /proc/uptime", "the uptime")

    def clock(self):
        return self.number("date +%s", "the clock")

    def memory_mb(self):
        """{'available': MB, 'slab': MB} from /proc/meminfo."""
        rows = dict(re.findall(r"^(\w+):\s+(\d+) kB", self.sh("cat /proc/meminfo"), re.M))
        try:
            return {"available": int(rows["MemAvailable"]) // 1024, "slab": int(rows["Slab"]) // 1024}
        except KeyError as e:
            raise DeviceReadError(f"/proc/meminfo has no {e}") from e

    @cached_property
    def image(self):
        """What tells one build from another: the OpenWrt revision and the
        kernel's build time (two builds of one commit share the revision)."""
        return f"{self.revision} {self.sh('uname -v')}"

    def kernel_memory_kb(self):
        """The /proc/meminfo fields a leak shows in, in kB."""
        rows = dict(re.findall(r"^(\w+):\s+(\d+) kB", self.sh("cat /proc/meminfo"), re.M))
        return {name: int(rows[name]) for name in ("MemAvailable", "Slab", "SUnreclaim", "Percpu") if name in rows}

    def uplink_station(self):
        """The uplink's link as `iw station dump` counts it since it associated:
        signal, bitrates, and the share of frames sent again."""
        text = self.sh(f"iw dev {self.uplink} station dump")

        def number(name):
            match = re.search(rf"^\s*{name}:\s*(-?[\d.]+)", text, re.M)
            return float(match.group(1)) if match else None

        packets = number("tx packets")
        retries = number("tx retries")
        retry_pct = None
        if packets and retries is not None:
            retry_pct = round(100 * retries / packets, 1)
        return {
            "signal": number("signal avg"),
            "tx_bitrate": number("tx bitrate"),
            "rx_bitrate": number("rx bitrate"),
            "tx_retry_pct": retry_pct,
            "connected_s": number("connected time"),
        }

    def dmesg(self, pattern):
        """Kernel log lines matching an extended regex."""
        return self.lines(f"dmesg | grep -E '{pattern}'")

    def syslog_has(self, pattern):
        return self.ok(f"logread | grep -qE '{pattern}'")

    def module_loaded(self, name):
        return self.has(f"/sys/module/{name}")

    def module_param(self, module, name):
        """A module parameter's value, or None where the module or parameter is missing."""
        path = f"/sys/module/{module}/parameters/{name}"
        return self.sh(f"cat {path}") if self.has(path) else None

    def kernel_taint(self):
        """The kernel's taint flags, as the integer /proc/sys/kernel/tainted holds."""
        return self.number("cat /proc/sys/kernel/tainted", "the kernel taint flags")

    def module_trees(self):
        """The kernel releases /lib/modules has a tree for."""
        return self.lines("ls /lib/modules")

    def kmod_package_versions(self):
        """installed kmod package -> its version, as the package manager lists it."""
        if self.ok("command -v apk >/dev/null"):
            rows = self.lines("apk list --installed 'kmod-*' 2>/dev/null | cut -d' ' -f1")
            pattern = r"^(kmod-.+?)-(\d[^-]*)-r\d+$"
        else:
            rows = self.lines("opkg list-installed 'kmod-*' 2>/dev/null | sed 's/ - /-/'")
            pattern = r"^(kmod-.+?)-(\d[^-]*)(-\d+)?$"
        versions = {}
        for row in rows:
            match = re.match(pattern, row)
            if match:
                versions[match.group(1)] = match.group(2)
        return versions

    def wifi_firmware_builds(self):
        """The firmware build each ath11k device reported since boot, one entry per load."""
        return re.findall(r"(\S+): fw_version \S+ .*?fw_build_id (\S+)",
                          self.sh("dmesg | grep 'fw_build_id'"))

    def nss_firmware_loaded(self):
        """(file the NSS driver says it loaded last, file /lib/firmware's default name points
        to), or None where the driver does not say."""
        loaded = re.findall(r"loaded (qca-nss\d-retail[^ ,]*\.bin)", self.sh("dmesg | grep 'retail'"))
        if not loaded:
            return None
        default = re.sub(r"-[\d.]+\.bin$", ".bin", loaded[-1])
        target = self.sh(f"readlink /lib/firmware/{default}") or default
        return loaded[-1], target

    # -- Wi-Fi -----------------------------------------------------------------

    def radios(self):
        return self.lines("ls /sys/class/ieee80211")

    def radios_without_interface_up(self):
        """The radios none of whose interfaces is up."""
        up = set()
        for row in self.lines("""
            for interface in /sys/class/net/*; do
                if [ -e "$interface/phy80211/name" ]; then
                    echo "$(cat "$interface/phy80211/name") $(cat "$interface/operstate")"
                fi
            done"""):
            radio, state = row.split()
            if state == "up":
                up.add(radio)
        return [radio for radio in self.radios() if radio not in up]

    def bsses(self):
        """The hostapd BSS interfaces, as ubus names them."""
        return [b.removeprefix("hostapd.") for b in self.lines('ubus list "hostapd.*" 2>/dev/null')]

    def bss_ubus_methods(self, bss):
        """The methods hostapd's ubus object of a BSS offers."""
        return re.findall(r'^\s*"(\w+)":', self.sh(f"ubus -v list hostapd.{bss}"), re.M)

    def bss_control_answers(self, bss):
        """True if hostapd's control socket of a BSS answers a ping."""
        return self.sh(f"hostapd_cli -i {bss} ping") == "PONG"

    def operating_channel_survey(self, bss):
        """iw's survey of the channel a BSS is on: field name -> number."""
        text = self.sh(f"iw dev {bss} survey dump")
        in_use = text.split("[in use]", 1)
        if len(in_use) < 2:
            return {}
        entry = in_use[1].split("frequency:", 1)[0]
        return {name.strip(): int(value) for name, value in
                re.findall(r"^\s*([a-z ]+):\s*(-?\d+)", entry, re.M)}

    def client_station_dumps(self):
        """mac -> the field names `iw station dump` gives for that client, on every
        interface but the uplink (a dynamic VLAN client is listed on its VLAN interface)."""
        text = self.sh(f"""
            for interface in $(iw dev | awk '/Interface/{{print $2}}'); do
                if [ "$interface" != "{self.uplink}" ]; then
                    iw dev "$interface" station dump
                fi
            done""")
        clients = {}
        mac = None
        for line in text.splitlines():
            station = re.match(r"^Station ([0-9a-f:]{17})", line)
            if station:
                mac = station.group(1)
                clients[mac] = set()
            elif mac and ":" in line:
                clients[mac].add(line.split(":", 1)[0].strip())
        return clients

    def client_connected_s(self, mac):
        """Seconds since the client `mac` associated with an access point of this device, or None."""
        text = self.sh("for i in $(iw dev | awk '/Interface/{print $2}'); do"
                       f" [ $i = '{self.uplink}' ] || iw dev $i station get {mac} 2>/dev/null; done")
        times = re.findall(r"connected time:\s*(\d+)", text)
        return max(map(int, times)) if times else None

    def regulatory_country(self):
        """The global regulatory country iw reports, e.g. "DE", or "00" for world."""
        match = re.search(r"^country (\w+):", self.sh("iw reg get"), re.M)
        return match.group(1) if match else None

    def bss_enabled(self, bss):
        return '"status": "ENABLED"' in self.sh(f"ubus call hostapd.{bss} get_status")

    def bss_key_mgmt(self, bss):
        """The AKMs a BSS offers, as hostapd runs it (the last wpa_key_mgmt line wins)."""
        match = re.search(r"^key_mgmt=(.*)$", self.sh(f"hostapd_cli -i {bss} get_config"), re.M)
        return match.group(1).split() if match else []

    @cached_property
    def bss_configs(self):
        """bss -> {option: value} from hostapd's generated config files; for an
        option given twice the last one counts, as in hostapd. Repeated options
        (r0kh, r1kh) are kept as lists."""
        configs, current = {}, None
        for line in self.lines("cat /var/run/hostapd-*.conf 2>/dev/null"):
            key, sep, value = line.partition("=")
            if not sep or key.startswith("#"):
                continue
            if key in ("interface", "bss"):
                current = configs.setdefault(value, {})
            elif current is not None and key in ("r0kh", "r1kh"):
                current.setdefault(key, []).append(value)
            elif current is not None:
                current[key] = value
        return configs

    def bss_vlans(self):
        """bss -> {vid: VLAN interface} from the vlan_file of each BSS that has one."""
        vlans = {}
        for bss, config in self.bss_configs.items():
            path = config.get("vlan_file")
            if not path:
                continue
            for row in self.lines(f"cat {path} 2>/dev/null"):
                vid, _, interface = row.partition(" ")
                if vid.isdigit() and interface:
                    vlans.setdefault(bss, {})[int(vid)] = interface.strip()
        return vlans

    def bss_client_vlans(self, bss):
        """mac -> the VLAN ID hostapd gave each client of a BSS (0: none)."""
        vlans, mac = {}, None
        for line in self.lines(f"hostapd_cli -i {bss} all_sta"):
            if re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", line):
                mac = line
                vlans[mac] = 0
            elif mac and line.startswith("vlan_id="):
                vlans[mac] = int(line.split("=", 1)[1])
        return vlans

    def bss_stations(self, bss):
        """(mac, seconds connected) of each station hostapd has on a BSS."""
        stations = []
        for line in self.lines(f"hostapd_cli -i {bss} all_sta"):
            if MAC.match(line):
                stations.append((line, 0))
            elif stations and line.startswith("connected_time="):
                stations[-1] = (stations[-1][0], int(line.split("=", 1)[1]))
        return stations

    def wds_station_interfaces(self):
        """mac -> the interface hostapd made for that 4-address station (wlan0.sta1)."""
        rows = self.lines("""
            for path in /sys/class/net/*.sta[0-9]*; do
                if [ -e "$path" ]; then
                    interface=$(basename "$path")
                    echo "$interface $(iw dev "$interface" station dump | awk '/^Station/ {print $2; exit}')"
                fi
            done""")
        return {mac: interface for interface, _, mac in (row.partition(" ") for row in rows) if mac}

    def wds_table(self):
        """ath11k's table of the hosts behind 4-address links, or None where it has none:
        {'counters': {name: n}, 'used': n, 'room': n, 'entries': {mac: {via, peer, downstream, idle}}}."""
        text = self.sh("cat /sys/kernel/debug/ath11k/*/wds 2>/dev/null")
        size = re.search(r"^entries (\d+) of (\d+)", text, re.M)
        if not size:
            return None
        counters = {name: int(n) for name, n in re.findall(r"(\w+) (\d+)", text[:size.start()])}
        rows = re.findall(r"^(\S{17}) via (\S{17}) peer (\d+) (.*) idle (\d+)s$", text, re.M)
        entries = {mac: {"via": via, "peer": int(peer), "downstream": " downstream" in rest, "idle": int(idle)}
                   for mac, via, peer, rest, idle in rows}
        return {"counters": counters, "used": int(size.group(1)), "room": int(size.group(2)), "entries": entries}

    def station_on(self, interface, mac):
        """True if the kernel has the station on that interface."""
        return self.ok(f"iw dev {interface} station get {mac} >/dev/null 2>&1")

    def bridge_of(self, interface):
        """The bridge an interface is a port of, or None."""
        return self.sh(f"basename $(readlink /sys/class/net/{interface}/master) 2>/dev/null") or None

    def bridge_ports(self, bridge):
        return self.lines(f"ls /sys/class/net/{bridge}/brif 2>/dev/null")

    def interface_up(self, interface):
        return self.sh(f"cat /sys/class/net/{interface}/operstate 2>/dev/null") in ("up", "unknown")

    def bss_pmf(self, bss):
        """ieee80211w of a BSS: 0 off, 1 optional, 2 required."""
        value = self.bss_configs.get(bss, {}).get("ieee80211w", "0")
        return int(value) if value.isdigit() else 0

    def bss_ssid(self, bss):
        """The SSID a BSS broadcasts, from ssid= or ssid2= (quoted or hex)."""
        config = self.bss_configs.get(bss, {})
        if "ssid2" in config:
            value = config["ssid2"]
            if value.startswith('"'):
                return value.strip('"')
            try:
                return bytes.fromhex(value).decode("utf-8", "replace")
            except ValueError:
                return value
        return config.get("ssid", "")

    @cached_property
    def uplink(self):
        """The station interface carrying the device's uplink, or None."""
        return self.sh("iw dev | awk '/Interface/{i=$2} /type managed/{print i; exit}'") or None

    def reached_over_wifi(self):
        """True if the default route may leave through the Wi-Fi uplink, however many bridges and VLANs are between."""
        route = self.sh("ip -4 route show default | sed -n 's/.* dev \\([^ ]*\\).*/\\1/p' | head -1")
        if not self.uplink or not route:
            return False
        below = self.lines("""
            below() {
                echo "$1"
                for lower in /sys/class/net/"$1"/lower_*; do
                    if [ -e "$lower" ]; then
                        below "${lower##*/lower_}"
                    fi
                done
            }
            below """ + route)
        return self.uplink in below

    def beyond_uplink(self, address):
        """False if packets to `address` leave another way than those to the internet, None if that cannot be told."""
        def way(to):
            route = self.sh(f"ip -4 route get {to} 2>/dev/null | head -1")
            port = re.search(r" dev (\S+)", route)
            return port and port.group(1), re.search(r" via (\S+)", route)
        gateway = self.default_gateway()
        port, via = way(address)
        if not port or not gateway:
            return None
        if port != way(gateway)[0]:
            return False
        if not self.uplink or not self.reached_over_wifi():
            return None
        # The uplink is one port of a bridge: the address may be behind another port of it.
        hop = via.group(1) if via else address
        mac = re.search(r"lladdr (\S+)", self.sh(f"ping -c 1 -W 1 {hop} >/dev/null; ip -4 neigh show {hop}"))
        ports = mac and re.findall(r" dev (\S+)", self.sh(f"bridge fdb show | grep -i '^{mac.group(1)} '"))
        return any(port.split(".")[0] == self.uplink for port in ports) if ports else None

    def station_bytes(self, mac):
        """(received, sent) bytes of one station, or None while it is on no interface here."""
        text = self.sh(f"for i in $(iw dev | awk '/Interface/{{print $2}}'); do iw dev $i station get {mac} 2>/dev/null; done")
        found = [re.search(rf"{way} bytes:\s*(\d+)", text) for way in ("rx", "tx")]
        return tuple(int(m.group(1)) for m in found) if all(found) else None

    def station_rx_bytes(self):
        """Bytes received from the stations now on every access point."""
        text = self.sh("for i in $(iw dev | awk '/Interface/{i=$2} /type AP/{print i}'); do"
                       " iw dev $i station dump | grep 'rx bytes'; done")
        return sum(int(n) for n in re.findall(r"rx bytes:\s*(\d+)", text))

    def uplink_link(self):
        """{'connected': bool, 'signal': dBm or None, 'bitrate': Mbit/s or None}."""
        text = self.sh(f"iw dev {self.uplink} link")
        signal = re.search(r"signal: (-?\d+)", text)
        bitrate = re.search(r"tx bitrate: ([\d.]+)", text)
        return {"connected": text.startswith("Connected"),
                "signal": int(signal.group(1)) if signal else None,
                "bitrate": float(bitrate.group(1)) if bitrate else None}

    def uplink_peer(self):
        """MAC of the AP the uplink station is associated with, or None."""
        match = re.search(r"Connected to ([0-9a-f:]{17})", self.sh(f"iw dev {self.uplink} link"))
        return match.group(1) if match else None

    def station_debugfs(self, interface, mac):
        """mac80211's debugfs directory of a station on an interface, or None."""
        return self.sh(f"ls -d /sys/kernel/debug/ieee80211/phy*/netdev:{interface}/stations/{mac}"
                       " 2>/dev/null | head -1") or None

    def station_power_save(self):
        """(interface, mac, state) of every client station ath11k tracks power save for:
        state 0 awake, 1 dozing, 2 not tracked. The uplink's own peer is left out."""
        rows = self.lines("""
            for file in /sys/kernel/debug/ieee80211/phy*/netdev:*/stations/*/peer_ps_state; do
                if [ -r "$file" ]; then
                    station=$(dirname "$file")
                    mac=$(basename "$station")
                    interface=$(basename "$(dirname "$(dirname "$station")")" | cut -d: -f2)
                    echo "$interface $mac $(cat "$file")"
                fi
            done""")
        stations = []
        for row in rows:
            interface, mac, state = row.split()
            if interface != self.uplink:
                stations.append((interface, mac, state))
        return stations

    def openuf_power_save(self, stations):
        """(interface, mac) -> what openUF would report the controller: "true", "false"
        or "nil" (unknown), from openUF's own sta_powersave on the device."""
        lines = "\n".join(f"{interface} {mac}" for interface, mac in stations)
        rows = self.lines(f"""
            cd {OPENUF_DIR} && printf '{lines}\\n' | lua -e '
                local sysinfo = require("sysinfo")
                for line in io.lines() do
                    local interface, mac = line:match("(%S+) (%S+)")
                    print(interface, mac, tostring(sysinfo.sta_powersave(interface, mac)))
                end'""")
        answers = {}
        for row in rows:
            interface, mac, answer = row.split()
            answers[(interface, mac)] = answer
        return answers

    def write(self, path, value, timeout_s=5):
        """Write a value to a sysfs or debugfs file; False if it failed or hung."""
        return self.ok(f"timeout {int(timeout_s)} sh -c 'echo {value} > {path}'")

    def tx_powers(self):
        """interface -> configured TX power in dBm, for every Wi-Fi interface but the AP/VLAN ones,
        which send with the power of their access point and report one only at times."""
        rows = self.lines("iw dev | awk '/Interface/{i=$2} /type AP\\/VLAN/{i=\"\"} /txpower/ && i {print i, $2}'")
        return dict(row.split() for row in rows)

    def boot_id(self):
        return self.sh("cat /proc/sys/kernel/random/boot_id")

    def default_gateway(self):
        return self.sh("ip -4 route show default | awk '{print $3; exit}'") or None

    def ping_loss(self, address, count):
        """Percent of pings from the device to `address` that got no answer."""
        # BusyBox ping takes whole seconds for -i; -A sends the next ping on each reply.
        out = self.sh(f"ping -c {count} -W 1 -A -q {address}")
        match = re.search(r"([\d.]+)% packet loss", out)
        return float(match.group(1)) if match else 100.0

    def ssh_client_address(self):
        """The address this machine reaches the device from, as the device sees it."""
        return self.sh("echo $SSH_CLIENT").split(" ")[0] or None

    def upload_mbps(self, server, port, seconds):
        """Mbit/s the device sends to an iperf3 server in 4 streams, as the server received them,
        or None where iperf3 is missing or the run failed."""
        if not self.ok("command -v iperf3 >/dev/null"):
            return None
        out = self.sh(f"iperf3 -c {server} -p {port} -t {int(seconds)} -P 4 2>&1")
        match = re.search(r"^\[SUM\].*?([\d.]+) (K|M|G)bits/sec\s+receiver", out, re.M)
        if not match:
            return None
        scale = {"K": 0.001, "M": 1, "G": 1000}[match.group(2)]
        return float(match.group(1)) * scale

    # -- ath11k ----------------------------------------------------------------

    def ath11k_radio_settings(self, name):
        """phy -> value of an ath11k debugfs file of each radio."""
        rows = self.lines(f"""
            for file in /sys/kernel/debug/ieee80211/phy*/ath11k/{name}; do
                if [ -r "$file" ]; then
                    phy=$(echo "$file" | cut -d/ -f6)
                    echo "$phy $(cat "$file")"
                fi
            done""")
        settings = {}
        for row in rows:
            phy, value = row.split(maxsplit=1)
            settings[phy] = value
        return settings

    def soc_dp_counters(self):
        """{"<section> <name>": count} from every ath11k soc_dp_stats, e.g.
        "REO errors Frame OOR"; a section is a line that ends with a colon."""
        counters, section = {}, ""
        for line in self.lines("cat /sys/kernel/debug/ath11k/*/soc_dp_stats 2>/dev/null"):
            name, _, value = line.rpartition(":")
            if not name:
                section = line.rstrip(":").strip()
            elif value.strip().isdigit():
                counters[f"{section} {name.strip()}"] = int(value)
            elif not value.strip():
                section = name.strip()
        return counters

    @cached_property
    def nss_debugfs(self):
        """The NSS driver's debugfs directory, or None."""
        return self.sh("ls -d /sys/kernel/debug/*.nss 2>/dev/null | head -1") or None

    def nss_shapers(self):
        """device -> the NSS firmware shaper's settings and counters (all integers)."""
        if not self.nss_debugfs or not self.has(f"{self.nss_debugfs}/shaper"):
            return {}
        shapers = {}
        for line in self.lines(f"cat {self.nss_debugfs}/shaper"):
            name, _, rest = line.partition(" ")
            shapers[name] = {key: int(value) for key, value in re.findall(r"(\w+)=(-?\d+)", rest)}
        return shapers

    def nss_multicast_refusals(self):
        """reason -> how many multicast-to-unicast joins the NSS refused since boot."""
        if not self.nss_debugfs or not self.has(f"{self.nss_debugfs}/wifi_me"):
            return {}
        text = self.sh(f"cat {self.nss_debugfs}/wifi_me")
        refused = re.search(r"^refused:(.*)$", text, re.M)
        if not refused:
            return {}
        return {key: int(value) for key, value in re.findall(r"(\w+) (\d+)", refused.group(1))}

    def json_file(self, path):
        """A JSON file on the device, parsed, or None where it is missing or unreadable."""
        if not self.has(path):
            return None
        try:
            return json.loads(self.sh(f"cat {path}"))
        except ValueError:
            return None

    def file_age_s(self, path):
        return self.clock() - self.number(f"date -r {path} +%s", f"the age of {path}")

    def nss_log_position(self):
        """How many lines the NSS firmware has logged since it started: the sequence
        number of the newest line, plus the later ones a driver that keeps the oldest dropped."""
        first_line = self.sh(f"head -1 {self.nss_debugfs}/log")
        last_line = self.sh(f"tail -1 {self.nss_debugfs}/log")
        dropped = re.search(r"\[(\d+) lines arrived faster", first_line)
        newest = re.match(r"\[(\d+)\]", last_line)
        position = 0
        if dropped:
            position += int(dropped.group(1))
        if newest:
            position += int(newest.group(1))
        return position

    def nss_log_tail(self, lines):
        return self.lines(f"tail -{int(lines)} {self.nss_debugfs}/log")

    def nss_flow_counters(self):
        """The rejected and lost counts of the NSS flow table, by name."""
        text = self.sh(f"cat {self.nss_debugfs}/flows")
        counters = {}
        for line in text.splitlines():
            if line.startswith("bridged rejected"):
                prefix = "bridged"
            elif line.startswith(("rejected", "destroy")):
                prefix = line.split()[0]
            else:
                continue
            for name, value in re.findall(r"([a-z-]+) (\d+)", line):
                counters[f"{prefix} {name}"] = int(value)
        return counters

    def nss_connections_pushed(self):
        """How many connections the host has offered the NSS firmware since boot."""
        text = self.sh(f"grep -oE '^(bound|bridged on) .*pushed [0-9]+' {self.nss_debugfs}/flows")
        return sum(int(n) for n in re.findall(r"pushed (\d+)", text))

    def nss_buffer_ceiling(self):
        """The most buffers the host lends the NSS firmware, or None where the log no longer says."""
        said = re.findall(r"payload pool set to (\d+):", self.sh("dmesg | grep 'payload pool set to'"))
        return int(said[-1]) if said else None

    def nss_rx_ring_entries(self):
        """radio -> entries of its receive ring, as the NSS driver logged them; each entry holds a buffer."""
        rows = re.findall(r"radio (\d+) rxdma id \d+ base \S+ x(\d+)", self.sh("dmesg | grep 'rxdma id'"))
        return {int(radio): int(entries) for radio, entries in rows}

    @cached_property
    def ppe_debugfs(self):
        """The PPE driver's debugfs directory, or None."""
        return self.sh("ls -d /sys/kernel/debug/*.ppe 2>/dev/null | head -1") or None

    def ppe_offload_counters(self):
        """name -> count from the PPE flow offload's debugfs `offload` file."""
        if not self.ppe_debugfs or not self.has(f"{self.ppe_debugfs}/offload"):
            return {}
        text = self.sh(f"cat {self.ppe_debugfs}/offload")
        return {name: int(value) for name, value in re.findall(r"^(\w+)\s+(\d+)$", text, re.M)}

    def kernel_log_after(self, uptime_s):
        """Kernel log lines logged at or after an uptime."""
        stamped = ((re.match(r"(?:<\d+>)?\[\s*(\d+)\.\d+\]", line), line) for line in self.lines("dmesg"))
        return [line for stamp, line in stamped if stamp and int(stamp.group(1)) >= uptime_s]

    def firmware_crashes(self, since_uptime_s=0):
        """Kernel log lines that report a Wi-Fi firmware crash."""
        return [line for line in self.kernel_log_after(since_uptime_s) if re.search(FIRMWARE_CRASH, line)]

    def rx_refill_empty(self):
        """Per radio, how often an RX refill ring was found empty, or None if not counted."""
        out = self.sh("cat /sys/kernel/debug/ath11k/*/soc_dp_stats 2>/dev/null"
                      " | sed -n 's/^RX refill ring found empty: //p'")
        return [int(n) for n in out.split()] if out else None
