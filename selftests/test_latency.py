import pytest

from devtest import latency

BUSYBOX = """PING 192.0.2.1 (192.0.2.1): 56 data bytes
64 bytes from 192.0.2.1: seq=0 ttl=64 time=4.078 ms
64 bytes from 192.0.2.1: seq=1 ttl=64 time=10.545 ms

--- 192.0.2.1 ping statistics ---
2 packets transmitted, 2 packets received, 0% packet loss
round-trip min/avg/max = 4.078/7.311/10.545 ms
"""
ONE_WAY = """[SUM]   0.00-1.00   sec  40.0 MBytes   336 Mbits/sec    0
[SUM]   0.00-5.00   sec   212 MBytes   356 Mbits/sec    0            sender
[SUM]   0.00-5.02   sec   210 MBytes   351 Mbits/sec                  receiver
"""
BOTH_WAYS = """[SUM][TX-C]   0.00-5.00   sec  62.0 MBytes   104 Mbits/sec   12            sender
[SUM][TX-C]   0.00-5.01   sec  60.0 MBytes   100 Mbits/sec                  receiver
[SUM][RX-C]   0.00-5.00   sec   700 MBytes  1.20 Gbits/sec    0            sender
[SUM][RX-C]   0.00-5.01   sec   690 MBytes  1.15 Gbits/sec                  receiver
"""


def test_round_trips_are_read_without_the_summary():
    assert latency.round_trips(BUSYBOX) == [4.078, 10.545]


def test_a_slow_ping_counts_for_as_long_as_it_took():
    times = [1.0] * 100 + [100.0]
    assert latency.percentile(times, 25) == 1.0
    assert latency.percentile(times, 75) == 100.0


def test_lost_pings_are_counted_but_not_the_one_under_way():
    assert latency.lost(BUSYBOX) == 0
    assert latency.lost(BUSYBOX.replace("2 packets transmitted", "3 packets transmitted")) == 0
    assert latency.lost(BUSYBOX.replace("seq=1 ", "seq=3 ").replace("2 packets transmitted", "5 packets transmitted")) == 2


class Loaded:
    def __init__(self, output):
        self.output = output

    def sh(self, command):
        return self.output


def test_no_answer_under_load_is_a_high_latency_not_a_failed_load():
    silent = "15 packets transmitted, 0 packets received, 100% packet loss\n"
    measured = latency.measure(Loaded(silent + ONE_WAY), "upload", "192.0.2.1", "192.0.2.1", 5201, 15)
    assert measured == {"p50": latency.LOST_MS, "p95": latency.LOST_MS, "lost": 14, "mbps": 351}
    with pytest.raises(latency.LoadFailed, match="answered no ping"):
        latency.measure(Loaded(silent), "idle", "192.0.2.1", "192.0.2.1", 5201, 15)


def test_even_times_give_that_time():
    assert latency.percentile([5.0] * 10, 50) == latency.percentile([5.0] * 10, 95) == 5.0


def test_throughput_is_what_arrived_in_both_directions():
    assert latency.throughput(ONE_WAY) == 351
    assert latency.throughput(BOTH_WAYS) == 1250


def test_a_load_that_did_not_run_says_why():
    with pytest.raises(latency.LoadFailed, match="unable to connect"):
        latency.throughput("iperf3: error - unable to connect to server\n")
    with pytest.raises(latency.LoadFailed, match="not found"):
        latency.throughput("sh: iperf3: not found\n")


def test_an_idle_link_runs_no_iperf():
    assert "iperf3" not in latency.command("idle", "192.0.2.1", "192.0.2.2", 5201, 10)
