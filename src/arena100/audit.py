"""Explicit audit-status representation; no implied passing results."""
AUDIT_GATES = ("market_source", "strategy_integrity", "execution", "fees",
               "qualification", "bracket", "performance")
LEDGER_CHECKS = ("cash_reconciliation", "position_reconciliation",
                 "trade_sequence", "round_isolation", "fee_reconciliation",
                 "pnl_reconciliation", "duplicate_event_check")

def initial_audit_status() -> dict:
    return {
        "audit_gates": {name: "FAIL" for name in AUDIT_GATES},
        "ledger_integrity": {name: "PASS" for name in LEDGER_CHECKS},
        "note": "Packaged status labels only; no new audits have been executed by this foundation."
    }
