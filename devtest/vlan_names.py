"""Dynamic VLAN interfaces that go by another name for a while."""

import re
import time

CONFIGS = "/var/run/hostapd-phy*.conf"
APPEAR_S = 30


def renamed_config(config, vlan_files):
    """hostapd's config text with other VLAN files, `vlan_files` being bss -> path."""
    lines, bss = [], None
    for line in config.splitlines():
        key, _, value = line.partition("=")
        if key in ("interface", "bss"):
            bss = value
        if key == "vlan_file" and bss in vlan_files:
            # hostapd is given a new BSS only for a change outside the files its config names.
            lines += [f"vlan_file={vlan_files[bss]}", "max_num_sta=2000"]
        elif not (key == "max_num_sta" and bss in vlan_files):
            lines.append(line)
    return "\n".join(lines) + "\n"


def write_private(device, path, text):
    """Write a file only hostapd's user may read: it holds Wi-Fi keys, so no error may show the command."""
    try:
        written = device.ok(f"umask 077; cat > {path} <<'DEVTEST_END' || exit 1\n{text}DEVTEST_END\n"
                            f"chown network {path} 2>/dev/null || true")
    except RuntimeError:
        written = False
    assert written, f"could not write {path}"


def load_config(device, path, config):
    """Have hostapd run the radio of the config file `path` with the file `config`."""
    phy = re.search(r"hostapd-(.+)\.conf$", path).group(1)
    name, _, radio = phy.partition(".")
    return device.ok(f"""ubus call hostapd config_set '{{"phy":"{name}","radio":{radio or -1},"""
                     f""""config":"{config}","prev_config":""}}' >/dev/null""")


class RenamedVlans:
    """The interfaces of one VLAN under names without a number, until put_back().

    Only hostapd is told, from files in /tmp: the settings stay, so a reboot undoes it too."""

    def __init__(self, device, vid):
        self.device, self.vid = device, vid
        by_bss = {bss: vlans for bss, vlans in device.bss_vlans().items() if vid in vlans}
        self.names = {bss: f"devtest-{letter}" for bss, letter in zip(sorted(by_bss), "abcdefgh")}
        self.bridges = {interface: device.bridge_of(interface) for vlans in by_bss.values()
                        for interface in vlans.values()}
        self.bridge = {bss: self.bridges[vlans[vid]] for bss, vlans in by_bss.items()}
        self.vlans = by_bss
        self.configs = {}

    def rename(self):
        """Give the interfaces their other names; None, or what went wrong."""
        for path in self.device.lines(f"ls {CONFIGS}"):
            config = self.device.sh(f"cat {path}")
            here = {bss: f"/tmp/devtest-{bss}.vlan" for bss in self.names
                    if re.search(rf"^(interface|bss)={re.escape(bss)}$", config, re.M)}
            if not here:
                continue
            for bss, vlan_file in here.items():
                rows = [f"{vid} {self.names[bss] if vid == self.vid else interface}"
                        for vid, interface in self.vlans[bss].items()]
                write_private(self.device, vlan_file, "\n".join(rows) + "\n")
            copy = f"/tmp/devtest-{path.rsplit('/', 1)[1]}"
            write_private(self.device, copy, renamed_config(config, here))
            self.configs[path] = copy
            if not load_config(self.device, path, copy):
                return f"hostapd did not take {copy}"
        for bss, name in self.names.items():
            if not self._wait_for(name):
                return f"hostapd made no {name}"
            if not self.device.ok(f"ip link set {name} master {self.bridge[bss]} up"):
                return f"{name} could not join {self.bridge[bss]}"
        return None

    def put_back(self):
        """Undo rename(); None, or what is still wrong."""
        for path in self.configs:
            load_config(self.device, path, path)
        deadline = time.monotonic() + APPEAR_S
        while True:
            wrong = [i for i, bridge in self.bridges.items() if self.device.bridge_of(i) != bridge]
            if not wrong or time.monotonic() > deadline:
                break
            time.sleep(1)
        self.device.sh("rm -f /tmp/devtest-hostapd-*.conf /tmp/devtest-*.vlan")
        return f"not back in their bridge: {', '.join(wrong)}" if wrong else None

    def _wait_for(self, interface):
        deadline = time.monotonic() + APPEAR_S
        while not self.device.has(f"/sys/class/net/{interface}"):
            if time.monotonic() > deadline:
                return False
            time.sleep(1)
        return True
