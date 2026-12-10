from __future__ import annotations

import random
from collections import Counter

from spotiplot.shuffle.engine import Candidate, ShuffleRound, chances, weights


def pool(*plays: int) -> list[Candidate]:
    return [Candidate(f"spotify:track:{i:03d}", p) for i, p in enumerate(plays)]


def order(candidates: list[Candidate], seed: int, n: int) -> list[str]:
    return [c.uri for c in ShuffleRound(candidates, random.Random(seed)).peek(n)]


def test_weights_use_the_gap_to_the_least_played():
    w = weights(pool(0, 1, 2))
    assert list(w.values()) == [1.0, 0.25, 1 / 9]
    assert weights(pool(1001, 1002, 1003)) == weights(pool(1, 2, 3)) == w
    assert weights([]) == {}


def test_chances_sum_to_one():
    c = chances(pool(0, 0, 3, 7))
    assert abs(sum(c.values()) - 1) < 1e-9
    assert c["spotify:track:000"] == c["spotify:track:001"] > c["spotify:track:002"]


def test_same_seed_same_order_new_seed_new_order():
    p = pool(*range(30))
    assert order(p, 7, 10) == order(p, 7, 10)
    assert order(p, 7, 10) != order(p, 8, 10)


def test_gap_invariance():
    low = pool(1, 3, 2, 5, 1)
    high = pool(1001, 1003, 1002, 1005, 1001)
    shifted = pool(0, 2, 1, 4, 0)
    for seed in range(20):
        assert order(low, seed, 5) == order(high, seed, 5) == order(shifted, seed, 5)


def test_no_repeats_within_a_round_then_a_new_round():
    p = pool(0, 1, 2, 3, 4)
    r = ShuffleRound(p, random.Random(1))
    first = [r.take().uri for _ in range(5)]
    assert sorted(first) == sorted(c.uri for c in p)
    second = [r.take().uri for _ in range(5)]
    assert sorted(second) == sorted(first)
    assert r.rounds >= 2


def test_peek_is_what_take_returns():
    r = ShuffleRound(pool(*range(12)), random.Random(3))
    shown = [c.uri for c in r.peek(10)]
    assert [r.take().uri for _ in range(10)] == shown


def test_peek_past_the_end_of_a_round_has_no_back_to_back_repeat():
    p = pool(0, 0, 0)
    for seed in range(50):
        shown = [c.uri for c in ShuffleRound(p, random.Random(seed)).peek(10)]
        assert len(shown) == 10
        assert all(a != b for a, b in zip(shown, shown[1:], strict=False))
        assert len(set(shown[:3])) == 3


def test_mark_used_removes_a_song_from_the_round():
    p = pool(0, 0, 0, 0)
    r = ShuffleRound(p, random.Random(5))
    upcoming = [c.uri for c in r.peek(2)]
    r.mark_used(upcoming[0])
    assert upcoming[0] not in [c.uri for c in r.peek(3)]
    r.mark_used("spotify:track:not-in-pool")  # ignored
    assert len(r.peek(3)) == 3


def test_strong_bias_toward_least_played():
    p = pool(0, 2)
    firsts = Counter(order(p, seed, 1)[0] for seed in range(10_000))
    ratio = firsts["spotify:track:000"] / firsts["spotify:track:001"]
    assert 7.5 < ratio < 10.5  # expected 9 (weights 1 and 1/9)


def test_never_played_dominate_a_well_played_playlist():
    p = pool(*([0] * 20 + [5] * 80))
    firsts = Counter(order(p, seed, 1)[0] for seed in range(4000))
    unplayed = sum(n for uri, n in firsts.items() if int(uri[-3:]) < 20) / 4000
    # Each 0-play song weighs 36x a 5-play one: 20 / (20 + 80/36) = 0.9 of first picks.
    assert 0.87 < unplayed < 0.93


def test_empty_and_single_song_pools():
    assert ShuffleRound([], random.Random(1)).peek(10) == []
    assert ShuffleRound([], random.Random(1)).take() is None
    one = ShuffleRound(pool(3), random.Random(1))
    assert [c.plays for c in one.peek(3)] == [3, 3, 3]  # only song: it repeats
    assert one.take().plays == 3 and one.take().plays == 3


def test_duplicate_entries_count_once():
    dup = [Candidate("a", 0), Candidate("a", 0), Candidate("b", 0)]
    assert ShuffleRound(dup, random.Random(1)).pool_size == 2
