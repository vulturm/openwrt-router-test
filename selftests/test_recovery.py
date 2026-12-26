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


def with_kernel_log(tmp_path, lines, body):
    (tmp_path / "kernel.log").write_text("".join(f"{line}\n" for line in lines))
    return run_functions(tmp_path, f"KERNEL_LOG={tmp_path}/kernel.log\nstart=200\n{body}", "123").strip()


def test_only_lines_since_the_crash_count(tmp_path):
    lines = ["[10.1] BUG: old", "[200.5] BUG: new", "[201.0] fine"]
    assert with_kernel_log(tmp_path, lines, "since_start 'BUG:'") == "1"


def test_the_longest_nss_restart_since_the_crash_counts(tmp_path):
    old = ["[10.0] nss: core 0 has crashed", "[90.0] nss: core 0 booted"]
    lines = old + ["[201.0] nss: core 0 has crashed", "[203.2] nss: core 0 booted",
                   "[210.0] nss: core 0 has crashed", "[221.0] nss: core 0 booted"]
    assert with_kernel_log(tmp_path, lines, "nss_restart_s") == "11"
    assert with_kernel_log(tmp_path, lines[:3], "nss_restart_s") == "999"
    assert with_kernel_log(tmp_path, old, "nss_restart_s") == ""


FAKE_KMSG = r"""
cat() {
    if [ ! -e "$KERNEL_LOG.ended" ]; then
        touch "$KERNEL_LOG.ended"
        printf '6,1,1000000,-;one\n4,2,2000000,-;nss:  fw[3] noise\n6,3,3000000,-;three\n'
        return 1
    fi
    printf '6,3,3000000,-;three\n6,7,7500000,-;seven\n'
    exec sleep 60
}
follow_kernel_log
"""


def test_the_kernel_log_is_followed_past_a_read_error(tmp_path):
    body = f"{FAKE_KMSG}\nsleep 1\ncommand cat $KERNEL_LOG"
    assert with_kernel_log(tmp_path, [], body).splitlines() == [
        "[1.000000] one", "[3.000000] three", "[7.500000] devtest: 3 lines overwritten unread", "[7.500000] seven"]


def test_a_kernel_log_that_stopped_is_reported(tmp_path):
    body = f"RESULT={tmp_path}/result\nLOG_STOPPED={recovery.LOG_STOPPED}\nsleep() {{ :; }}\ncatch_up_kernel_log"
    with_kernel_log(tmp_path, ["[201.0] fine"], body)
    assert (tmp_path / "result.part").read_text() == f"{recovery.LOG_STOPPED}\n"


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


class ShaperDevice:
    """A device whose shapers come back one read at a time."""
    def __init__(self, *reads):
        self.reads = list(reads)

    def nss_shapers(self):
        return dict.fromkeys(self.reads.pop(0) if len(self.reads) > 1 else self.reads[0])


def test_a_shaper_that_comes_back_later_is_not_missing(monkeypatch):
    monkeypatch.setattr("devtest.waiting.time.sleep", lambda s: None)
    device = ShaperDevice([], ["sta0"], ["sta0", "sta0:in"])
    assert recovery.shapers_missing(device, {"sta0", "sta0:in"}) == set()


def test_a_shaper_that_stays_away_is_named():
    assert recovery.shapers_missing(ShaperDevice(["sta0"]), {"sta0", "sta0:in"}, seconds=0) == {"sta0:in"}
