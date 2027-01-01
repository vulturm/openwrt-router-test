# openwrt-router-test

Checks an OpenWrt router after you flash it, so you find out what broke before
your Wi-Fi clients do. It logs in over SSH, asks short questions and prints a
table. Nothing gets installed on the router.

To also build the image and flash it, see
[openwrt-router-dev](https://github.com/vulturm/openwrt-router-dev), which runs these
tests after each deploy.

## Quick start

You need Python 3 and a router that accepts your SSH key. Write its address
once, in a file named `devtest.local.toml` (git ignores it):

    host = "root@192.0.2.10"

Then run:

    make test

It takes about 25 seconds, changes nothing, and ends with a table like this:

    Backhaul
      PASS  The uplink station is associated            phy2-sta0, -74 dBm, 576.4 Mbit/s
      FAIL  The gateway answers every ping              100% of 20 pings to 192.0.2.1 lost
    ath11k
      WARN  The Wi-Fi firmware has not crashed since boot   2 crashes since boot (...)
      SKIP  Station power save is tracked on every radio    this build has no peer_ps_state

`FAIL` is broken, `WARN` is worth a look, `SKIP` does not apply to your router.

## What you can run

| Command | What it does | Clients notice? |
|---|---|---|
| `make test` | reads the state of everything | no |
| `make active` | also breaks small things and puts them back | short stalls |
| `make load` | opens many connections from a phone, twice | slower for two minutes, off twice if on a dynamic VLAN |
| `make latency` | fills the uplink and measures the latency, with and without a shaper | slower for a minute, ten to fifteen with a shaper |
| `make wds` | tests the 4-address (WDS) link to a second router, and client isolation | those behind that router; one SSID, three times |
| `make crash` | crashes the Wi-Fi firmware, checks it recovers | off three times, ~20 s each |
| `make nss-crash` | crashes and restarts the NSS firmware | off four times, over a minute each |
| `make stress` | crashes both in turn, six times, while a phone sends and receives | **off six times in half an hour**, up to two minutes each |
| `make soak` | watches memory for a leak, 30 minutes | no |

`make latency` needs `iperf3` on the router and [a server](docs/results.md#latency-under-load).
`make load`, `make stress` and `make wds` need [a phone or a second router](docs/helpers.md).
`make help` prints every command, `make list` every check.

**Before anything but `make test` and `make soak`:** a small guard script runs
on the router and reboots it if it loses its network for 5 minutes. If the
kernel itself hangs, only the power plug helps, so do not run these on a router
you cannot reach.

## Read more when you need it

- [Examples](docs/examples.md): the usual situations, ready to copy
- [Reading the results](docs/results.md): thresholds, comparing two images
- [Crash tests and the guard](docs/crash-tests.md): what happens, where the logs are
- [Testing with a phone or a second router](docs/helpers.md): for `make load` and `make wds`
- [An Android phone on a USB cable](docs/adb-phone.md): bring it back to its Wi-Fi with `adb`
- [Adding a check](docs/adding-a-check.md): where things are, a short example

It was written for an ath11k access point with NSS offload. On other routers,
the checks that do not apply skip themselves.
