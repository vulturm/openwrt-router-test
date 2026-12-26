# Examples

These use the router named in `devtest.local.toml`. For another one, add
`HOST=root@192.0.2.11` to any command.

**You are about to flash a new image.** Run the tests before and after, at a
similar uptime, so the new image is compared with the old one:

    make test
    # flash, wait for the router to come back
    make test

**You want a deploy script to stop when something is broken:**

    make test || exit 1

**You are chasing one problem.** `ONLY=` takes a word from the name of a check
or its file:

    make test ONLY=backhaul
    make test ONLY="nss or ath11k"

**You changed something in the Wi-Fi driver:**

    make active
    make crash

**You changed something in the NSS driver:**

    make load
    make nss-crash

**Calls and games stutter while something uploads:**

    make latency

**You changed something about 4-address (WDS) links:**

    make wds
    make aging      # 6 more minutes: a silent host must be forgotten

**You suspect a memory leak:**

    make soak MINUTES=60

**One limit does not fit your router.** Change any value of `devtest.toml` for
one run:

    DEVTEST_MIN_FREE_MB=40 make test
