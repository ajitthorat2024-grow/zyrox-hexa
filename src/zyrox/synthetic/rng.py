"""Seeded random streams, one per named part, so changing one part never moves another."""

import hashlib
import random

SEED = 20261211


def rng(seed: int, *parts: str) -> random.Random:
    """An independent, repeatable stream for `seed` and the named `parts`."""
    digest = hashlib.sha256(":".join([str(seed), *parts]).encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))
