# Adding a check

Put a function in the suite it belongs to, `tests/test_NN_<suite>.py`:

```python
def test_uplink_is_four_address(device, uplink):
    """The uplink is a 4-address station"""
    assert device.ok(f"iw dev {uplink} info | grep -q '4addr: on'"), f"{uplink} runs without 4-address mode"
```

- The docstring is the line people read in the table: say what healthy looks like.
- The assertion message is what a FAIL shows: say what was found, in plain words.
- `report.note(...)` adds a measurement to a PASS, `report.warn(...)` makes it a WARN.
- `pytest.skip("why")` when it does not apply to this router or image.
- Use a few short commands: the router may have only BusyBox.
- If it can cut the router off, mark its file `active`, so it runs only with `make active`, and the guard beside it.

Try it with `make test ONLY=<name>`. If you changed a parser, add a
sample of the output to `selftests/` and run `make selftest`, which needs no router.

## Where things are

| Path | What it holds |
|---|---|
| `tests/` | the checks, one file per suite; the module docstring is the suite's title |
| `devtest/device.py` | every question asked of the router |
| `devtest/config.py` | loads `devtest.toml` and the overrides |
| `devtest/guard.py` | the script that reboots a router cut off from its network |
| `devtest/recovery.py` | runs a crash on the router and waits for its result |
| `devtest/load.py` | the uploads of `make load` |
| `devtest/stream.py` | the open connection of `make roam` |
| `devtest/refusal.py` | keeps a client off this router for a while |
| `devtest/waiting.py` | waits until something is true |
| `devtest/latency.py` | the load and the pings of `make latency` |
| `devtest/shaper.py` | switches the shaper off for a while |
| `devtest/vlan_names.py` | other names for the VLAN interfaces, and back |
| `devtest/two_stations.py` | two clients of a VLAN, played by the second router |
| `devtest/wds_peer.py`, `devtest/responder.py` | moving the second router here, and the made-up hosts |
| `conftest.py` | the SSH connection, the fixtures, the results table |
| `selftests/` | tests of the harness itself |
