from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.cache import client
from src.database import pool
from src.domain import contract, decision, settlement_rule
from src.schemas.warranty import DispatchInput, ObservationInput, ReceiptInput
from src.enums import Role
from src.models import audit
from src.principal import require


router = APIRouter(tags=["Operations"])


@router.get("/healthz")
def health():
    with pool.connection() as conn:
        conn.execute("SELECT 1").fetchone()
    client.ping()
    return {"status": "healthy", "project": contract.SLUG, "postgres": "ready", "redis": "ready"}


@router.get("/api/workflow")
def workflow():
    return {
        "project": contract.SLUG, "title": contract.TITLE, "method": contract.METHOD,
        "team": contract.TEAM, "workflow": contract.WORKFLOW, "downstream": contract.DOWNSTREAM,
        "resource": f"/api/{contract.RESOURCE}", "sample_file": contract.SAMPLE_FILE,
        "observation": contract.Observation.model_json_schema(),
        "parameters": contract.Parameters.model_json_schema(),
        "handoff_rule": decision.RULE,
        "warranty_settlement": {
            "rule": settlement_rule.SETTLEMENT_RULE,
            "defaults": settlement_rule.DEFAULTS,
            "observation": ObservationInput.model_json_schema(),
            "dispatch": DispatchInput.model_json_schema(),
            "receipt": ReceiptInput.model_json_schema(),
            "resource": "/api/warranty",
        },
    }


@router.get("/api/audit")
def recent_audit(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    _user=Depends(require(Role.REVIEWER)),
):
    with pool.connection() as conn:
        return audit.recent(conn, limit)
