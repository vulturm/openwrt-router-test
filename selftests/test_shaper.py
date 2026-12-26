import subprocess

import pytest

from devtest import shaper


class Router:
    """Runs the commands here; `cut` is how many of the next ones the network loses."""

    cut = 0

    def ok(self, command):
        if self.cut:
            self.cut -= 1
            raise RuntimeError("ssh: no route to host")
        return subprocess.run(["sh", "-c", command], capture_output=True, timeout=10).returncode == 0


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(shaper, "PID", str(tmp_path / "pid"))
    monkeypatch.setattr(shaper.time, "sleep", lambda s: None)
    return tmp_path / "state"


def made(router, state, turn_on=None):
    return shaper.Shaper(router, f"echo 'off' > {state}", turn_on or f"echo 'on' > {state}")


def test_it_is_started_again_once_the_network_is_back(state):
    router = Router()
    switched = made(router, state)
    assert switched.off(60) and state.read_text() == "off\n"
    router.cut = 3
    assert switched.on() and state.read_text() == "on\n"


def test_the_device_starts_a_forgotten_shaper(state):
    router = Router()
    assert made(router, state).off(2) and state.read_text() == "off\n"
    router.ok("sleep 3")
    assert state.read_text() == "on\n"


def test_a_shaper_that_does_not_start_is_reported(state):
    switched = made(Router(), state, turn_on="false")
    assert switched.off(60)
    assert not switched.on()
