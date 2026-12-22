"""Sequential screens (design note 154 §4): a sequential probability ratio test on a screen's
paired wins and losses, so a clear screen stops early and a promising one is asked more. Pure.

The screen asks in rounds of `ROUND` asks per point and arm. After each round the discordant
pairs so far (a win: the candidate right where the start's ask of the same number was wrong;
a loss: the other way) are tested: H0, a discordant pair is a win with probability 1/2 (the
change is no better); H1, with probability `P1`. The log-likelihood ratio crossing
log((1 - beta) / alpha) stops the screen "better"; crossing log(beta / (1 - alpha)) stops it
"no better"; between the bounds at the cap (`CAP` asks) it is "not settled", never "no better"
(B154.8). Wald's bounds keep the error rates near `alpha` and `beta`; truncation at the cap
only lowers both. `operating` measures them exactly for a given number of discordant pairs a
round, and `scripts/sprt_validation.py` replays the record's screens.
"""

import math
from collections.abc import Sequence
from typing import Final, Literal

SequentialDecision = Literal["better", "no_better", "continue"]

# Asks per point and arm in one round, note 143's fixed asks, and the most a screen asks.
ROUND: Final = 5
FIXED: Final = 10
CAP: Final = 20
# The error rates the test keeps, and the win rate of a discordant pair it is built to find.
ALPHA: Final = 0.05
BETA: Final = 0.2
P1: Final = 0.8


def bounds(alpha: float = ALPHA, beta: float = BETA) -> tuple[float, float]:
    """Wald's bounds on the log-likelihood ratio: (stop no better, stop better)."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)


def llr(wins: int, losses: int, p1: float = P1) -> float:
    """The log-likelihood ratio of H1 (a discordant pair is a win with probability `p1`)
    against H0 (one half) after `wins` and `losses`."""
    return wins * math.log(p1 / 0.5) + losses * math.log((1 - p1) / 0.5)


def decision(
    wins: int, losses: int, *, alpha: float = ALPHA, beta: float = BETA, p1: float = P1
) -> SequentialDecision:
    """B154.7: whether the wins and losses so far cross a bound."""
    low, high = bounds(alpha, beta)
    found = llr(wins, losses, p1)
    if found >= high:
        return "better"
    if found <= low:
        return "no_better"
    return "continue"


def needs_more(wins: int, losses: int, asked: int) -> bool:
    """B154.7: whether a screen asks another round: still between the bounds, below the cap,
    and either below note 143's ten asks or promising (more likely better than not, by the
    test's own ratio). One between the bounds and not promising stops at ten asks."""
    if asked >= CAP or decision(wins, losses) != "continue":
        return False
    return asked < FIXED or llr(wins, losses) > 0


def replay(rounds: Sequence[tuple[int, int]]) -> tuple[SequentialDecision, int]:
    """The decision a screen reaches over its rounds' (wins, losses), in order, and the rounds
    it asked: it stops at the first round that crosses a bound; past the last round it is not
    settled ("continue")."""
    wins = losses = 0
    for asked, (won, lost) in enumerate(rounds, start=1):
        wins, losses = wins + won, losses + lost
        found = decision(wins, losses)
        if found != "continue":
            return found, asked
    return "continue", len(rounds)


def operating(pairs_a_round: int, p: float, rounds: int = CAP // ROUND) -> dict[str, float]:
    """The probability of each ending for a screen with `pairs_a_round` discordant pairs a
    round, each a win with probability `p`, over at most `rounds` rounds: exact, by the
    distribution of (wins, losses) among the screens still going."""
    going: dict[tuple[int, int], float] = {(0, 0): 1.0}
    ended = {"better": 0.0, "no_better": 0.0, "continue": 0.0}
    for _ in range(rounds):
        nxt: dict[tuple[int, int], float] = {}
        for (wins, losses), mass in going.items():
            for won in range(pairs_a_round + 1):
                chance = math.comb(pairs_a_round, won) * p**won * (1 - p) ** (pairs_a_round - won)
                key = (wins + won, losses + pairs_a_round - won)
                found = decision(*key)
                if found == "continue":
                    nxt[key] = nxt.get(key, 0.0) + mass * chance
                else:
                    ended[found] += mass * chance
        going = nxt
    ended["continue"] = sum(going.values())
    return ended
