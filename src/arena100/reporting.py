"""Human-readable tournament summaries."""
from .config import OFFICIAL_ROUNDS
from .models import RoundResult
from .scoring import official_total

def bot_summary(results: list[RoundResult]) -> dict:
    unknown = sorted({r.round_id for r in results} - set(OFFICIAL_ROUNDS))
    if unknown:
        raise ValueError(f"Non-official round IDs: {unknown}")
    return {
        "bot_id": results[0].bot_id if results else None,
        "rounds": len(results),
        "official_pnl": official_total(results),
        "round_pnl": {r.round_id: r.pnl for r in results},
    }
