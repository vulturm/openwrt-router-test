"""Keeps a Wi-Fi client off every access point of the device for a while."""

PID = "/tmp/client-refusal.pid"   # not /tmp/devtest-*, which the end of any guarded run removes
LIFE_S = 180


class Refusal:
    """The client's MAC in the deny lists of hostapd. The device lifts it by itself after LIFE_S, should the tests be cut off."""

    def __init__(self, device, mac):
        self.device, self.mac = device, mac
        self.bsses = [bss for bss in device.bss_configs if not self._listed(bss, "deny_acl")]

    def _listed(self, bss, acl):
        return self.mac in self.device.sh(f"hostapd_cli -i {bss} {acl} SHOW").lower()

    def overruled_by(self):
        """The access points that let the client in whatever the deny list says: it is in their accept list."""
        return [bss for bss in self.bsses if self._listed(bss, "accept_acl")]

    def _each(self, command):
        return f"for bss in {' '.join(self.bsses)}; do hostapd_cli -i $bss deny_acl {command} {self.mac}; done"

    def start(self):
        """True once the client is refused everywhere."""
        timer = (f'echo $$ > {PID}; sleep {LIFE_S}; '
                 f'if [ "$(cat {PID} 2>/dev/null)" = $$ ]; then {self._each("DEL_MAC")}; rm -f {PID}; fi')
        return self.device.ok(f"rm -f {PID}; setsid sh -c '{timer}' >/dev/null 2>&1 </dev/null & "
                              f"sleep 1; test -s {PID} && {{ {self._each('ADD_MAC')}; }}")

    def lift(self):
        self.device.sh(f"{self._each('DEL_MAC')}; rm -f {PID}")
