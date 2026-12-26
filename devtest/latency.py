"""Latency across a loaded link: what a packet waits behind the queue that the load builds."""

import re

STREAMS = 4
LOST_MS = 1000  # ping -A waits this long for an answer before it sends the next one
SETTLE_S = 3    # the load runs this long before the pings start, so that the queue has formed
OUTPUT = "/tmp/devtest-iperf"
DIRECTIONS = {"idle": None, "upload": "", "download": "-R", "both": "--bidir"}
MBITS = {"K": 0.001, "M": 1, "G": 1000}


class LoadFailed(Exception):
    """The load did not run, so the latency beside it says nothing."""


def command(direction, address, server, port, seconds):
    """Shell for the device: ping `address` for `seconds` while it loads the link to an iperf3 server."""
    # BusyBox ping takes whole seconds for -i; -A sends the next ping on each reply.
    ping = f"ping -A -w {seconds} -W 1 {address}"
    if DIRECTIONS[direction] is None:
        return ping
    load_s = seconds + SETTLE_S + 1
    return (f"timeout {load_s + 10} iperf3 --connect-timeout 5000 -c {server} -p {port} -t {load_s} -P {STREAMS} {DIRECTIONS[direction]} "
            f">{OUTPUT} 2>&1 & sleep {SETTLE_S}; {ping}; wait; cat {OUTPUT}; rm -f {OUTPUT}")


def round_trips(output):
    """The round-trip times in ms that ping printed, in order."""
    return [float(ms) for ms in re.findall(r"\btime=([\d.]+) ms", output)]


def lost(output):
    """How many pings got no answer. The last one does not count: ping ended while it was under way."""
    sent = re.search(r"^(\d+) packets transmitted", output, re.M)
    if not sent:
        raise LoadFailed("ping did not run")
    first = 1 if "icmp_seq=" in output else 0  # iputils counts from 1, BusyBox from 0
    answered = {int(number) for number in re.findall(r"seq=(\d+) .*time=", output)}
    return len(set(range(first, first + int(sent.group(1)) - 1)) - answered)


def percentile(times, percent):
    """The latency that a packet sent at any moment stays under with a probability of `percent`."""
    # The pings follow each other, so there are fewer of them while latency is high:
    # each one counts for as long as it took.
    reached, wanted = 0, sum(times) * percent / 100
    for ms in sorted(times):
        reached += ms
        if reached >= wanted:
            return ms
    raise ValueError("no round-trip times")


def throughput(output):
    """Mbit/s that arrived, both directions together, or LoadFailed with what iperf3 said."""
    rates = re.findall(r"^\[SUM\].*?([\d.]+) ([KMG])bits/sec.*\breceiver", output, re.M)
    if not rates:
        said = re.search(r"^iperf3: (.*)|.*(iperf3: not found)", output, re.M)
        raise LoadFailed(said.group(1) or said.group(2) if said else "iperf3 reported no throughput")
    return sum(float(rate) * MBITS[unit] for rate, unit in rates)


def measure(device, direction, address, server, port, seconds):
    """{'p50', 'p95': ms, 'lost': pings, 'mbps': Mbit/s or None when idle} for one direction of load."""
    output = device.sh(command(direction, address, server, port, seconds))
    mbps = None if direction == "idle" else throughput(output)
    answered, unanswered = round_trips(output), lost(output)
    if direction == "idle" and not answered:
        raise LoadFailed(f"{address} answered no ping")
    times = answered + [LOST_MS] * unanswered
    if not times:
        raise LoadFailed("ping sent too little to tell")
    return {"p50": percentile(times, 50), "p95": percentile(times, 95),
            "lost": unanswered, "mbps": mbps}
