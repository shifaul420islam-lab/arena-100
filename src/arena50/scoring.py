"""Official per-round knockout result and tie-break logic."""
from dataclasses import dataclass
from .config import QUARTERFINAL_ONWARD

@dataclass(frozen=True)
class CompetitorResult:
    bot_id: str
    seed: int
    pnl_usd: float
    qualified: bool
    completed_round_trips: int

@dataclass(frozen=True)
class MatchDecision:
    winner_id: str | None
    loser_id: str | None
    reason: str

def decide_match(a: CompetitorResult, b: CompetitorResult, round_id: str) -> MatchDecision:
    if a.seed == b.seed:
        raise ValueError("Seeds must be unique within a match")
    # The full participation floor applies in every knockout round, not only
    # the quarterfinals: one completed round trip, $50 cumulative buys, and
    # 1,000 dollar-minutes are all represented by `qualified`.
    if not a.qualified and not b.qualified:
        return MatchDecision(None, None, "DOUBLE_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")
    if not a.qualified:
        return MatchDecision(b.bot_id, a.bot_id, "A_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")
    if not b.qualified:
        return MatchDecision(a.bot_id, b.bot_id, "B_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")
    if round_id in QUARTERFINAL_ONWARD:
        a_standing = a.pnl_usd > 0 and a.qualified
        b_standing = b.pnl_usd > 0 and b.qualified
        if a_standing and not b_standing:
            return MatchDecision(a.bot_id, b.bot_id, "A_PROFITABLE_AND_QUALIFIED")
        if b_standing and not a_standing:
            return MatchDecision(b.bot_id, a.bot_id, "B_PROFITABLE_AND_QUALIFIED")
        if not a_standing and not b_standing:
            return MatchDecision(None, None, "NO_PROFITABLE_QUALIFIED_WINNER")
    if a.pnl_usd > b.pnl_usd:
        return MatchDecision(a.bot_id, b.bot_id, "HIGHER_ROUND_PNL")
    if b.pnl_usd > a.pnl_usd:
        return MatchDecision(b.bot_id, a.bot_id, "HIGHER_ROUND_PNL")
    if a.seed < b.seed:
        return MatchDecision(a.bot_id, b.bot_id, "PNL_TIE_HIGHER_SEED")
    return MatchDecision(b.bot_id, a.bot_id, "PNL_TIE_HIGHER_SEED")
