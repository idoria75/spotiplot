"""The fair-shuffle sampler. Pure logic: no I/O, randomness comes from the given Random.

Weighting: a song's chance is proportional to 1 / (1 + gap) ** EXPONENT, where gap is how
many more plays it has than the least-played song still available in this round. Only the
gap matters, not the total: 1001 vs 1003 plays weighs like 1 vs 3 (and like 0 vs 2), so the
pull toward evening a playlist out doesn't fade as counts grow.

A round has no repeats: each song comes up once, and when all have, a new round starts
with every song again.

Songs are drawn one at a time, only as far ahead as someone looks (peek) or plays (take),
so the upcoming order is stable: what was shown next is what comes next.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# Strength of the bias. 2: a song with 0 plays more than the least played is 4x as likely
# as one with 1 more, 9x as likely as one with 2 more.
EXPONENT = 2.0


@dataclass(frozen=True)
class Candidate:
    uri: str
    plays: int


def weights(candidates: Iterable[Candidate], exponent: float = EXPONENT) -> dict[str, float]:
    items = list(candidates)
    if not items:
        return {}
    floor = min(c.plays for c in items)
    return {c.uri: 1.0 / (1 + c.plays - floor) ** exponent for c in items}


def chances(candidates: Iterable[Candidate], exponent: float = EXPONENT) -> dict[str, float]:
    """Probability of each candidate being the next pick."""
    w = weights(candidates, exponent)
    total = sum(w.values())
    return {uri: v / total for uri, v in w.items()} if total else {}


class ShuffleRound:
    """The upcoming order of one shuffle over a pool of songs."""

    def __init__(
        self, pool: Sequence[Candidate], rng: random.Random, exponent: float = EXPONENT
    ) -> None:
        # One entry per song, even if the context lists it twice.
        self._pool = {c.uri: c for c in pool}
        self._rng = rng
        self._exponent = exponent
        self._upcoming: list[str] = []  # drawn, not yet played
        self._undrawn: set[str] = set(self._pool)  # not yet drawn in the round being drawn
        self.rounds = 1  # rounds started while drawing

    @property
    def pool_size(self) -> int:
        return len(self._pool)

    def peek(self, n: int) -> list[Candidate]:
        """The next n songs (continuing into the next round if this one runs out)."""
        while len(self._upcoming) < n and self._draw():
            pass
        return [self._pool[uri] for uri in self._upcoming[:n]]

    def take(self) -> Candidate | None:
        """Consume the next song."""
        if not self._upcoming and not self._draw():
            return None
        return self._pool[self._upcoming.pop(0)]

    def mark_used(self, uri: str) -> None:
        """A song from the pool was heard outside the shuffle order (the one playing when the
        shuffle started, or one tapped by hand): it doesn't come up again this round."""
        if uri in self._upcoming:
            self._upcoming.remove(uri)
        self._undrawn.discard(uri)

    def _draw(self) -> bool:
        if not self._pool:
            return False
        if not self._undrawn:
            self._undrawn = set(self._pool)
            self.rounds += 1
        # Sorted so a given seed always gives the same order.
        left = [self._pool[uri] for uri in sorted(self._undrawn)]
        # A new round may start with the song that ended the last one: avoid that.
        if len(left) > 1 and self._upcoming:
            left = [c for c in left if c.uri != self._upcoming[-1]] or left
        w = weights(left, self._exponent)
        uri = self._rng.choices([c.uri for c in left], weights=[w[c.uri] for c in left])[0]
        self._undrawn.remove(uri)
        self._upcoming.append(uri)
        return True
