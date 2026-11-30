"""Official round and tournament scoring."""
from .config import QUARTERFINAL_ONWARD
from .models import RoundResult

def winner(a: RoundResult, b: RoundResult) -> RoundResult:
    if a.round_id != b.round_id:
        raise ValueError("Both results must belong to the same round")
    if a.round_id in QUARTERFINAL_ONWARD:
        a_ok = a.qualified and a.pnl > 0
        b_ok = b.qualified and b.pnl > 0
        if a_ok != b_ok:
            return a if a_ok else b
        if not a_ok and not b_ok:
            # Both failed the standing-winner requirement: no winner.
            raise ValueError("No eligible winner: both bots failed qualification/profitability")
    if a.qualified != b.qualified:
        return a if a.qualified else b
    if not a.qualified and not b.qualified:
        raise ValueError("No eligible winner: both bots failed participation")
    if a.pnl != b.pnl:
        return a if a.pnl > b.pnl else b
    if a.seed is None or b.seed is None:
        raise ValueError("A seed is required to resolve a tie")
    return a if a.seed < b.seed else b

def official_total(round_results: list[RoundResult]) -> float:
    """Sum independent round P&L; never compound bankroll between rounds."""
    return sum(result.pnl for result in round_results)
