from tests.test_90_soak import loss_per_hour


def test_a_steady_device_loses_nothing():
    assert loss_per_hour([(0, 200), (60, 200), (120, 200)]) == 0.0


def test_a_leak_is_measured_per_hour():
    assert round(loss_per_hour([(0, 200), (1800, 195), (3600, 190)]), 1) == 10.0


def test_a_gain_counts_as_no_loss_and_one_sample_as_none():
    assert loss_per_hour([(0, 100), (3600, 120)]) == 0.0
    assert loss_per_hour([(0, 100)]) == 0.0
