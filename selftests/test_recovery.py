"""The result a crash script leaves on the device, no device needed."""

import subprocess

import pytest

from devtest import recovery


def test_steps_leave_out_what_was_not_read():
    steps = recovery.parse_steps("before back= running=1 ceiling=22528\nstopped back= running=0 ceiling=\n")
    assert steps == {"before": {"running": 1, "ceiling": 22528}, "stopped": {"running": 0}}


def test_shell_functions_parse():
    assert subprocess.run(["sh", "-n"], input=recovery.FUNCTIONS, text=True).returncode == 0


class Rebooting:
    """A device that drops off the network, then answers again."""

    def __init__(self, boot, result=""):
        self.boot, self.result, self.silent = boot, result, 2

    def ok(self, command):
        self.silent -= 1
        if self.silent >= 0:
            raise RuntimeError("ssh: no route to host")
        return bool(self.result)

    def boot_id(self):
        return self.boot

    def sh(self, command):
        return self.result if ".result" in command else "the network did not come back after NSS fault 1"


def test_a_result_is_awaited_through_a_dropped_network(monkeypatch):
    monkeypatch.setattr(recovery.time, "sleep", lambda s: None)
    assert recovery.wait_result(Rebooting("a", "12"), "crash", "a") == "12"


def test_a_reboot_fails_with_the_reason_the_device_saved(monkeypatch):
    monkeypatch.setattr(recovery.time, "sleep", lambda s: None)
    with pytest.raises(pytest.fail.Exception, match="did not come back after NSS fault 1"):
        recovery.wait_result(Rebooting("b"), "nss-crash", "a")
