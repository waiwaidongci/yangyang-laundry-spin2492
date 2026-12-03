"""Deterministic warranty observations for local verification and the demo.

Each machine produces cycles across a load grid. A machine with ``slip>0``
before a repair shows elevated vibration, low current and a longer spin-up;
after a successful repair the anomaly is gone, while a failed repair leaves it.
"""
from datetime import datetime, timedelta, timezone

import numpy as np


LOADS = [2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
REPAIRED = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)


def cycle(rng, load, slip=0.0, drift=0.0, jitter=1.0):
    return {
        "rms_mm_s": round(3.8 + slip * 11 + drift * 11 + load * 0.18 + rng.normal(0, 0.33 * jitter), 6),
        "amps": round(12 - slip * 4 - drift * 4 + load * 0.6 + rng.normal(0, 0.9 * jitter), 6),
        "spin_up_s": round(42 + slip * 55 + drift * 55 + load * 3.7 + rng.normal(0, 2.3 * jitter), 6),
        "load_kg": load,
    }


def machine_cycles(rng, prefix, moment, slip, drift=0.0, rounds=2):
    rows = []
    for cycle_index in range(rounds):
        for load in LOADS:
            when = moment + timedelta(hours=cycle_index * 0.5)
            rows.append({"machine_id": prefix, "observed_at": when, **cycle(rng, load, slip, drift)})
    return rows


def scenario():
    """Subject fixed at the repair; one control stable; one control drifts later."""
    rng = np.random.default_rng(90210)
    before = REPAIRED - timedelta(hours=24)
    after = REPAIRED + timedelta(hours=24)
    rows = []
    rows += machine_cycles(rng, "washer-a", before, slip=1.0)   # faulty pre-repair
    rows += machine_cycles(rng, "washer-a", after, slip=0.0)    # repaired: anomaly gone
    rows += machine_cycles(rng, "washer-b", before, slip=0.0)   # healthy control
    rows += machine_cycles(rng, "washer-b", after, slip=0.0)
    rows += machine_cycles(rng, "washer-c", before, slip=0.0)   # healthy control, drifts later
    rows += machine_cycles(rng, "washer-c", after, slip=0.0, drift=0.25)
    return rows


def failed_scenario():
    """Subject is not actually fixed; controls stay stable."""
    rng = np.random.default_rng(4242)
    before = REPAIRED - timedelta(hours=24)
    after = REPAIRED + timedelta(hours=24)
    rows = []
    rows += machine_cycles(rng, "washer-d", before, slip=1.0)
    rows += machine_cycles(rng, "washer-d", after, slip=1.0)   # still slipping
    rows += machine_cycles(rng, "washer-e", before, slip=0.0)
    rows += machine_cycles(rng, "washer-e", after, slip=0.0)
    rows += machine_cycles(rng, "washer-f", before, slip=0.0)
    rows += machine_cycles(rng, "washer-f", after, slip=0.0)
    return rows


def clawback_scenario():
    """A partial fix looks payable only because a control drifts after the repair.

    The subject improves a little; one control develops an anomaly in its
    post-repair cycles, inflating the adjusted improvement at dispatch. A late
    repair record for that control excludes its drifted retests, which drops
    the adjusted improvement below the threshold and forces clawback.
    """
    rng = np.random.default_rng(100)
    before = REPAIRED - timedelta(hours=24)
    after = REPAIRED + timedelta(hours=24)
    rows = []
    rows += machine_cycles(rng, "washer-g", before, slip=1.0)
    rows += machine_cycles(rng, "washer-g", after, slip=0.4)   # partly fixed
    rows += machine_cycles(rng, "washer-h", before, slip=0.0)
    rows += machine_cycles(rng, "washer-h", after, slip=0.0)
    rows += machine_cycles(rng, "washer-i", before, slip=0.0)
    rows += machine_cycles(rng, "washer-i", after, slip=0.0, drift=0.8)  # develops a fault
    return rows


CLAWBACK_CONTROL_REPAIR = REPAIRED + timedelta(hours=13)
