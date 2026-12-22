# Examples

The router is `root@192.0.2.10` in all of these.

**You are about to flash a new image.** Run the tests before and after, at a
similar uptime, so the new image is compared with the old one:

    make test HOST=root@192.0.2.10
    # flash, wait for the router to come back
    make test HOST=root@192.0.2.10

**You want a deploy script to stop when something is broken:**

    make test HOST=root@192.0.2.10 || exit 1

**You are chasing one problem.** `ONLY=` takes a word from the name of a check
or its file, and `or` / `not`:

    make test HOST=root@192.0.2.10 ONLY=backhaul
    make test HOST=root@192.0.2.10 ONLY="nss or ath11k"

**You changed something in the Wi-Fi driver:**

    make test HOST=root@192.0.2.10 ACTIVE=1
    make crash HOST=root@192.0.2.10

**You changed something in the NSS driver.** A phone on the router's Wi-Fi adds
the load that finds refused connections:

    make nss-crash HOST=root@192.0.2.10 CLIENT=phone
    make test HOST=root@192.0.2.10 ACTIVE=1 CLIENT=phone ONLY=loaded

**You changed something about 4-address (WDS) links.** A second OpenWrt router
is moved behind this one for the test:

    make test HOST=root@192.0.2.10 ACTIVE=1 CHILD=root@192.0.2.20 ONLY=child
    make aging HOST=root@192.0.2.10 CHILD=root@192.0.2.20

**You suspect a memory leak:**

    make soak HOST=root@192.0.2.10 MINUTES=60

**One limit does not fit your router.** Any value in `devtest.toml` can be
changed for one run:

    DEVTEST_MIN_FREE_MB=40 make test HOST=root@192.0.2.10

How to set up `CLIENT=` and `CHILD=` is in [helpers.md](helpers.md).
