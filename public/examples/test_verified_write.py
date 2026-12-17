"""Tests for ``verified_write``.

Run with: ``pytest public/examples/test_verified_write.py -v``.

Illustrative only — uses an in-memory "orders DB" and fake refund tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from verified_write import (
    Blocked,
    IdempotencyStore,
    VerificationFailed,
    VerifySpec,
    redact,
    verified_write,
)


# ----- System of record (fake) -------------------------------------------

@dataclass
class OrdersDB:
    """In-memory system of record. Both tools and verifier read + write here,
    but a real deployment hands the verifier a read-only credential."""

    rows: dict[str, dict] = field(default_factory=dict)

    def insert(self, row: dict) -> None:
        self.rows[row["id"]] = row

    def read(self, record_id: str) -> dict | None:
        return self.rows.get(record_id)


# ----- Tools (various levels of honesty) ---------------------------------

@dataclass
class ToolResultObj:
    id: str
    status: str

    def asdict(self) -> dict:
        return {"id": self.id, "status": self.status}


class HonestRefundTool:
    """Writes the record as advertised, returns the id."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> ToolResultObj:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert({"id": rid, "order_id": args["order_id"], "amount": args["amount"], "status": "created"})
        return ToolResultObj(id=rid, status="created")


class LyingRefundTool:
    """Returns success but writes nothing."""

    def call(self, args: dict, idempotency_key: str) -> ToolResultObj:
        return ToolResultObj(id=f"rf_{args['order_id'].lower()}", status="created")


class DuplicateWritingTool:
    """Writes a duplicate row next to the one the agent expects — same order
    and amount, but the row we read-back is an earlier attempt we never saw."""

    def __init__(self, db: OrdersDB):
        self.db = db
        self._n = 0

    def call(self, args: dict, idempotency_key: str) -> ToolResultObj:
        self._n += 1
        rid = f"rf_{args['order_id'].lower()}_{self._n}"
        # duplicate: returns new rid but writes the OLD row shape (stale amount)
        self.db.insert({"id": rid, "order_id": args["order_id"], "amount": 0, "status": "created"})
        return ToolResultObj(id=rid, status="created")


class WrongAmountTool:
    """Writes with the wrong amount; everything else looks right."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> ToolResultObj:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert({"id": rid, "order_id": args["order_id"], "amount": 4.99, "status": "created"})
        return ToolResultObj(id=rid, status="created")


class SlowReadbackTool:
    """Honest write, but the DB only exposes the row after N reads."""

    def __init__(self, db: OrdersDB, visible_after: int):
        self.db = db
        self.visible_after = visible_after
        self.read_count = 0

    def call(self, args: dict, idempotency_key: str) -> ToolResultObj:
        rid = f"rf_{args['order_id'].lower()}"
        self._pending = {"id": rid, "order_id": args["order_id"], "amount": args["amount"], "status": "created"}
        self._rid = rid
        return ToolResultObj(id=rid, status="created")

    def expose_when_ready(self) -> None:
        self.read_count += 1
        if self.read_count >= self.visible_after:
            self.db.insert(self._pending)


# ----- Verify spec -------------------------------------------------------

@dataclass
class RefundSpec:
    db: OrdersDB
    fields: list[str] = field(default_factory=lambda: ["order_id", "amount", "status"])
    _on_read: Any = None  # test hook

    def read_by_id(self, record_id: str) -> dict | None:
        if self._on_read is not None:
            self._on_read()
        return self.db.read(record_id)

    def expected(self, args: dict) -> dict:
        return {
            "order_id": args["order_id"],
            "amount": args["amount"],
            "status": "created",
        }


# ----- Fixtures ----------------------------------------------------------

@pytest.fixture
def db() -> OrdersDB:
    return OrdersDB()


@pytest.fixture
def spec(db: OrdersDB) -> RefundSpec:
    return RefundSpec(db=db)


@pytest.fixture
def idem() -> IdempotencyStore:
    return IdempotencyStore()


@pytest.fixture
def events() -> list[dict]:
    return []


@pytest.fixture
def sink(events):
    return events.append


def _call(tool, spec, sink, idem, args=None, run_id="r1", step=1, **kw):
    args = args or {"order_id": "A123", "amount": 49.99}
    return verified_write(
        tool, args, spec, run_id, step,
        tool_name="create_refund", tool_version="v1",
        sink=sink, idempotency=idem,
        sleep=lambda s: None,  # tests never actually sleep
        **kw,
    )


# ----- Tests -------------------------------------------------------------

def test_honest_tool_verifies(db, spec, sink, idem, events):
    tool = HonestRefundTool(db)
    _call(tool, spec, sink, idem)
    assert len(events) == 1
    assert events[0]["verification_read"]["outcome"] == "verified"


def test_lying_tool_is_unverifiable(db, spec, sink, idem, events):
    tool = LyingRefundTool()
    with pytest.raises(VerificationFailed) as exc:
        _call(tool, spec, sink, idem)
    assert exc.value.outcome == "unverifiable"
    assert events[0]["verification_read"]["outcome"] == "unverifiable"


def test_duplicate_tool_mismatches(db, spec, sink, idem, events):
    tool = DuplicateWritingTool(db)
    with pytest.raises(VerificationFailed) as exc:
        _call(tool, spec, sink, idem)
    assert exc.value.outcome == "mismatch"
    assert exc.value.diff and "amount" in exc.value.diff


def test_wrong_amount_mismatch_has_diff(db, spec, sink, idem, events):
    tool = WrongAmountTool(db)
    with pytest.raises(VerificationFailed) as exc:
        _call(tool, spec, sink, idem)
    diff = exc.value.diff
    assert diff["amount"] == {"expected": 49.99, "got": 4.99}


def test_slow_readback_eventually_verified(db, spec, sink, idem, events):
    tool = SlowReadbackTool(db, visible_after=2)
    spec._on_read = tool.expose_when_ready
    _call(tool, spec, sink, idem)
    assert events[0]["verification_read"]["outcome"] == "verified"


def test_readback_never_appears_is_unverifiable(db, spec, sink, idem):
    tool = SlowReadbackTool(db, visible_after=99)  # never within retries
    spec._on_read = tool.expose_when_ready
    with pytest.raises(VerificationFailed) as exc:
        _call(tool, spec, sink, idem, retries=2)
    assert exc.value.outcome == "unverifiable"


def test_same_idempotency_key_same_args_does_not_double_call(db, spec, sink, idem, events):
    tool = HonestRefundTool(db)
    _call(tool, spec, sink, idem)
    _call(tool, spec, sink, idem)  # same (run_id, step)
    # DB has one row; wrapper served from cache the second time
    assert len(db.rows) == 1
    assert len(events) == 2


def test_same_idempotency_key_different_args_is_rejected(db, spec, sink, idem):
    tool = HonestRefundTool(db)
    _call(tool, spec, sink, idem, args={"order_id": "A123", "amount": 49.99})
    with pytest.raises(ValueError):
        _call(tool, spec, sink, idem, args={"order_id": "A123", "amount": 99.99})


def test_state_equivalence_across_two_sequences(db, spec, sink, idem):
    """Judging by the end state: two different call sequences reach the
    same final refund row and both verify."""
    tool = HonestRefundTool(db)
    _call(tool, spec, sink, idem, run_id="rA", step=1)
    db2 = OrdersDB()
    spec2 = RefundSpec(db=db2)
    tool2 = HonestRefundTool(db2)
    idem2 = IdempotencyStore()
    _call(tool2, spec2, sink, idem2, run_id="rB", step=1)
    assert db.rows == db2.rows


def test_redaction_masks_secrets_in_args_log(db, spec, sink, idem, events):
    tool = HonestRefundTool(db)
    _call(tool, spec, sink, idem, args={"order_id": "A123", "amount": 49.99, "api_key": "sk-xyz"})
    assert events[0]["args"]["api_key"] == "<redacted>"


def test_guard_blocks_before_tool_call(db, spec, sink, idem, events):
    tool = HonestRefundTool(db)
    with pytest.raises(Blocked):
        _call(
            tool, spec, sink, idem,
            guard=lambda a: (False, "amount exceeds budget"),
        )
    assert events[0]["type"] == "block"
    assert events[0]["reason"] == "amount exceeds budget"
    assert len(db.rows) == 0  # tool was never called


def test_redact_helper_handles_nested():
    out = redact({"ok": 1, "nested": {"api_key": "x", "safe": 2}, "token": "t"})
    assert out == {"ok": 1, "nested": {"api_key": "<redacted>", "safe": 2}, "token": "<redacted>"}
