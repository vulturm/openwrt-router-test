"""Switches the shaper off for a while. The device starts it again by itself, should the tests be cut off."""

import shlex
import time

PID = "/tmp/shaper-off.pid"   # not /tmp/devtest-*, which the end of any guarded run removes
ANSWER_S = 120                # an uplink that was just saturated may take a while to carry SSH again


class Shaper:
    def __init__(self, device, turn_off, turn_on):
        self.device, self.turn_off, self.turn_on = device, turn_off, turn_on
        self.is_off = False

    def off(self, at_most_s):
        """True once it is off. The device starts it again after `at_most_s`, whatever happens here."""
        timer = (f'echo $$ > {PID}; sleep {at_most_s}\n'
                 f'if [ "$(cat {PID} 2>/dev/null)" = $$ ]; then\n{self.turn_on}\nrm -f {PID}\nfi')
        self.is_off = True
        return self.device.ok(f"rm -f {PID}; setsid sh -c {shlex.quote(timer)} >/dev/null 2>&1 </dev/null & "
                              f"sleep 1; test -s {PID} && (\n{self.turn_off}\n)")

    def on(self):
        """True once it runs again; asks until the device answers. Does nothing when it was not switched off."""
        deadline = time.monotonic() + ANSWER_S
        while self.is_off and time.monotonic() < deadline:
            try:
                if not self.device.ok(f"(\n{self.turn_on}\n) && rm -f {PID}"):
                    return False
                self.is_off = False
            except RuntimeError:
                time.sleep(4)  # testinfra raises when SSH cannot connect
        return not self.is_off
