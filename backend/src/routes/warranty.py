from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.cache import write_allowed
from src.enums import Role, SettlementState
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.warranty import (
    DispatchInput, DispatchOut, ObservationBatchInput, ObservationOut, ReceiptInput,
    ReceiptOut, RepairDispatchOut, RepairInput, SettlementDetail, SettlementOut,
)
from src.services import warranty


router = APIRouter(prefix="/warranty", tags=["Warranty settlement"])


def _throttle(user, scope, limit=30):
    if not write_allowed(f"{scope}:{user['id']}", limit):
        raise Problem(429, "warranty_limited", "Too many warranty operations; retry shortly.")


@router.post("/observations", response_model=list[ObservationOut], status_code=201)
def add_observations(data: ObservationBatchInput, user=Depends(require(Role.ANALYST))):
    _throttle(user, "w-obs", 30)
    return warranty.ingest_observations(data, user["id"])


@router.post("/repairs", response_model=RepairDispatchOut, status_code=201)
def add_repair(data: RepairInput, user=Depends(require(Role.ANALYST))):
    _throttle(user, "w-repair")
    return warranty.record_repair(data.machine_id, data.repaired_at, data.note, user["id"])


@router.post("/settlements", response_model=DispatchOut, status_code=201)
def dispatch(data: DispatchInput, user=Depends(require(Role.ANALYST))):
    _throttle(user, "w-dispatch")
    return warranty.dispatch(
        data.machine_id, data.repaired_at, data.amount_cents, data.parameters, data.note, user["id"],
    )


@router.get("/settlements", response_model=list[SettlementOut])
def list_settlements(
    state: SettlementState | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return warranty.list_settlements(state, limit, offset)


@router.get("/settlements/{settlement_id}", response_model=SettlementDetail)
def settlement(settlement_id: UUID, _user=Depends(current_user)):
    return warranty.detail(settlement_id)


@router.post("/settlements/{settlement_id}/recalculate", response_model=DispatchOut)
def recalculate(settlement_id: UUID, user=Depends(require(Role.REVIEWER))):
    _throttle(user, "w-recalc")
    return warranty.recalculate(settlement_id, user["id"])


@router.post("/settlements/{settlement_id}/receipts", response_model=ReceiptOut, status_code=201)
def receipt(settlement_id: UUID, data: ReceiptInput, user=Depends(require(Role.REVIEWER))):
    _throttle(user, "w-receipt")
    return warranty.post_receipt(
        settlement_id, data.kind, data.amount_cents, data.receipt_key, data.note, user["id"],
    )
