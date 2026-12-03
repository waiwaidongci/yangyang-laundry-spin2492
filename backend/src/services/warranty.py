"""Warranty settlement workflow: ingest, dispatch, recalculation and receipts.

Every mutation that can move money runs inside one transaction that locks the
settlement rows it touches. Net paid is always derived from stored receipts
(``payment`` positive, ``clawback`` negative), so a replayed receipt never
counts twice and a receipt racing a recalculation still lands in the same
outstanding figure.
"""
import hashlib
import json
from datetime import timedelta, timezone

from src.database import pool
from src.domain import warranty
from src.domain.contract import WarrantyParameters
from src.enums import ReceiptKind, SettlementState, WarrantyVerdict
from src.errors import Problem
from src.models import audit, warranty as model


_OBSERVATION_KEYS = ("id", "machine_id", "observed_at", "rms_mm_s", "amps", "spin_up_s", "load_kg")


def _utc(moment):
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _iso(moment):
    return _utc(moment).isoformat() if moment is not None else None


def _exclusive(end):
    """Turn the inclusive window end into a half-open interval boundary."""
    return end + timedelta(microseconds=1)


def _checksum(row):
    canonical = {key: row[key] for key in _OBSERVATION_KEYS}
    canonical["observed_at"] = _iso(canonical["observed_at"])
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()


def _public_observation(stored, accepted):
    return {
        "id": stored["id"], "machine_id": stored["machine_id"], "observed_at": _utc(stored["observed_at"]),
        "rms_mm_s": stored["rms_mm_s"], "amps": stored["amps"],
        "spin_up_s": stored["spin_up_s"], "load_kg": stored["load_kg"],
        "checksum": stored["checksum"], "accepted": accepted,
    }


def ingest_observations(data, actor_id):
    accepted = []
    with pool.connection() as conn:
        for row in data.observations:
            values = {
                "id": row.id, "machine_id": row.machine_id, "observed_at": _utc(row.observed_at),
                "rms_mm_s": row.rms_mm_s, "amps": row.amps,
                "spin_up_s": row.spin_up_s, "load_kg": row.load_kg,
            }
            values["checksum"] = _checksum(values)
            stored, created = model.insert_observation(conn, values, actor_id)
            if stored["checksum"] != values["checksum"] or stored["machine_id"] != values["machine_id"]:
                raise Problem(409, "observation_id_conflict",
                              f"Observation {values['id']} already exists with different measurements.")
            accepted.append(_public_observation(stored, created))
        audit.record(conn, actor_id, "warranty.observations_ingested", "warranty",
                     {"count": len(accepted), "created": sum(1 for row in accepted if row["accepted"])})
    return accepted


def _windows(moment, params):
    return (moment - timedelta(hours=params.window_before_hours),
            moment + timedelta(hours=params.window_after_hours))


def _gather(conn, machine_id, repaired_at, start, end):
    """Read the subject and untreated-control cycles that describe one repair.

    A control that was itself repaired at or after ``repaired_at`` contributes
    only cycles collected before its actual repair; later cycles are retained in
    the basis as excluded retests and never scored.
    """
    subject_pre = [_observed(row) for row in
                   model.observation_window(conn, machine_id, start, repaired_at)]
    subject_post = [_observed(row) for row in
                    model.observation_window(conn, machine_id, repaired_at, _exclusive(end))]

    controls = []
    for row in model.machines_with_window(conn, start, _exclusive(end), machine_id):
        control_id = row["machine_id"]
        first_repair = model.earliest_repair(conn, control_id)
        first_repair_at = _utc(first_repair["repaired_at"]) if first_repair else None
        if first_repair_at is not None and first_repair_at < repaired_at:
            continue  # treated at or before the subject's repair: not an untreated control
        pre = [_observed(obs) for obs in
               model.observation_window(conn, control_id, start, repaired_at)]
        available_post = [_observed(obs) for obs in
                          model.observation_window(conn, control_id, repaired_at, _exclusive(end))]
        post, excluded = [], []
        for obs in available_post:
            if first_repair_at is not None and obs["observed_at"] >= first_repair_at:
                excluded.append({"id": obs["id"], "observed_at": _iso(obs["observed_at"]),
                                 "repaired_at": _iso(first_repair_at)})
            else:
                post.append(obs)
        controls.append({
            "machine_id": control_id, "pre": pre, "post": post, "excluded": excluded,
            "first_repair_at": _iso(first_repair_at),
        })
    return subject_pre, subject_post, controls


def _observed(row):
    return {**row, "observed_at": _utc(row["observed_at"])}


def _evaluate_gathered(machine_id, repaired_at, start, end, params, gathered):
    subject_pre, subject_post, controls = gathered
    evaluation = warranty.evaluate(subject_pre, subject_post, controls, params, {
        "start": _iso(start), "end": _iso(end), "repaired_at": _iso(repaired_at)})
    evaluation["basis"]["subject"]["machine_id"] = machine_id
    used_times = [row["observed_at"] for row in subject_pre + subject_post]
    for control in controls:
        used_times.extend(row["observed_at"] for row in control["pre"] + control["post"])
    through = max(used_times) if used_times else start
    machines = sorted({control["machine_id"] for control in controls if control["pre"] and control["post"]})
    return evaluation, through, machines


def _evaluate(conn, settlement):
    params = WarrantyParameters.model_validate(settlement["parameters"])
    start, end = settlement["window_start"], settlement["window_end"]
    gathered = _gather(conn, settlement["machine_id"], _utc(settlement["repaired_at"]), start, end)
    return _evaluate_gathered(settlement["machine_id"], _utc(settlement["repaired_at"]),
                              start, end, params, gathered)


def _state_for(verdict, payable, net):
    outstanding = payable - net
    if verdict == WarrantyVerdict.INDETERMINATE:
        # Payment is suspended while evidence is inconclusive; money already
        # received stays recognised and no clawback is demanded yet.
        return SettlementState.HELD, outstanding
    if outstanding > 0:
        return SettlementState.PAYABLE, outstanding
    if outstanding == 0:
        return (SettlementState.PAID if payable > 0 else SettlementState.NOT_DUE), 0
    return SettlementState.CLAWBACK_DUE, outstanding


def _payable(settlement, evaluation):
    return settlement["amount_cents"] if evaluation["verdict"] == WarrantyVerdict.PASS else 0


def _apply(conn, settlement, trigger):
    evaluation, through, machines = _evaluate(conn, settlement)
    payable = _payable(settlement, evaluation)
    net = model.net_paid(conn, settlement["id"])
    state, outstanding = _state_for(evaluation["verdict"], payable, net)

    unchanged = (
        settlement["revision"] > 0
        and settlement["verdict"] == evaluation["verdict"]
        and settlement["adjusted_improvement"] == evaluation["adjusted_improvement"]
        and settlement["control_through"] == through
    )
    if unchanged:
        if (state, payable, net, outstanding) != (
            settlement["state"], settlement["payable_cents"], settlement["net_paid_cents"],
            settlement["outstanding_cents"],
        ):
            conn.execute(
                """UPDATE warranty_settlements SET state=%s, payable_cents=%s, net_paid_cents=%s,
                outstanding_cents=%s, updated_at=now() WHERE id=%s""",
                (state, payable, net, outstanding, settlement["id"]),
            )
        return {**settlement, "state": state, "payable_cents": payable,
                "net_paid_cents": net, "outstanding_cents": outstanding}

    revision = settlement["revision"] + 1
    return model.save_revision(
        conn, settlement["id"], revision, trigger, evaluation, payable, net, outstanding,
        state.value, machines, through,
    )


def _hold_affected(conn, machine_id, repaired_at):
    """Hold settlements that used this machine as a control across the repair.

    Every settlement whose observation window covers the repair instant is
    recomputed; the recomputation itself re-excludes the control's post-repair
    retests and decides whether it stays payable, fails, or needs clawback.
    """
    affected = conn.execute(
        """SELECT id FROM warranty_settlements
        WHERE machine_id <> %s AND %s = ANY(control_machines)
          AND window_start <= %s AND window_end >= %s
        ORDER BY id FOR UPDATE""",
        (machine_id, machine_id, repaired_at, repaired_at),
    ).fetchall()
    held = []
    for row in affected:
        settlement = model.retrieve(conn, row["id"], lock=True)
        model.hold(conn, settlement["id"], "control_machine_repaired_recalculation")
        settled = _apply(conn, {**settlement, "state": SettlementState.HELD.value}, "control_repair")
        held.append(settled["id"])
    return held


def _insert_repair(conn, machine_id, repaired_at, note, actor_id):
    repair, created = model.insert_repair(conn, machine_id, repaired_at, note, actor_id)
    if created:
        audit.record(conn, actor_id, "warranty.repair_recorded", repair["id"],
                     {"machine_id": machine_id, "repaired_at": _iso(repaired_at)})
    return repair, created


def dispatch(machine_id, repaired_at, amount_cents, params, note, actor_id):
    repaired_at = _utc(repaired_at)
    with pool.connection() as conn:
        existing = model.by_natural_key(conn, machine_id, repaired_at)
        if existing is not None:
            return {**_settlement_view(conn, existing), "affected_settlements_held": []}
        repair, _ = _insert_repair(conn, machine_id, repaired_at, note, actor_id)
        # A late repair record may invalidate settlements that treated this
        # machine as an untreated control; hold them before scoring the new one.
        affected = _hold_affected(conn, machine_id, repaired_at)
        start, end = _windows(repaired_at, params)
        basis_params = params.model_dump()
        gathered = _gather(conn, machine_id, repaired_at, start, end)
        evaluation, through, machines = _evaluate_gathered(
            machine_id, repaired_at, start, end, params, gathered,
        )
        payable = amount_cents if evaluation["verdict"] == WarrantyVerdict.PASS else 0
        state, outstanding = _state_for(evaluation["verdict"], payable, 0)
        settlement = model.insert_settlement(conn, {
            "machine_id": machine_id, "repaired_at": repaired_at, "repair_id": repair["id"],
            "amount_cents": amount_cents, "parameters": basis_params,
            "verdict": evaluation["verdict"], "state": state.value, "payable_cents": payable,
            "adjusted_improvement": evaluation["adjusted_improvement"], "threshold": evaluation["threshold"],
            "window_start": start, "window_end": end, "control_machines": machines,
            "control_through": through, "basis": evaluation["basis"],
        })
        model.save_revision(conn, settlement["id"], 1, "initial", evaluation, payable, 0, outstanding,
                            state.value, machines, through)
        audit.record(conn, actor_id, "warranty.dispatched", settlement["id"],
                     {"machine_id": machine_id, "amount_cents": amount_cents,
                      "verdict": evaluation["verdict"], "payable_cents": payable})
        settlement = model.retrieve(conn, settlement["id"])
        return {**_settlement_view(conn, settlement), "affected_settlements_held": affected}


def record_repair(machine_id, repaired_at, note, actor_id):
    repaired_at = _utc(repaired_at)
    with pool.connection() as conn:
        repair, created = _insert_repair(conn, machine_id, repaired_at, note, actor_id)
        held = _hold_affected(conn, machine_id, repaired_at)
        return {
            "id": repair["id"], "machine_id": repair["machine_id"],
            "repaired_at": _utc(repair["repaired_at"]), "note": repair["note"],
            "recorded_at": _utc(repair["recorded_at"]), "affected_settlements_held": held,
            "created": created,
        }


def recalculate(settlement_id, actor_id):
    with pool.connection() as conn:
        settlement = model.retrieve(conn, settlement_id, lock=True)
        if settlement is None:
            raise Problem(404, "settlement_missing", "Settlement was not found.")
        settled = _apply(conn, settlement, "recalculate")
        audit.record(conn, actor_id, "warranty.recalculated", settlement_id,
                     {"revision": settled["revision"], "verdict": settled["verdict"]})
        return _settlement_view(conn, model.retrieve(conn, settlement_id))


def _settlement_view(conn, settlement):
    return {
        "settlement_id": settlement["id"], "machine_id": settlement["machine_id"],
        "repaired_at": settlement["repaired_at"], "verdict": settlement["verdict"],
        "state": settlement["state"], "revision": settlement["revision"],
        "payable_cents": settlement["payable_cents"], "net_paid_cents": settlement["net_paid_cents"],
        "outstanding_cents": settlement["outstanding_cents"],
    }


def post_receipt(settlement_id, kind, amount_cents, receipt_key, note, actor_id):
    with pool.connection() as conn:
        settlement = model.retrieve(conn, settlement_id, lock=True)
        if settlement is None:
            raise Problem(404, "settlement_missing", "Settlement was not found.")
        existing = model.receipt_by_key(conn, receipt_key)
        if existing is not None:
            if (existing["settlement_id"] != settlement_id or existing["kind"] != kind.value
                    or existing["amount_cents"] != amount_cents):
                raise Problem(409, "receipt_key_conflict",
                              "That receipt key is already used for a different receipt.")
            return _receipt_view(existing)
        payable = settlement["payable_cents"]
        net = model.net_paid(conn, settlement_id)
        if kind == ReceiptKind.PAYMENT:
            if settlement["state"] != SettlementState.PAYABLE:
                raise Problem(409, "payment_not_payable",
                              "Only an approved settlement with an outstanding balance can be paid.")
            limit = payable - net
        else:
            if settlement["state"] != SettlementState.CLAWBACK_DUE:
                raise Problem(409, "clawback_not_due",
                              "No amount is currently subject to clawback.")
            limit = net - payable
        if amount_cents > limit:
            raise Problem(409, "amount_exceeds_outstanding",
                          f"At most {limit} cents is outstanding.")
        receipt = model.insert_receipt(
            conn, settlement_id, kind.value, amount_cents, receipt_key, settlement["revision"],
            note, actor_id,
        )
        net = model.net_paid(conn, settlement_id)
        state, outstanding = _state_for(settlement["verdict"], payable, net)
        conn.execute(
            """UPDATE warranty_settlements SET state=%s, net_paid_cents=%s,
            outstanding_cents=%s, updated_at=now() WHERE id=%s""",
            (state.value, net, outstanding, settlement_id),
        )
        audit.record(conn, actor_id, f"warranty.{kind.value}_receipt", settlement_id,
                     {"amount_cents": amount_cents, "receipt_key": receipt_key,
                      "net_paid_cents": net, "outstanding_cents": outstanding})
        return _receipt_view(receipt)


def _receipt_view(receipt):
    return {
        "id": receipt["id"], "kind": receipt["kind"], "amount_cents": receipt["amount_cents"],
        "receipt_key": receipt["receipt_key"], "revision": receipt["revision"],
        "note": receipt["note"], "created_at": receipt["created_at"],
    }


def detail(settlement_id):
    with pool.connection() as conn:
        settlement = model.retrieve(conn, settlement_id)
        if settlement is None:
            raise Problem(404, "settlement_missing", "Settlement was not found.")
        revisions = model.revisions(conn, settlement_id)
        receipts = model.receipts(conn, settlement_id)
    outcome = {
        "obligation_cents": settlement["payable_cents"],
        "net_paid_cents": settlement["net_paid_cents"],
        "outstanding_cents": settlement["outstanding_cents"],
        "status": settlement["state"],
        "verdict": settlement["verdict"],
        "revision": settlement["revision"],
        "last_hold_reason": settlement["last_hold_reason"],
    }
    return {
        **{key: settlement[key] for key in (
            "id", "machine_id", "repaired_at", "repair_id", "amount_cents", "parameters",
            "verdict", "state", "revision", "payable_cents", "net_paid_cents", "outstanding_cents",
            "adjusted_improvement", "threshold", "window_start", "window_end", "control_machines",
            "control_through", "last_hold_reason", "last_hold_at", "basis", "created_at", "updated_at",
        )},
        "revisions": revisions, "receipts": receipts, "outcome": outcome,
    }


def list_settlements(state, limit, offset):
    with pool.connection() as conn:
        return model.latest(conn, state.value if state else None, limit, offset)
