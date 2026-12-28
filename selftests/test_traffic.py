"""The traffic to a client, no client needed."""

from devtest.traffic import address_of, mbps


def test_the_address_is_the_one_ssh_would_use():
    assert address_of("ssh://someone@192.0.2.30:8022") == "192.0.2.30"
    assert address_of("someone@192.0.2.30") == "192.0.2.30"


def test_rates_are_per_direction():
    assert mbps((0, 1000000), (1000000, 3000000), 2) == (4, 8)


def test_a_station_that_counts_from_zero_again_has_no_rate():
    assert mbps((5000000, 5000000), (100, 200), 2) == (0, 0)
