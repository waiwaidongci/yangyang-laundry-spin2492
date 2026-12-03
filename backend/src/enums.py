from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class WarrantyVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    INDETERMINATE = "indeterminate"


class SettlementState(StrEnum):
    HELD = "held"
    PAYABLE = "payable"
    PAID = "paid"
    NOT_DUE = "not_due"
    CLAWBACK_DUE = "clawback_due"


class ReceiptKind(StrEnum):
    PAYMENT = "payment"
    CLAWBACK = "clawback"
