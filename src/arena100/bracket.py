"""Canonical R1g seeding and knockout pairing."""
from dataclasses import dataclass

@dataclass(frozen=True)
class SeededBot:
    bot_id: str
    seed: int
    r1g_pnl: float

def accept_r1g_seeds(qualifiers: list[SeededBot]) -> list[SeededBot]:
    if len(qualifiers) != 73:
        raise ValueError("R1g must provide exactly 73 accepted qualifiers")
    ordered = sorted(qualifiers, key=lambda x: (-x.r1g_pnl, x.bot_id))
    if len({b.bot_id for b in ordered}) != 73:
        raise ValueError("Bot IDs must be unique")
    seeded = [SeededBot(b.bot_id, i + 1, b.r1g_pnl) for i, b in enumerate(ordered[:64])]
    return seeded

def first_knockout_pairings(seeds: list[SeededBot]) -> list[tuple[SeededBot, SeededBot]]:
    if len(seeds) != 64 or {b.seed for b in seeds} != set(range(1, 65)):
        raise ValueError("Knockout requires canonical seeds 1 through 64")
    by_seed = {b.seed: b for b in seeds}
    return [(by_seed[i], by_seed[65-i]) for i in range(1, 33)]
