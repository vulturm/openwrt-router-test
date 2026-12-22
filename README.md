# openwrt-router-test

Checks an OpenWrt device after a deploy, so a new image or a hotpatch that
breaks something is caught before the clients notice. It logs in over SSH,
asks the device short questions with BusyBox commands, and prints what it
found. Nothing is installed or left running on the device.

Built on [pytest](https://docs.pytest.org) and
[testinfra](https://testinfra.readthedocs.io). Written for an ath11k access point with NSS offload, but a check that does
not apply to a device skips itself instead of failing.

## Running it

Run it from a machine whose SSH key the device accepts. The first run creates
a virtualenv in `.venv` with the two packages in `requirements.txt`.

    make test HOST=root@192.0.2.10                  every passive check, about 20 s
    make test HOST=root@192.0.2.10 ONLY=ath11k      only checks matching a name (pytest -k)
    make test HOST=root@192.0.2.10 ACTIVE=1         also the checks that change something briefly
    make crash HOST=root@192.0.2.10                 crash the Wi-Fi firmware, check the recovery
    make nss-crash HOST=root@192.0.2.10             fault and restart the NSS firmware, check the recovery
    make soak HOST=root@192.0.2.10 MINUTES=60       watch available memory for a leak
    make list                                         every check, without running any
    make selftest                                     the harness's own tests, no device

The exit status is 0 when nothing failed, 1 when a check failed and 2 when
the device could not be reached, so a deploy script can stop on it.

## Three kinds of check

- **Passive** (`make test`): reads state, changes nothing. Error counters are
  read twice, `delta_window_s` apart, so only an error that is still happening
  fails, not the few every boot leaves behind.
- **Active** (`ACTIVE=1`): changes something and puts it back, e.g. tears down
  the uplink's block-ack session and checks the firmware sets up a new one
  without a lost ping. No client is dropped, but the uplink may stall briefly.
  With `CLIENT=`, it also loads the NSS from a Wi-Fi client (see below).
- **Disruptive** (`make crash`, `make nss-crash`, `make soak`): `crash` makes the Wi-Fi firmware
  assert, so every client drops for about 20 s; the
  device runs it on its own. Crash tests keep 10.5 minutes apart, as the NSS firmware
  stays halted after more than 3 errors in 10 minutes. `nss-crash` faults the NSS
  firmware twice, then stops and starts it. After each step the network must be back, the buffer pool must have the
  same ceiling and its buffers, and kernel memory must not have grown. It needs
  an NSS driver with a `fault` file in debugfs.

## The guard

A device whose only way out is its own Wi-Fi uplink is cut off when a check
breaks that uplink. So a small script runs on the device beside every crash
test, and beside the active checks when the default route leaves through the
Wi-Fi uplink. If the gateway has not answered for 5 minutes, it saves the
kernel and system logs in `/root/devtest-failed.log` and reboots the device,
through `sysrq` if a normal reboot hangs. The run then reports which step the
network did not survive.

The guard stops with the checks, or by itself after 30 minutes if the machine
running them went away, and removes its files from `/tmp`; only the log of a
failure stays, until the next run. If it cannot start, nothing that needs it runs. It does
not help when the kernel itself hangs: keep a hand near the power plug.

## Loading the NSS from a client

The NSS firmware takes one buffer per accelerated connection, so a pool that is
too small shows only while a client opens many of them. Name one with `CLIENT=`,
an SSH destination this machine can log in to without a password:

    make test HOST=root@192.0.2.10 ACTIVE=1 CLIENT=phone
    make nss-crash HOST=root@192.0.2.10 CLIENT=phone

It must be on the device's own Wi-Fi and have `curl` (a phone with Termux will
do). For `load_seconds` it runs 24 uploads at a time to `load_url`, a public
speed test unless you set your own: about 1200 uploads of 3 MB a minute on a
fast link, so not over a metered one. Without `CLIENT=` these checks are skipped.

## Compared with the previous image

Every run keeps what it measured in `results/<device>/history.jsonl` (not in
git): unreclaimable slab, available memory, and the uplink's signal, rates and
retries. The checks in `test_75_history.py` compare this image with the last
other image measured at a similar uptime, since memory settles over hours. So
run `make test` on the old image before flashing, and at the same uptime on the
new one. The uplink counts only at a like signal: its geometry is fixed, so a
lower rate there points at the build; a client's link points at where its
owner stands.

## Reading the results

After pytest's own output comes a table, one line per check:

    Backhaul
      PASS  The uplink station is associated            phy2-sta0, -74 dBm, 576.4 Mbit/s
      FAIL  The gateway answers every ping              100% of 20 pings to 192.0.2.1 lost
    ath11k
      WARN  The Wi-Fi firmware has not crashed since boot   2 crashes since boot (...)
      SKIP  Station power save is tracked on every radio    this build has no peer_ps_state

- **PASS**: as expected; the text beside it is what was measured.
- **FAIL**: broken; the text says what was found instead.
- **WARN**: passed, but worth a look (a firmware crash after `make crash` is fine).
- **SKIP**: does not apply to this device or build.

## What "healthy" means

The thresholds are in `devtest.toml`: the memory that must stay available, how
recently the controller must have answered, how fast a crash must heal. Put
what is particular to your network in `devtest.local.toml` beside it (git
ignores it); its values win. One run can override any of them as
`DEVTEST_<NAME>`, e.g. `DEVTEST_MIN_FREE_MB=40`. The gateway to ping is the
device's default route unless `gateway` is set.

## Layout

| Path | What it holds |
|---|---|
| `tests/test_NN_<suite>.py` | the checks, one file per suite; the module docstring is the suite's title |
| `devtest/device.py` | `Device`: every question asked of the device, in one place |
| `devtest/recovery.py` | runs a crash on the device, detached, and waits for its result |
| `devtest/guard.py` | the script on the device that reboots it when its network stays away |
| `devtest/load.py` | the uploads from a Wi-Fi client |
| `devtest/config.py` | loads `devtest.toml` and the environment overrides |
| `conftest.py` | pytest wiring: the SSH connection, the fixtures, the results table |
| `selftests/` | unit tests of the harness's own logic |

## Adding a check

Put a function in the suite it belongs to. Its docstring is the line people
read, so say what healthy looks like. Ask the device through `device`, and
add a method to `Device` for anything another check could use too.

```python
def test_uplink_is_four_address(device, uplink):
    """The uplink is a 4-address station"""
    assert device.ok(f"iw dev {uplink} info | grep -q '4addr: on'"), f"{uplink} runs without 4-address mode"
```

- The assertion message is what a failure shows: write what was found, in plain words.
- `report.note(...)` adds what was measured to a pass; `report.warn(...)` turns a pass into a WARN.
- `pytest.skip("why")` when the check does not apply to this device or build.
- Keep each check to a few short commands: the whole run shares one SSH connection.
