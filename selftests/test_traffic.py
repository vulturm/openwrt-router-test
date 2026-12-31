"""The traffic to a client, no client needed."""

import pytest

from devtest import traffic
from devtest.traffic import address_of, mbps, wait_for_client


def test_the_address_is_the_one_ssh_would_use():
    assert address_of("ssh://someone@192.0.2.30:8022") == "192.0.2.30"
    assert address_of("someone@192.0.2.30") == "192.0.2.30"


def test_rates_are_per_direction():
    assert mbps((0, 1000000), (1000000, 3000000), 2) == (4, 8)


def test_a_station_that_counts_from_zero_again_has_no_rate():
    assert mbps((5000000, 5000000), (100, 200), 2) == (0, 0)


@pytest.fixture
def clock(monkeypatch):
    now = [0]
    monkeypatch.setattr(traffic.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(traffic.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


def test_a_client_that_stays_away_gets_its_wifi_restarted(clock):
    restarted = []
    found = wait_for_client(lambda: restarted and clock[0] > restarted[0] + 20 and (9, 9), lambda: False,
                            lambda: restarted.append(clock[0]), 300, 75)
    assert found == ((9, 9), 1)
    assert restarted == [75]


def test_a_client_that_is_here_is_left_alone(clock):
    assert wait_for_client(lambda: None, lambda: True, lambda: pytest.fail("restarted"), 300, 75) == (None, 0)


def test_a_short_absence_is_not_added_up(clock):
    assert wait_for_client(lambda: None, lambda: clock[0] % 60 == 0, lambda: pytest.fail("restarted"), 300, 75) == (None, 0)
