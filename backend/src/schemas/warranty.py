from datetime import datetime, timedelta, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import Observation, WarrantyParameters
from src.enums import ReceiptKind, SettlementState, WarrantyVerdict


def _utc_now():
    return datetime.now(timezone.utc)


class DispatchInput(BaseModel):
    """Submit a repair for warranty settlement at the time maintenance actually arrived."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    machine_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    repaired_at: datetime = Field(default_factory=_utc_now)
    amount_cents: int = Field(ge=0, le=100_000_000_000)
    parameters: WarrantyParameters = WarrantyParameters()
    note: str = Field("", max_length=600)


class RepairInput(BaseModel):
    """A repair record. ``recorded_at`` may lag ``repaired_at`` for late paperwork."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    machine_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    repaired_at: datetime = Field(default_factory=_utc_now)
    note: str = Field("", max_length=600)


class SettlementTuningInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parameters: WarrantyParameters = WarrantyParameters()


class ObservationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    machine_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    observed_at: datetime
    rms_mm_s: float = Field(ge=0, le=40)
    amps: float = Field(ge=0, le=60)
    spin_up_s: float = Field(ge=0, le=240)
    load_kg: float = Field(ge=0, le=25)


class ObservationBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observations: list[ObservationInput] = Field(min_length=1, max_length=5000)


class ObservationOut(BaseModel):
    id: str
    machine_id: str
    observed_at: datetime
    rms_mm_s: float
    amps: float
    spin_up_s: float
    load_kg: float
    checksum: str
    accepted: bool = True


class RepairOut(BaseModel):
    id: UUID
    machine_id: str
    repaired_at: datetime
    note: str
    recorded_at: datetime


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: ReceiptKind
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    receipt_key: str = Field(min_length=1, max_length=96)
    note: str | None = Field(None, max_length=600)


class ReceiptOut(BaseModel):
    id: UUID
    kind: ReceiptKind
    amount_cents: int
    receipt_key: str
    revision: int
    note: str | None
    created_at: datetime


class RevisionOut(BaseModel):
    revision: int
    trigger: str
    verdict: WarrantyVerdict
    adjusted_improvement: float | None
    threshold: float
    payable_cents: int
    net_paid_cents: int
    outstanding_cents: int
    basis: dict
    created_at: datetime


class SettlementOut(BaseModel):
    id: UUID
    machine_id: str
    repaired_at: datetime
    repair_id: UUID
    amount_cents: int
    parameters: WarrantyParameters
    verdict: WarrantyVerdict
    state: SettlementState
    revision: int
    payable_cents: int
    net_paid_cents: int
    outstanding_cents: int
    adjusted_improvement: float | None
    threshold: float
    window_start: datetime
    window_end: datetime
    control_machines: list[str]
    control_through: datetime | None
    last_hold_reason: str | None
    last_hold_at: datetime | None
    basis: dict | None
    created_at: datetime
    updated_at: datetime


class SettlementDetail(SettlementOut):
    revisions: list[RevisionOut]
    receipts: list[ReceiptOut]
    outcome: dict


class DispatchOut(BaseModel):
    settlement_id: UUID
    machine_id: str
    repaired_at: datetime
    verdict: WarrantyVerdict
    state: SettlementState
    revision: int
    payable_cents: int
    net_paid_cents: int
    outstanding_cents: int
    affected_settlements_held: list[UUID] = []


class RepairDispatchOut(RepairOut):
    affected_settlements_held: list[UUID] = []
    created: bool = True


def clamp_window(moment, params):
    ahead = timedelta(hours=params.window_before_hours)
    after = timedelta(hours=params.window_after_hours)
    return moment - ahead, moment + after
