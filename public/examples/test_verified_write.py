"""Tests for ``verified_write``.

Run from the repo root: ``pytest public/examples/test_verified_write.py -v``.

Illustrative only: an in-memory "orders DB" and fake refund tools. Every tool
stamps the idempotency key on the row it writes, which is what the verifier
looks up. Only ``sleep`` is mocked (to record waits instead of waiting).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from verified_write import (
    Blocked,
    IdempotencyStore,
    VerificationFailed,
    log_claim,
    log_run,
    redact,
    verified_write,
)

SCHEMA = Path(__file__).parent.parent / "agent-log-line.schema.json"


# ----- System of record (fake) -------------------------------------------

@dataclass
class OrdersDB:
    """In-memory system of record. A real verifier gets a read-only credential."""

    rows: list[dict] = field(default_factory=list)

    def insert(self, row: dict) -> None:
        self.rows.append(row)

    def find(self, key: str) -> list[dict]:
        return [r for r in self.rows if r.get("idempotency_key") == key]


def _row(args: dict, key: str, rid: str, **over: Any) -> dict:
    return {"id": rid, "idempotency_key": key, "order_id": args["order_id"],
            "amount": args["amount"], "status": "created", **over}


# ----- Tools (various levels of honesty) ---------------------------------

@dataclass
class Result:
    id: str
    status: str = "created"

    def asdict(self) -> dict:
        return {"id": self.id, "status": self.status}


class HonestTool:
    def __init__(self, db: OrdersDB):
        self.db, self.calls = db, 0

    def call(self, args: dict, idempotency_key: str) -> Result:
        self.calls += 1
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert(_row(args, idempotency_key, rid))
        return Result(rid)


class LyingTool:
    """Returns success, writes nothing."""

    def call(self, args: dict, idempotency_key: str) -> Result:
        return Result(f"rf_{args['order_id'].lower()}")


class DuplicateTool:
    """Writes the row twice, both with the correct amount."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> Result:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert(_row(args, idempotency_key, rid))
        self.db.insert(_row(args, idempotency_key, rid + "_dup"))
        return Result(rid)


class WrongIdTool:
    """Writes a row but returns the id of a different, older refund."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> Result:
        self.db.insert(_row(args, idempotency_key, "rf_new"))
        return Result("rf_old")


class WrongAmountTool:
    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> Result:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert(_row(args, idempotency_key, rid, amount=4.99))
        return Result(rid)


class DictTool:
    """Returns a plain dict, and stores the amount as Decimal."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> dict:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert(_row(args, idempotency_key, rid, amount=Decimal(str(args["amount"]))))
        return {"id": rid, "status": "created"}


class SensitiveTool:
    """Writes a row with an extra sensitive column and a wrong amount."""

    def __init__(self, db: OrdersDB):
        self.db = db

    def call(self, args: dict, idempotency_key: str) -> Result:
        rid = f"rf_{args['order_id'].lower()}"
        self.db.insert(_row(args, idempotency_key, rid, amount=1, ssn="123-45-6789"))
        return Result(rid)


class RaisingTool:
    def call(self, args: dict, idempotency_key: str) -> Result:
        raise TimeoutError("upstream timed out")


class FlakyTool:
    """First call writes nothing, later calls write."""

    def __init__(self, db: OrdersDB):
        self.db, self.calls = db, 0

    def call(self, args: dict, idempotency_key: str) -> Result:
        self.calls += 1
        rid = f"rf_{args['order_id'].lower()}"
        if self.calls > 1:
            self.db.insert(_row(args, idempotency_key, rid))
        return Result(rid)


class LaggingTool:
    """Honest write that becomes readable only after ``visible_after`` reads.

    ``partial=True`` exposes a half-written row (amount missing) first.
    """

    def __init__(self, db: OrdersDB, visible_after: int, partial: bool = False):
        self.db, self.visible_after, self.partial = db, visible_after, partial
        self.reads = 0
        self._row: dict | None = None

    def call(self, args: dict, idempotency_key: str) -> Result:
        rid = f"rf_{args['order_id'].lower()}"
        self._row = _row(args, idempotency_key, rid)
        if self.partial:
            self.db.insert({**self._row, "amount": None})
        return Result(rid)

    def on_read(self) -> None:
        self.reads += 1
        if self.reads < self.visible_after:
            return
        if self.partial:
            self.db.rows[-1].update(self._row)
        elif self._row not in self.db.rows:
            self.db.insert(self._row)


# ----- Verify spec -------------------------------------------------------

@dataclass
class RefundSpec:
    db: OrdersDB
    fields: list[str] = field(default_factory=lambda: ["order_id", "amount", "status"])
    on_read: Any = None
    raise_on_read: bool = False
    reads: int = 0

    def find(self, key: str) -> list[dict]:
        self.reads += 1
        if self.raise_on_read:
            raise ConnectionError("replica down")
        if self.on_read is not None:
            self.on_read()
        return self.db.find(key)

    def expected(self, args: dict) -> dict:
        return {"order_id": args["order_id"], "amount": args["amount"], "status": "created"}


# ----- Fixtures ----------------------------------------------------------

@pytest.fixture
def db() -> OrdersDB:
    return OrdersDB()


@pytest.fixture
def spec(db) -> RefundSpec:
    return RefundSpec(db=db)


@pytest.fixture
def idem() -> IdempotencyStore:
    return IdempotencyStore()


@pytest.fixture
def events() -> list[dict]:
    return []


@pytest.fixture
def waits() -> list[float]:
    return []


@pytest.fixture
def call(spec, idem, events, waits):
    def _call(tool, args=None, run_id="r1", step=1, **kw):
        return verified_write(
            tool, args or {"order_id": "A123", "amount": 49.99}, kw.pop("spec", spec),
            run_id, step, tool_name="create_refund", tool_version="v1",
            sink=events.append, idempotency=kw.pop("idem", idem),
            sleep=waits.append, **kw,
        )
    return _call


def outcome(events: list[dict]) -> str:
    return events[-1]["verification_read"]["outcome"]


# ----- Verification outcomes ---------------------------------------------

def test_honest_tool_verifies(db, call, events):
    call(HonestTool(db))
    assert len(events) == 1
    assert outcome(events) == "verified"


def test_lying_tool_is_unverifiable(db, call, events):
    with pytest.raises(VerificationFailed) as exc:
        call(LyingTool())
    assert exc.value.outcome == "unverifiable"
    assert outcome(events) == "unverifiable"


def test_duplicate_rows_with_correct_amount_mismatch(db, call, events):
    with pytest.raises(VerificationFailed) as exc:
        call(DuplicateTool(db))
    assert exc.value.outcome == "mismatch"
    assert exc.value.diff == {"row_count": {"expected": 1, "got": 2}}


def test_returned_id_that_is_not_the_written_row_mismatches(db, call):
    with pytest.raises(VerificationFailed) as exc:
        call(WrongIdTool(db))
    assert exc.value.diff["id"] == {"expected": "rf_old", "got": "rf_new"}


def test_wrong_amount_mismatch_has_diff(db, call):
    with pytest.raises(VerificationFailed) as exc:
        call(WrongAmountTool(db))
    assert exc.value.diff == {"amount": {"expected": 49.99, "got": 4.99}}


def test_dict_result_and_decimal_amount_verify(db, call, events):
    call(DictTool(db))
    assert outcome(events) == "verified"


# ----- Retries and timing ------------------------------------------------

def test_slow_readback_eventually_verified(db, spec, call, events):
    tool = LaggingTool(db, visible_after=2)
    spec.on_read = tool.on_read
    call(tool)
    assert outcome(events) == "verified"


def test_partial_row_converges_instead_of_mismatching(db, spec, call, events):
    tool = LaggingTool(db, visible_after=2, partial=True)
    spec.on_read = tool.on_read
    call(tool)
    assert outcome(events) == "verified"


def test_lag_longer_than_retry_window_is_unverifiable(db, spec, call, events):
    tool = LaggingTool(db, visible_after=99)
    spec.on_read = tool.on_read
    with pytest.raises(VerificationFailed) as exc:
        call(tool)
    assert exc.value.outcome == "unverifiable"
    assert spec.reads == 3


def test_backoff_waits_and_no_sleep_after_last_read(call, waits):
    with pytest.raises(VerificationFailed):
        call(LyingTool())
    assert waits == [0.5, 1.0]  # reads at 0, 0.5, 1.5 s


# ----- Errors: nothing is silent -----------------------------------------

def test_tool_raise_is_logged_as_error(call, events):
    with pytest.raises(VerificationFailed) as exc:
        call(RaisingTool())
    assert exc.value.outcome == "error"
    assert events[0]["verification_read"] == {
        "outcome": "error", "payload": None, "diff": None, "error": "TimeoutError"}


def test_readback_raise_is_logged_as_error(db, spec, call, events):
    spec.raise_on_read = True
    with pytest.raises(VerificationFailed) as exc:
        call(HonestTool(db))
    assert exc.value.outcome == "error"
    assert events[0]["verification_read"]["error"] == "ConnectionError"


# ----- Idempotency -------------------------------------------------------

def test_same_key_same_args_does_not_call_tool_twice(db, call):
    tool = HonestTool(db)
    call(tool)
    call(tool)
    assert tool.calls == 1
    assert len(db.rows) == 1


def test_same_key_different_args_is_blocked_and_logged(db, call, events):
    tool = HonestTool(db)
    call(tool)
    with pytest.raises(Blocked):
        call(tool, args={"order_id": "A123", "amount": 99.99})
    assert events[-1]["type"] == "block"
    assert "different args" in events[-1]["reason"]
    assert tool.calls == 1


def test_failed_result_is_not_cached(db, call):
    tool = FlakyTool(db)
    with pytest.raises(VerificationFailed):
        call(tool)
    call(tool)  # same key: must re-execute, not replay the failure
    assert tool.calls == 2
    assert len(db.rows) == 1


def test_business_key_survives_a_new_run(db, call):
    """Two different runs, same business key: one write, not two."""
    tool = HonestTool(db)
    call(tool, run_id="rA", step=1, idempotency_key="refund:A123")
    call(tool, run_id="rB", step=7, idempotency_key="refund:A123")
    assert tool.calls == 1


def test_end_state_is_the_same_across_two_sequences(spec, idem, events, waits):
    """Judge the end state, not the path: both runs leave one identical row."""
    dbs, outcomes = [], []
    for run_id, step in [("rA", 1), ("rB", 5)]:
        d = OrdersDB()
        e: list[dict] = []
        verified_write(
            HonestTool(d), {"order_id": "A123", "amount": 49.99}, RefundSpec(db=d),
            run_id, step, tool_name="create_refund", tool_version="v1",
            sink=e.append, idempotency=IdempotencyStore(), sleep=waits.append,
            idempotency_key="refund:A123",
        )
        dbs.append(d.rows)
        outcomes.append(e[-1]["verification_read"]["outcome"])
    assert dbs[0] and dbs[0] == dbs[1]
    assert outcomes == ["verified", "verified"]


# ----- Guard and redaction -----------------------------------------------

def test_guard_blocks_before_tool_call(db, call, events):
    with pytest.raises(Blocked):
        call(HonestTool(db), guard=lambda a: (False, "amount exceeds budget"))
    assert events[0]["type"] == "block"
    assert events[0]["reason"] == "amount exceeds budget"
    assert events[0]["tool_name"] == "create_refund"
    assert db.rows == []


def test_guard_that_raises_is_blocked_and_logged(db, call, events):
    def bad_guard(_):
        raise RuntimeError("policy service down")

    with pytest.raises(Blocked):
        call(HonestTool(db), guard=bad_guard)
    assert events[0]["reason"] == "guard raised RuntimeError"
    assert db.rows == []


def test_secrets_are_redacted_in_args_payload_and_diff(db, call, events):
    with pytest.raises(VerificationFailed):
        call(SensitiveTool(db), args={"order_id": "A123", "amount": 49.99, "api_key": "sk-xyz"})
    ev = events[0]
    assert ev["args"]["api_key"] == "<redacted>"
    assert ev["verification_read"]["payload"]["ssn"] == "<redacted>"
    assert "123-45-6789" not in json.dumps(ev)


def test_redact_handles_nested_lists_and_word_boundaries():
    out = redact({"ok": 1, "nested": {"api_key": "x"}, "items": [{"token": "t"}, 2],
                  "classname": "kept", "user_ssn": "123"})
    assert out == {"ok": 1, "nested": {"api_key": "<redacted>"},
                   "items": [{"token": "<redacted>"}, 2],
                   "classname": "kept", "user_ssn": "<redacted>"}


# ----- Log lines match the published schema ------------------------------

def test_every_event_type_validates_against_the_schema(db, spec, idem, events, waits):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA.read_text())
    log_run(events.append, "r1", "prompt-v3", "model-x@2026-01")

    def run(tool, step, **kw):
        try:
            verified_write(
                tool, {"order_id": f"A{step}", "amount": 49.99}, spec, "r1", step,
                tool_name="create_refund", tool_version="v1", sink=events.append,
                idempotency=idem, sleep=waits.append, **kw)
        except (VerificationFailed, Blocked):
            pass

    run(HonestTool(db), 1)
    run(LyingTool(), 2)
    run(WrongAmountTool(db), 3)
    run(RaisingTool(), 4)
    run(HonestTool(db), 5, guard=lambda a: (False, "over budget"))
    log_claim(events.append, "r1", 1, "Refund created for A1.")

    assert {e["type"] for e in events} == {"run", "tool", "block", "claim"}
    assert {e["verification_read"]["outcome"] for e in events if e["type"] == "tool"} == {
        "verified", "unverifiable", "mismatch", "error"}
    for e in events:
        jsonschema.validate(e, schema)
