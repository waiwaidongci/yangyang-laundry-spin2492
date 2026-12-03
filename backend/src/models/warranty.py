from uuid import uuid4

from psycopg.types.json import Jsonb


OBSERVATION_FIELDS = "id, machine_id, observed_at, rms_mm_s, amps, spin_up_s, load_kg, checksum, created_at"


def insert_observation(conn, row, actor_id):
    created = conn.execute(
        f"""INSERT INTO warranty_observations
        (id,machine_id,observed_at,rms_mm_s,amps,spin_up_s,load_kg,checksum,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING
        RETURNING {OBSERVATION_FIELDS}""",
        (row["id"], row["machine_id"], row["observed_at"], row["rms_mm_s"], row["amps"],
         row["spin_up_s"], row["load_kg"], row["checksum"], actor_id),
    ).fetchone()
    if created:
        return created, True
    return observations_by_ids(conn, [row["id"]])[0], False


def observations_by_ids(conn, identifiers):
    return conn.execute(
        f"SELECT {OBSERVATION_FIELDS} FROM warranty_observations WHERE id = ANY(%s)", (identifiers,),
    ).fetchall()


def observation_window(conn, machine_id, start, end):
    return conn.execute(
        f"SELECT {OBSERVATION_FIELDS} FROM warranty_observations "
        "WHERE machine_id=%s AND observed_at >= %s AND observed_at < %s "
        "ORDER BY observed_at, id",
        (machine_id, start, end),
    ).fetchall()


def machines_with_window(conn, start, end, exclude_machine):
    return conn.execute(
        "SELECT DISTINCT machine_id FROM warranty_observations "
        "WHERE observed_at >= %s AND observed_at < %s AND machine_id <> %s "
        "ORDER BY machine_id",
        (start, end, exclude_machine),
    ).fetchall()


def earliest_repair(conn, machine_id):
    return conn.execute(
        "SELECT repaired_at FROM warranty_repairs WHERE machine_id=%s "
        "ORDER BY repaired_at LIMIT 1", (machine_id,),
    ).fetchone()


def first_repair_after(conn, machine_id, moment):
    return conn.execute(
        "SELECT repaired_at FROM warranty_repairs WHERE machine_id=%s AND repaired_at > %s "
        "ORDER BY repaired_at LIMIT 1", (machine_id, moment),
    ).fetchone()


def repair_at(conn, machine_id, repaired_at):
    return conn.execute(
        "SELECT * FROM warranty_repairs WHERE machine_id=%s AND repaired_at=%s",
        (machine_id, repaired_at),
    ).fetchone()


def insert_repair(conn, machine_id, repaired_at, note, actor_id):
    created = conn.execute(
        """INSERT INTO warranty_repairs(id,machine_id,repaired_at,note,created_by)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(machine_id,repaired_at) DO NOTHING RETURNING *""",
        (uuid4(), machine_id, repaired_at, note, actor_id),
    ).fetchone()
    if created:
        return created, True
    return repair_at(conn, machine_id, repaired_at), False


def insert_settlement(conn, settlement):
    return conn.execute(
        """INSERT INTO warranty_settlements
        (id,machine_id,repaired_at,repair_id,amount_cents,parameters,verdict,state,
         payable_cents,net_paid_cents,outstanding_cents,adjusted_improvement,threshold,
         window_start,window_end,control_machines,control_through,basis)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,%s,%s,%s,%s,%s,%s,%s)
        RETURNING *""",
        (uuid4(), settlement["machine_id"], settlement["repaired_at"], settlement["repair_id"],
         settlement["amount_cents"], Jsonb(settlement["parameters"]), settlement["verdict"],
         settlement["state"], settlement["payable_cents"], settlement["adjusted_improvement"],
         settlement["threshold"], settlement["window_start"], settlement["window_end"],
         settlement["control_machines"], settlement["control_through"], Jsonb(settlement["basis"])),
    ).fetchone()


def retrieve(conn, settlement_id, lock=False):
    statement = "SELECT * FROM warranty_settlements WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (settlement_id,)).fetchone()


def by_natural_key(conn, machine_id, repaired_at):
    return conn.execute(
        "SELECT * FROM warranty_settlements WHERE machine_id=%s AND repaired_at=%s",
        (machine_id, repaired_at),
    ).fetchone()


def latest(conn, state, limit, offset):
    if state is None:
        query, args = "SELECT * FROM warranty_settlements", ()
    else:
        query, args = "SELECT * FROM warranty_settlements WHERE state=%s", (state,)
    return conn.execute(
        query + " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s", (*args, limit, offset),
    ).fetchall()


def affected_by_control_repair(conn, machine_id, repaired_at):
    """Settlements that used this machine as a control and whose window reaches the repair."""
    return conn.execute(
        """SELECT id FROM warranty_settlements
        WHERE machine_id <> %s AND %s = ANY(control_machines) AND window_end >= %s
        ORDER BY created_at, id""",
        (machine_id, machine_id, repaired_at),
    ).fetchall()


def hold(conn, settlement_id, reason):
    conn.execute(
        """UPDATE warranty_settlements SET state='held', last_hold_reason=%s,
        last_hold_at=now(), updated_at=now() WHERE id=%s""",
        (reason, settlement_id),
    )


def save_revision(conn, settlement_id, revision, trigger, evaluation, payable, net_paid,
                  outstanding, state, control_machines, control_through):
    conn.execute(
        """INSERT INTO warranty_revisions
        (settlement_id,revision,trigger,verdict,adjusted_improvement,threshold,payable_cents,
         net_paid_cents,outstanding_cents,basis)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (settlement_id, revision, trigger, evaluation["verdict"], evaluation["adjusted_improvement"],
         evaluation["threshold"], payable, net_paid, outstanding, Jsonb(evaluation["basis"])),
    )
    return conn.execute(
        """UPDATE warranty_settlements SET revision=%s, verdict=%s, state=%s, payable_cents=%s,
        net_paid_cents=%s, outstanding_cents=%s, adjusted_improvement=%s, threshold=%s,
        control_machines=%s, control_through=%s, basis=%s, updated_at=now()
        WHERE id=%s RETURNING *""",
        (revision, evaluation["verdict"], state, payable, net_paid, outstanding,
         evaluation["adjusted_improvement"], evaluation["threshold"], control_machines,
         control_through, Jsonb(evaluation["basis"]), settlement_id),
    ).fetchone()


def revisions(conn, settlement_id):
    return conn.execute(
        """SELECT revision, trigger, verdict, adjusted_improvement, threshold, payable_cents,
        net_paid_cents, outstanding_cents, basis, created_at
        FROM warranty_revisions WHERE settlement_id=%s ORDER BY revision""",
        (settlement_id,),
    ).fetchall()


def receipt_by_key(conn, receipt_key):
    return conn.execute(
        "SELECT * FROM warranty_receipts WHERE receipt_key=%s", (receipt_key,),
    ).fetchone()


def insert_receipt(conn, settlement_id, kind, amount_cents, receipt_key, revision, note, actor_id):
    return conn.execute(
        """INSERT INTO warranty_receipts
        (id,settlement_id,kind,amount_cents,receipt_key,revision,note,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4(), settlement_id, kind, amount_cents, receipt_key, revision, note, actor_id),
    ).fetchone()


def receipts(conn, settlement_id):
    return conn.execute(
        """SELECT id, kind, amount_cents, receipt_key, revision, note, created_at
        FROM warranty_receipts WHERE settlement_id=%s ORDER BY created_at, id""",
        (settlement_id,),
    ).fetchall()


def net_paid(conn, settlement_id):
    return conn.execute(
        """SELECT coalesce(sum(CASE kind WHEN 'payment' THEN amount_cents ELSE -amount_cents END), 0)::bigint AS net
        FROM warranty_receipts WHERE settlement_id=%s""",
        (settlement_id,),
    ).fetchone()["net"]
