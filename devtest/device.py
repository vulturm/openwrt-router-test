"""The device under test, as the checks see it: plain questions with plain answers.

Everything goes through testinfra's SSH backend, which keeps one connection open
for the whole run, so the device only ever runs short BusyBox commands.
"""

import re
from functools import cached_property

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

    def write(self, path, value, timeout_s=5):
        """Write a value to a sysfs or debugfs file; False if it failed or hung."""
        return self.ok(f"timeout {int(timeout_s)} sh -c 'echo {value} > {path}'")

    def tx_powers(self):
        """interface -> configured TX power in dBm, for every Wi-Fi interface."""
        rows = self.lines("iw dev | awk '/Interface/{i=$2} /txpower/{print i, $2}'")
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

    def nss_log_position(self):
        """How many lines the NSS firmware has logged since it started: the ones the
        ring buffer dropped plus the sequence number of its newest line."""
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

    def kernel_log_position(self):
        """Lines in the kernel log so far, to tell new lines from old."""
        return self.number("dmesg | wc -l", "the kernel log")

    def kernel_log_since(self, position):
        return self.lines(f"dmesg | tail -n +{int(position) + 1}")

    def rx_refill_empty(self):
        """Per radio, how often an RX refill ring was found empty, or None if not counted."""
        out = self.sh("cat /sys/kernel/debug/ath11k/*/soc_dp_stats 2>/dev/null"
                      " | sed -n 's/^RX refill ring found empty: //p'")
        return [int(n) for n in out.split()] if out else None
