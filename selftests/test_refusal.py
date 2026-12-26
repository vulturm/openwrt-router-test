import subprocess

import pytest

from devtest import refusal

MAC = "aa:bb:cc:dd:ee:ff"


class Router:
    """Runs the commands here, with a hostapd_cli that keeps its deny lists in files."""

    bss_configs = {"ap0": {}, "ap1": {}}

    def __init__(self, path):
        self.path = path
        (path / "hostapd_cli").write_text(f"""#!/bin/sh
list={path}/$2.$3
case "$4" in
    SHOW) cat "$list" 2>/dev/null;;
    ADD_MAC) echo "$5 VLAN_ID=0" >> "$list";;
    DEL_MAC) sed -i "/$5/d" "$list";;
esac
""")
        (path / "hostapd_cli").chmod(0o755)

    def run(self, command):
        return subprocess.run(["sh", "-c", f"PATH={self.path}:$PATH; {command}"], capture_output=True, text=True, timeout=10)

    def sh(self, command):
        return self.run(command).stdout.strip()

    def ok(self, command):
        return self.run(command).returncode == 0

    def denies(self, bss):
        return MAC in self.sh(f"hostapd_cli -i {bss} deny_acl SHOW")


@pytest.fixture
def router(tmp_path, monkeypatch):
    monkeypatch.setattr(refusal, "PID", str(tmp_path / "pid"))
    monkeypatch.setattr(refusal, "LIFE_S", 2)
    return Router(tmp_path)


def test_a_refusal_leaves_the_configured_deny_list_alone(router):
    router.sh(f"hostapd_cli -i ap1 deny_acl ADD_MAC {MAC}")
    refused = refusal.Refusal(router, MAC)
    assert refused.start() and router.denies("ap0")
    refused.lift()
    assert not router.denies("ap0") and router.denies("ap1")


def test_the_device_lifts_a_forgotten_refusal(router):
    assert refusal.Refusal(router, MAC).start() and router.denies("ap1")
    router.sh("sleep 3")
    assert not router.denies("ap0") and not router.denies("ap1")


def test_an_accept_list_overrules_the_refusal(router):
    router.sh(f"hostapd_cli -i ap1 accept_acl ADD_MAC {MAC}")
    assert refusal.Refusal(router, MAC).overruled_by() == ["ap1"]
