from decimal import Decimal

from psycopg.types.json import Jsonb


def _json_safe(value):
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def record(conn, actor_id, action, resource, details):
    conn.execute(
        "INSERT INTO audit_events(actor_id, action, resource, details) VALUES (%s,%s,%s,%s)",
        (actor_id, action, str(resource), Jsonb(_json_safe(details))),
    )


def recent(conn, size):
    return conn.execute(
        """SELECT a.id, a.action, a.resource, a.details, a.created_at, u.username AS actor
        FROM audit_events a LEFT JOIN users u ON u.id=a.actor_id
        ORDER BY a.id DESC LIMIT %s""", (size,),
    ).fetchall()
