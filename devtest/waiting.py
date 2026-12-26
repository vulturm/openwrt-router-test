"""Waiting for something to become true."""

import time


def wait_until(true, seconds, every=1):
    """What `true()` returned last: the first truthy value, or a falsy one after `seconds`."""
    deadline = time.monotonic() + seconds
    while not (found := true()) and time.monotonic() < deadline:
        time.sleep(every)
    return found
