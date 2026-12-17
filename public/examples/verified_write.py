"""verified_write — wrap an agent tool call so success means the world changed.

Public example for the blog post "The Agent Says Done. The Database Says Otherwise."
No external dependencies. Python 3.10+.

Contract
--------
Given a tool call that performs a side-effect (a write) and returns an id,
verify by reading that id from the system of record with a separate,
read-only credential. Fail closed on mismatch or unverifiable.

Outcomes
--------
    verified      — read-back matches expected on every compared field
    mismatch      — read-back differs; diff attached
    unverifiable  — read-back timed out or verifier absent
    blocked       — a precondition guard refused the call
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


class Blocked(Exception):
    """Precondition guard refused the call (authority, approval, budget)."""


class VerificationFailed(Exception):
    """Fail-closed: the write ran but the read-back did not verify."""

    def __init__(self, outcome: str, diff: dict | None = None):
        self.outcome = outcome
        self.diff = diff
        super().__init__(f"{outcome}: {diff}")


class Tool(Protocol):
    def call(self, args: dict, idempotency_key: str) -> "ToolResult": ...


class ToolResult(Protocol):
    id: str

    def asdict(self) -> dict: ...


class VerifySpec(Protocol):
    fields: list[str]

    def read_by_id(self, record_id: str) -> dict | None: ...
    def expected(self, args: dict) -> dict: ...


@dataclass
class VerificationRead:
    outcome: str
    payload: dict | None = None
    diff: dict | None = None


EventSink = Callable[[dict], None]


@dataclass
class IdempotencyStore:
    """In-memory, append-only cache for ``(run_id, step)`` keys."""

    _store: dict[str, tuple[dict, Any]] = field(default_factory=dict)

    def get(self, key: str, args: dict) -> Any | None:
        prior = self._store.get(key)
        if prior is None:
            return None
        prior_args, result = prior
        if prior_args != args:
            raise ValueError(f"idempotency key {key} reused with different args")
        return result

    def put(self, key: str, args: dict, result: Any) -> None:
        self._store[key] = (args, result)


_SECRET_PATTERNS = [
    re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|bearer)"),
    re.compile(r"ssn", re.IGNORECASE),
]


def redact(data: dict) -> dict:
    """Shallow redaction — mask values whose key looks sensitive."""
    out: dict = {}
    for k, v in data.items():
        if any(p.search(str(k)) for p in _SECRET_PATTERNS):
            out[k] = "<redacted>"
        elif isinstance(v, dict):
            out[k] = redact(v)
        else:
            out[k] = v
    return out


def compare(expected: dict, read: dict, fields: list[str]) -> dict:
    """Return a per-field diff; empty dict means match."""
    diff: dict = {}
    for f in fields:
        exp = expected.get(f)
        got = read.get(f)
        if exp != got:
            diff[f] = {"expected": exp, "got": got}
    return diff


Guard = Callable[[dict], tuple[bool, str]]


def _no_op_guard(_: dict) -> tuple[bool, str]:
    return True, ""


def verified_write(
    tool: Tool,
    args: dict,
    spec: VerifySpec,
    run_id: str,
    step: int,
    tool_name: str,
    tool_version: str,
    sink: EventSink,
    idempotency: IdempotencyStore,
    guard: Guard = _no_op_guard,
    retries: int = 3,
    base_wait: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
):
    """Run a tool call and verify the world changed.

    1. Precondition guard. Refusal => emit block event, raise ``Blocked``.
    2. Call tool with idempotency key ``f"{run_id}:{step}"``.
    3. Grab returned id. Missing id => ``unverifiable``.
    4. Read-back via ``spec.read_by_id`` with bounded exponential retry.
    5. Compare read-back to ``spec.expected(args)`` on ``spec.fields``.
    6. Emit tool event (args + raw_result redacted).
    7. Fail closed on anything but ``verified``.
    """
    key = f"{run_id}:{step}"

    allowed, reason = guard(args)
    if not allowed:
        sink({
            "type": "block",
            "run_id": run_id,
            "step": step,
            "reason": reason,
            "args": redact(args),
        })
        raise Blocked(reason)

    cached = idempotency.get(key, args)
    if cached is not None:
        result = cached
    else:
        result = tool.call(args, idempotency_key=key)
        idempotency.put(key, args, result)

    raw_result = result.asdict() if hasattr(result, "asdict") else {"id": result.id}
    rid = getattr(result, "id", None)

    read: dict | None = None
    if rid is None:
        vread = VerificationRead(outcome="unverifiable")
    else:
        for i in range(retries):
            read = spec.read_by_id(rid)
            if read is not None:
                break
            sleep(base_wait * (2 ** i))
        if read is None:
            vread = VerificationRead(outcome="unverifiable")
        else:
            diff = compare(spec.expected(args), read, spec.fields)
            if not diff:
                vread = VerificationRead(outcome="verified", payload=read)
            else:
                vread = VerificationRead(outcome="mismatch", payload=read, diff=diff)

    sink({
        "type": "tool",
        "run_id": run_id,
        "step": step,
        "tool_name": tool_name,
        "tool_version": tool_version,
        "args": redact(args),
        "raw_result": redact(raw_result),
        "verification_read": {
            "outcome": vread.outcome,
            "payload": vread.payload,
            "diff": vread.diff,
        },
    })

    if vread.outcome != "verified":
        raise VerificationFailed(vread.outcome, vread.diff)

    return result
