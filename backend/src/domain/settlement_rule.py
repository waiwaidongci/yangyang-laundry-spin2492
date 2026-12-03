"""Handoff rules for the warranty settlement workflow."""

SETTLEMENT_RULE = {
    "metric": "adjusted_improvement",
    "operator": ">=",
    "threshold": 0.10,
    "unit": "isolation-score change",
    "definition": (
        "Median pre/post isolation-score fall on the repaired machine minus the "
        "load-matched median fall of untreated control machines over the same window."
    ),
    "success_action": "pay_warranty",
    "fallback_action": "withhold_or_claw_back",
}

DEFAULTS = {
    "contamination": 0.08,
    "min_improvement": 0.10,
    "min_observations": 5,
    "window_before_hours": 72,
    "window_after_hours": 72,
    "max_load_gap": 1.5,
}
