"""Barge-in on the audio clock: count only the reply that was playing when the user spoke."""

from __future__ import annotations

import numpy as np

from scripts.bench_latency import playing_until_ms


def track(*loud: tuple[float, float], total_ms: float = 6000) -> tuple[np.ndarray, np.ndarray]:
    t = np.arange(0, total_ms, 1000 / 16000)
    a = np.zeros(t.size, np.int16)
    for s, e in loud:
        a[(t >= s) & (t < e)] = 3000
    return a, t


def test_stops_at_the_first_gap_not_at_the_next_reply() -> None:
    # reply playing until 1,040 ms; the reply to "stop" starts at 1,800 ms
    a, t = track((0, 1040), (1800, 4000))
    end = playing_until_ms(a, t, 1000, 4000)
    assert end is not None
    assert 1030 < end < 1041


def test_nothing_playing_at_onset() -> None:
    a, t = track((1800, 4000))
    assert playing_until_ms(a, t, 1000, 4000) is None
