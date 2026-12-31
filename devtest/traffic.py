"""iperf3 traffic between this machine and a Wi-Fi client, both ways at once, that starts again when a crash ends it."""

import re
import subprocess
import threading
import time

PORT = 5298
SERVER = f"[i]perf3 -s -D -p {PORT}"  # for pkill -f, which would end its own shell without the brackets
RUN_S = 30
RETRY_S = 3
SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5")


class TrafficError(Exception):
    """The client cannot take the traffic."""


def address_of(client):
    """The host in an SSH destination: `phone`, `user@phone` or `ssh://user@phone:8022`, as ssh resolves it."""
    out = subprocess.run(["ssh", "-G", client], capture_output=True, text=True, timeout=10).stdout
    match = re.search(r"^hostname (\S+)", out, re.M)
    return match and match.group(1)


def mbps(before, after, seconds):
    """(received, sent) in Mbit/s between two (rx, tx) byte counts; none when a station came back and counts from 0."""
    return tuple(max(0, b - a) * 8 / 1e6 / seconds for a, b in zip(before, after))


def wait_for_client(loaded, here, restart_wifi, seconds, away_s):
    """What `loaded()` returns once the traffic flows, or None after `seconds`. Each time the client
    has not been `here()` for `away_s`, its Wi-Fi is restarted. Returns that and how many restarts."""
    now = time.monotonic()
    deadline, last_here, restarts = now + seconds, now, 0
    while not (found := loaded()) and time.monotonic() < deadline:
        if here():
            last_here = time.monotonic()
        elif time.monotonic() - last_here >= away_s:
            restart_wifi()
            restarts += 1
            last_here = time.monotonic()
        time.sleep(1)
    return found or None, restarts


class ClientTraffic:
    """Runs while the block does."""

    def __init__(self, client):
        self.client, self.address = client, address_of(client)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        if not self._serve():
            raise TrafficError(f"{self.client} does not answer, or has no iperf3")
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join(RUN_S + 20)
        self._on_client(f"pkill -f '{SERVER}'")

    def _on_client(self, command):
        try:
            return subprocess.run([*SSH, self.client, command], capture_output=True, timeout=20).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def _serve(self):
        # A second server on the port ends at once, so this does no harm while one runs.
        return self._on_client(f"command -v iperf3 >/dev/null && {{ iperf3 -s -D -p {PORT}; true; }}")

    def _run(self):
        while not self._stop.is_set():
            try:
                done = subprocess.run(["iperf3", "-c", self.address, "-p", str(PORT), "-t", str(RUN_S), "-P", "4", "--bidir",
                                       "--connect-timeout", "5000"], capture_output=True, timeout=RUN_S + 15).returncode == 0
            except subprocess.TimeoutExpired:
                done = False
            if not done:
                self._stop.wait(RETRY_S)
                self._serve()
