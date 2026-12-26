"""One open connection to a Wi-Fi client, and how long it falls silent."""

import subprocess
import threading
import time

EVERY_S = 0.2
SCRIPT = f"while echo {'x' * 1000}; do sleep {EVERY_S}; done"


def longest_silence(arrivals, since, until):
    """The longest time without a line between `since` and `until`."""
    times = [since, *(at for at in arrivals if since < at < until), until]
    return max(later - earlier for earlier, later in zip(times, times[1:]))


class ClientStream:
    """The client writes a line every EVERY_S over SSH while the block runs."""

    def __init__(self, client):
        self.client = client
        self.arrivals = []

    def __enter__(self):
        self._ssh = subprocess.Popen(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=0",
             self.client, SCRIPT],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, daemon=True).start()
        return self

    def _read(self):
        for _ in self._ssh.stdout:
            self.arrivals.append(time.monotonic())

    def __exit__(self, *_):
        self._ssh.kill()
        self._ssh.wait()

    def flowing(self):
        return bool(self.arrivals) and time.monotonic() - self.arrivals[-1] < 10 * EVERY_S

    def ended(self):
        return self._ssh.poll() is not None
