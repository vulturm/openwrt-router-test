"""The result a crash script leaves on the device, no device needed."""

import subprocess

import pytest

from devtest import recovery


def test_steps_leave_out_what_was_not_read():
    steps = recovery.parse_steps("before back= running=1 ceiling=22528\nstopped back= running=0 ceiling=\n")
    assert steps == {"before": {"running": 1, "ceiling": 22528}, "stopped": {"running": 0}}


def test_shell_functions_parse():
    assert subprocess.run(["sh", "-n"], input=recovery.FUNCTIONS, text=True).returncode == 0


def run_functions(tmp_path, body, guard):
    (tmp_path / "guard").write_text(guard)
    script = f"GUARD={tmp_path}/guard STEP={tmp_path}/step GATEWAY=x GIVE_UP_S=0\n{recovery.FUNCTIONS}\n{body}"
    return subprocess.run(["sh"], input=script.replace("/tmp/last-crash-test", f"{tmp_path}/last"),
                          capture_output=True, text=True, timeout=10).stdout


def test_a_crash_script_ends_once_the_guard_is_gone(tmp_path):
    assert run_functions(tmp_path, "mark_crash one; echo crashed", "") == ""
    assert run_functions(tmp_path, "mark_crash one; echo crashed", "123") == "crashed\n"


def test_scans_leave_the_uplink_radio_alone():
    assert recovery.scan_interfaces(["phy1-ap1", "phy0-ap0", "phy1-ap0", "phy2-ap0"], "phy2-sta0") == ["phy0-ap0", "phy1-ap0"]
    assert recovery.scan_interfaces(["phy0-ap0"], None) == ["phy0-ap0"]


def test_only_a_running_scan_counts(tmp_path):
    iw = 'iw() { case "$2" in phy0-ap0) sleep 3;; *) return 1;; esac; }'
    body = f"{iw}\nSCAN_ON='phy0-ap0 phy1-ap0'\nstart_scans\necho $scanning"
    assert run_functions(tmp_path, body, "123") == "1\n"


def test_only_lines_since_the_crash_count(tmp_path):
    body = "dmesg() { printf '[   10.1] BUG: old\\n[  200.5] BUG: new\\n[  201.0] fine\\n'; }\nstart=200\nsince_start 'BUG:'"
    assert run_functions(tmp_path, body, "123").strip() == "1"


def test_waiting_for_the_network_has_an_end(tmp_path):
    assert run_functions(tmp_path, "mark_crash one; wait_network; echo back=$back", "123") == "back=0\n"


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
