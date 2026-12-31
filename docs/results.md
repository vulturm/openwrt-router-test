# Reading the results

| Verdict | Meaning |
|---|---|
| PASS | as expected; the text beside it is what was measured |
| FAIL | broken; the text says what was found instead |
| WARN | passed, but worth a look (a firmware crash after `make crash` is fine) |
| SKIP | does not apply to this router or image; the text says why |

`make` exits with 0 when nothing failed. Any other status means a check failed
or the router could not be reached, so a deploy script can stop on it.

Error counters are read twice, 15 seconds apart. Every boot leaves a few errors
behind, so only one that is still happening fails. An old one may show as WARN.

## Changing the limits

The limits are in `devtest.toml`, each with a comment. To change one:

- for your network: put it in `devtest.local.toml` beside it (git ignores that file)
- for one run: set `DEVTEST_<NAME>`, such as `DEVTEST_MIN_FREE_MB=40`

The gateway to ping is the router's default route unless you set `gateway`.

## Latency under load

`make latency` pings an iperf3 server while iperf3 fills the link to it: upload, download,
then both at once. It shows the median and the latency that 95% of packets stay under.
High numbers mean that packets wait in a long queue (bufferbloat). A lost ping counts as 1 s.

The link that is measured is the one between the router and the iperf3 server. That
server is this machine, unless you name another. If this machine is on the router's
LAN, name one beyond the uplink that answers pings:

    latency_server = "192.0.2.50:5201"

To see what a shaper gains, say how to switch it. Each direction is measured three times
without it and three times with it, in turn, because a Wi-Fi uplink varies. It is started
again afterwards, also when a check fails; if the router cannot be reached, it does that by itself:

    shaper_off = "/etc/init.d/sqm stop"
    shaper_on = "/etc/init.d/sqm start"

A shaper on the router controls only what the router sends. A slow download is queued
on the other side of the link. The exception is the download shaper of `nss-wifi-drv`: it
holds the download below what the link carries, so that the senders slow down. It sees only
what the router forwards, not a download that ends at the router, and is then not compared.

## Comparing with the previous image

Each run is saved in `results/<router>/history.jsonl`. The last suite compares
this image with the last other image measured at a similar uptime, because
memory use settles over hours. So test the old image before you flash, and the
new one at the same uptime.

The uplink's speed is compared only when its signal is about the same.
