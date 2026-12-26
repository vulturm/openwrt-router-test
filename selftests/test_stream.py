from devtest.stream import longest_silence


def test_the_longest_silence_counts_both_ends():
    assert longest_silence([1, 2, 6, 7], since=0, until=8) == 4
    assert longest_silence([1, 2], since=0, until=9) == 7
    assert longest_silence([], since=3, until=8) == 5


def test_lines_outside_the_window_do_not_count():
    assert longest_silence([1, 5, 20], since=4, until=10) == 5
