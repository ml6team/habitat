"""Randomness as a hash of the seed and the draw's coordinates (ADR office-floor). Pure.

A draw depends only on what it is about (a day, a minute, a department, a case, an
agent), never on how many draws came before, so a regime that asks for one more
number cannot shift the arrivals another regime sees.
"""

from statistics import NormalDist

from .canonical import canonical_json, sha256_hex

_SCALE = float(2**64)
_EXACT_BETA = 40
_STANDARD = NormalDist()


def uniform(seed: int, *coordinates: object) -> float:
    """A number in [0, 1) fixed by the seed and the coordinates."""
    digest = sha256_hex(canonical_json([seed, *(str(c) for c in coordinates)]))
    return int(digest[:16], 16) / _SCALE


def beta_draw(seed: int, coordinates: tuple[object, ...], a: int, b: int) -> float:
    """A draw from Beta(a, b) for whole a, b >= 1: the a-th smallest of a + b - 1 uniforms
    when that is small, a normal approximation beyond (Thompson sampling, note 032)."""
    if a < 1 or b < 1:
        raise ValueError("Beta parameters are whole numbers of at least 1")
    n = a + b - 1
    if n <= _EXACT_BETA:
        draws = sorted(uniform(seed, *coordinates, i) for i in range(n))
        return draws[a - 1]
    mean = a / (a + b)
    sd = (a * b / ((a + b) ** 2 * (a + b + 1))) ** 0.5
    u = min(max(uniform(seed, *coordinates, "normal"), 1e-12), 1 - 1e-12)
    return min(max(mean + sd * _STANDARD.inv_cdf(u), 0.0), 1.0)
