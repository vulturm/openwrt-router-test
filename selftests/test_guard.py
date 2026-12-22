"""The guard's script, run here with a gateway that never answers and a harmless reboot."""

import subprocess

import pytest

from devtest import guard


@pytest.fixture
def run_guard(tmp_path):
    """Runs the guard with stand-ins for the commands it uses; returns the files it left."""
    def run(ping, reboot="touch $DIR/rebooted", **settings):
        stand_ins = {"ping": ping, "reboot": reboot, "logread": "echo a log", "dmesg": "true", "sync": "true"}
        for name, body in stand_ins.items():
            command = tmp_path / name
            command.write_text(f"#!/bin/sh\nDIR={tmp_path}\n{body}\n")
            command.chmod(0o755)
        (tmp_path / "step").write_text("a test\n")
        text = guard.script(pid=tmp_path / "pid", step=tmp_path / "step", self_path=tmp_path / "script",
                            failed=tmp_path / "failed", sysrq=tmp_path / "sysrq", grace_s=0.3, every_s=0.1, **settings)
        subprocess.run(["sh", "-c", text, "guard", "192.0.2.1"], timeout=10, check=True,
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin"})
        return {path.name: path.read_text() for path in tmp_path.iterdir()}
    return run


def test_a_silent_gateway_saves_the_logs_and_reboots(run_guard):
    left = run_guard("exit 1", silence_s=1)
    assert left["failed"].startswith("the network did not come back after a test\n")
    assert "a log" in left["failed"]
    assert "rebooted" in left


def test_a_reboot_that_hangs_is_forced(run_guard):
    assert run_guard("exit 1", reboot="sleep 3", silence_s=1)["sysrq"] == "b\n"


def test_an_answering_gateway_ends_the_guard_at_its_age(run_guard):
    assert not {"rebooted", "sysrq", "pid", "step"} & run_guard("exit 0", silence_s=1, life_s=1).keys()


def test_removing_the_pid_file_stops_the_guard(run_guard):
    assert not {"rebooted", "sysrq"} & run_guard("rm $DIR/pid; exit 1", silence_s=5).keys()
