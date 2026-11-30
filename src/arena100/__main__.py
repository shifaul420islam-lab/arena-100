"""CLI entry point."""
from .config import TournamentConfig, OFFICIAL_ROUNDS
from .audit import initial_audit_status

def main():
    cfg = TournamentConfig()
    print("ARENA 100 — Stage 1 foundation")
    print(f"Bot slots: {cfg.bot_slots}")
    print(f"Market universe: {cfg.market_universe}")
    print(f"Official rounds: {', '.join(OFFICIAL_ROUNDS)}")
    print("Live data integration: NOT IMPLEMENTED")
    print("Strategy execution: NOT IMPLEMENTED")
    print(f"Initial audit status: {initial_audit_status()}")

if __name__ == "__main__":
    main()
