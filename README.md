# openwrt-router-test

Checks an OpenWrt router after you flash it, so you find out what broke before
your Wi-Fi clients do. It logs in over SSH, asks short questions and prints a
table. Nothing gets installed on the router.

## Quick start

You need Python 3 and a router that accepts your SSH key.

    make test HOST=root@192.0.2.10

It takes about 25 seconds, changes nothing, and ends with a table like this:

    Backhaul
      PASS  The uplink station is associated            phy2-sta0, -74 dBm, 576.4 Mbit/s
      FAIL  The gateway answers every ping              100% of 20 pings to 192.0.2.1 lost
    ath11k
      WARN  The Wi-Fi firmware has not crashed since boot   2 crashes since boot (...)
      SKIP  Station power save is tracked on every radio    this build has no peer_ps_state

`FAIL` is broken, `WARN` is worth a look, `SKIP` does not apply to your router.

## What you can run

Add `HOST=root@192.0.2.10` to each command.

| Command | What it does | Clients notice? |
|---|---|---|
| `make test` | reads the state of everything | no |
| `make test ONLY=nss` | only the checks with that word in their name | no |
| `make test ACTIVE=1` | also breaks small things and puts them back | short stalls |
| `make crash` | crashes the Wi-Fi firmware, checks it recovers | off for ~20 s |
| `make nss-crash` | crashes and restarts the NSS firmware | off three times |
| `make soak MINUTES=60` | watches memory for a leak | no |

`make list` prints every check. `make help` prints every command.

**Before `ACTIVE=1` or a crash test:** a small guard script runs on the router
and reboots it if it loses its network for 5 minutes. If the kernel itself
hangs, only the power plug helps, so do not run these on a router you cannot reach.

## Read more when you need it

- [Examples](docs/examples.md): the usual situations, ready to copy
- [Reading the results](docs/results.md): thresholds, comparing two images
- [Crash tests and the guard](docs/crash-tests.md): what happens, where the logs are
- [Testing with a phone or a second router](docs/helpers.md): `CLIENT=` and `CHILD=`
- [Adding a check](docs/adding-a-check.md): where things are, a short example

It was written for an ath11k access point with NSS offload. On other routers,
the checks that do not apply skip themselves.
