# Crash tests and the guard

| | `make crash` | `make nss-crash` |
|---|---|---|
| What it breaks | the Wi-Fi firmware, four times | the NSS firmware twice, stops and starts it, then faults it with its file missing |
| Clients drop | three times, ~20 s each | four times, over a minute each |
| Needs | ath11k debugfs | an NSS driver with a `fault` file in debugfs |

The second crash of each comes while the radios scan, except the one with the
uplink: a recovery also has to end a scan the firmware never finished.

The last step of `make crash` crashes the firmware twice in a row, the second
time while the radios still restart from the first.

After each step the network must come back, with the same access points and TX
power, and nothing bad in the kernel log. `nss-crash` also checks that the
buffer pool is the same as before and that no kernel memory was lost.

Two crash tests must be 10.5 minutes apart: after more than 3 errors in 10
minutes the NSS firmware stays off until a reboot. A run that comes too early
skips itself and says how long to wait.

## `make stress`

Crashes the Wi-Fi firmware and the NSS firmware in turn, 5.5 minutes apart, while
a [client](helpers.md#make-stress-the-same-phone-with-iperf3) sends and receives
through the router. `ROUNDS=10` changes how many crashes, 6 by default.

A client that loses its network may move to another access point and stay there.
So each crash waits up to 5 minutes for the client's traffic to flow through the
router again. A client that stays away for 75 seconds gets its Wi-Fi restarted, if
you [say how](helpers.md#make-stress-the-same-phone-with-iperf3). If no traffic
comes, the run ends there and the first check fails: a crash without traffic would
test nothing new.

Do not run it on a router that others need: they lose the network each time.

## The guard

A router whose only way out is its own Wi-Fi is cut off when a test breaks that
link. So a small script runs on it during:

- every crash test
- `make active`, `make load` and `make wds`, when the default route goes through the Wi-Fi uplink

If the gateway has not answered for 5 minutes, the guard saves the logs and
reboots the router, by force if a normal reboot hangs. The table then says what
the network did not survive:

    FAIL  The network comes back after ...   the network did not come back after NSS fault 1; see /root/devtest-failed.log

The guard removes itself when the tests end, or after 30 minutes if the machine
running them went away. The log stays in `/root/devtest-failed.log` until the
next guarded run.

"The router rebooted on its own" means the guard did not do it: most likely the
kernel crashed. Look in `/sys/fs/pstore`, or where your image archives it.

A kernel that crashes can leave files that were just written empty. The tests
flush them to flash before each crash, but keep a backup of the router's
settings (`sysupgrade -b`) all the same.

If the guard cannot start, the tests that need it do not run. It cannot help a
kernel that has stopped: keep a hand near the power plug.

A kernel built with `CONFIG_PAGE_POISONING` and started with `page_poison=1` also
finds memory that a firmware writes to after it was freed. Both commands fail on
its `pagealloc:` lines.
