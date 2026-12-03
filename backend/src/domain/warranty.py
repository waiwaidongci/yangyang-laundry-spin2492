"""Warranty settlement from spin-dry repair effectiveness.

Pre- and post-repair cycles are scored by one isolation forest fitted on the
untreated control machines observed before the repair. The subject's score
change is compared with the load-matched score change of the controls over the
same period (difference in differences). A settlement is payable only when the
adjusted improvement reaches the configured threshold.
"""
from statistics import median

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

from src.domain.numeric import matrix, number


FIELDS = ["rms_mm_s", "amps", "spin_up_s", "load_kg"]


def _score(reference, rows, contamination):
    """Fit one model on the untreated reference and score every supplied cycle.

    Scores are returned positionally, aligned with ``rows``.
    """
    reference_data = matrix(reference, FIELDS)
    if len(reference) < 5 or len(np.unique(reference_data, axis=0)) < 5:
        raise ValueError("insufficient_reference")
    scaler = RobustScaler().fit(reference_data)
    model = IsolationForest(
        n_estimators=96, contamination=contamination, random_state=12, n_jobs=1,
    ).fit(scaler.transform(reference_data))
    data = matrix(rows, FIELDS)
    scores = -model.score_samples(scaler.transform(data))
    return dict(zip((row["id"] for row in rows), scores.tolist()))


def _range(rows):
    loads = [float(row["load_kg"]) for row in rows]
    return (min(loads), max(loads)) if loads else None


def _pairs(pre, post, scores, max_gap):
    """Pair each post cycle with the nearest-load pre cycle of the same machine."""
    pairs = []
    for after in post:
        if not pre:
            return None, []
        before = min(pre, key=lambda row: abs(float(row["load_kg"]) - float(after["load_kg"])))
        gap = abs(float(before["load_kg"]) - float(after["load_kg"]))
        if gap > max_gap:
            continue
        pairs.append({
            "post_id": after["id"], "pre_id": before["id"],
            "load_gap_kg": number(gap),
            "score_delta": number(scores[after["id"]] - scores[before["id"]]),
        })
    if not pairs:
        return None, []
    return float(median(pair["score_delta"] for pair in pairs)), pairs


def _phase(rows, scores):
    return [
        {"id": row["id"], "observed_at": row["observed_at"].isoformat(),
         "load_kg": number(row["load_kg"]), "score": number(scores[row["id"]])}
        for row in rows
    ]


def _indeterminate(reason, params, windows, basis):
    return {
        "verdict": "indeterminate", "reason": reason,
        "adjusted_improvement": None, "subject_change": None, "control_change": None,
        "threshold": params.min_improvement, "payable_cents": 0,
        "basis": {**basis, "windows": windows, "parameters": params.model_dump(),
                  "threshold": params.min_improvement, "reason": reason},
    }


def evaluate(subject_pre, subject_post, controls, params, windows):
    """Return verdict, difference-in-differences improvement and an audit basis.

    ``controls`` is a list of dicts with ``machine_id``, ``pre``, ``post`` and
    ``excluded_ids`` for retest cycles removed after a late repair record.
    """
    basis = {
        "subject": {
            "machine_id": None,
            "pre": [], "post": [], "pairs": [], "change": None, "load_range": None,
        },
        "controls": [],
        "reference": None,
    }
    base = {"windows": windows, "parameters": params.model_dump(),
            "threshold": params.min_improvement, "subject": basis["subject"],
            "controls": basis["controls"]}
    if len(subject_pre) < params.min_observations:
        return _indeterminate("insufficient_subject_pre", params, windows, base)
    if len(subject_post) < params.min_observations:
        return _indeterminate("insufficient_subject_post", params, windows, base)

    usable = []
    for control in controls:
        if len(control["pre"]) < params.min_observations or len(control["post"]) < params.min_observations:
            continue
        usable.append(control)
    if not usable:
        return _indeterminate("no_untreated_control", params, windows, base)

    reference = [row for control in usable for row in control["pre"]]
    scored_rows = subject_pre + subject_post + [
        row for control in usable for row in control["pre"] + control["post"]
    ]
    try:
        scores = _score(reference, scored_rows, params.contamination)
    except ValueError:
        return _indeterminate("insufficient_reference", params, windows, base)

    basis["reference"] = {
        "machine_count": len(usable), "rows": len(reference),
        "observation_ids": [row["id"] for row in reference],
    }
    subject_change, subject_pairs = _pairs(subject_pre, subject_post, scores, params.max_load_gap)
    basis["subject"].update({
        "pre": _phase(subject_pre, scores), "post": _phase(subject_post, scores),
        "pairs": subject_pairs or [], "change": number(subject_change) if subject_change is not None else None,
        "load_range": _range(subject_pre + subject_post),
    })

    control_changes = []
    for control in usable:
        change, pairs = _pairs(control["pre"], control["post"], scores, params.max_load_gap)
        entry = {
            "machine_id": control["machine_id"],
            "pre": _phase(control["pre"], scores), "post": _phase(control["post"], scores),
            "pairs": pairs or [],
            "change": number(change) if change is not None else None,
            "excluded_after_repair": control.get("excluded", []),
            "first_repair_at": control.get("first_repair_at"),
        }
        basis["controls"].append(entry)
        if change is not None:
            control_changes.append(change)

    if subject_change is None:
        return _indeterminate("insufficient_subject_load_match", params, windows, base)
    if not control_changes:
        return _indeterminate("no_load_matched_control", params, windows, base)

    control_change = float(median(control_changes))
    adjusted = control_change - subject_change
    verdict = "pass" if adjusted >= params.min_improvement else "fail"
    basis.update({
        "subject_change": number(subject_change),
        "control_change": number(control_change),
        "adjusted_improvement": number(adjusted),
        "verdict": verdict,
        "control_machines": [control["machine_id"] for control in usable],
    })
    return {
        "verdict": verdict, "reason": None,
        "adjusted_improvement": number(adjusted), "subject_change": number(subject_change),
        "control_change": number(control_change), "threshold": params.min_improvement,
        "payable_cents": None,
        "basis": {**basis, "windows": windows, "parameters": params.model_dump()},
    }
