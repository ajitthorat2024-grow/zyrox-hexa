from zyrox.queue import backoff_seconds


def test_the_wait_doubles_each_time() -> None:
    assert [backoff_seconds(n, 1.0) for n in (1, 2, 3, 4)] == [30, 60, 120, 240]


def test_the_wait_never_passes_an_hour() -> None:
    assert backoff_seconds(30, 1.0) == 3600


def test_jitter_stays_within_twenty_percent() -> None:
    waits = [backoff_seconds(3) for _ in range(300)]
    assert all(96 <= w <= 144 for w in waits)
    assert len(set(waits)) > 1  # and it really varies, so retries do not all land together
