"""verified_write: wrap an agent tool call so "done" means the record exists.

Public example for the blog post "The Agent Says Done. The Database Says Otherwise."
Standard library only. Python 3.10+.

Contract
--------
The wrapper generates an idempotency key and passes it to the tool. The tool
must stamp that key on the record it writes. After the call, the verifier
looks the record up BY THAT KEY in the system of record (read-only
credential) and requires:

    * exactly one record carries the key (zero: unverifiable, two or more: mismatch)
    * its id equals the id the tool returned
    * every compared field equals the intent, not the tool's response

Verification outcomes
---------------------
    verified      one record, right id, every field equal
    mismatch      a record exists but is wrong (field diff, wrong id, or duplicates)
    unverifiable  no record found within the retry window
    error         the tool or the read-back raised

A guard refusal is a separate ``block`` event, not a verification outcome.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Protocol


class Blocked(Exception):
    """A precondition guard (or a key-reuse check) refused the call."""


class VerificationFailed(Exception):
    """Fail closed: the call ran but the read-back did not verify."""

    def __init__(self, outcome: str, diff: dict | None = None):
        self.outcome = outcome
        self.diff = diff
        super().__init__(f"{outcome}: {diff}")


class VerifySpec(Protocol):
    fields: list[str]

    def find(self, idempotency_key: str) -> list[dict]:
        """Every record in the system of record carrying this key."""

    def expected(self, args: dict) -> dict:
        """What the record should hold, derived from the intent (args)."""


EventSink = Callable[[dict], None]
Guard = Callable[[dict], tuple[bool, str]]


@dataclass
class IdempotencyStore:
    """In-memory cache of VERIFIED results. Lost on crash: use a durable store in production."""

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


_SECRET = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|bearer|(^|[_-])ssn($|[_-]))"
)


def redact(data: Any) -> Any:
    """Mask values whose key looks sensitive. Recurses into dicts and lists."""
    if isinstance(data, dict):
        return {
            k: "<redacted>" if _SECRET.search(str(k)) else redact(v)
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [redact(v) for v in data]
    return data


def _norm(x: Any) -> Any:
    """Make 49.99, Decimal('49.99') and '49.99' compare equal."""
    if isinstance(x, (int, float, Decimal)) and not isinstance(x, bool):
        return Decimal(str(x))
    return x


def compare(expected: dict, read: dict, fields: list[str]) -> dict:
    """Per-field diff; an empty dict means match."""
    diff = {}
    for f in fields:
        exp, got = expected.get(f), read.get(f)
        if _norm(exp) != _norm(got):
            diff[f] = {"expected": exp, "got": got}
    return diff


def _id(result: Any) -> str | None:
    return result.get("id") if isinstance(result, dict) else getattr(result, "id", None)


def _raw(result: Any) -> dict:
    if isinstance(result, dict):
        return result
    return result.asdict() if hasattr(result, "asdict") else {"id": _id(result)}


def _allow(_: dict) -> tuple[bool, str]:
    return True, ""


def log_run(sink: EventSink, run_id: str, prompt_version: str, model: str) -> None:
    """Once per run: which prompt and which model snapshot."""
    sink({"type": "run", "run_id": run_id, "prompt_version": prompt_version, "model": model})


def log_claim(sink: EventSink, run_id: str, step: int, agent_claim: str) -> None:
    """What the agent said after the call, verbatim. A hypothesis, not evidence."""
    sink({"type": "claim", "run_id": run_id, "step": step, "agent_claim": agent_claim})


def verified_write(
    tool,
    args: dict,
    spec: VerifySpec,
    run_id: str,
    step: int,
    tool_name: str,
    tool_version: str,
    sink: EventSink,
    idempotency: IdempotencyStore,
    guard: Guard = _allow,
    idempotency_key: str | None = None,
    retries: int = 3,
    base_wait: float = 0.5,
    sleep: Callable[[float], None] | None = None,
):
    """Run a tool call and verify the record exists. Raises unless verified.

    ``idempotency_key`` should name the business operation (``refund:A123``) so
    a resumed or retried run reuses it. The default ``run_id:step`` only
    protects a single run. Reads retry ``retries`` times with waits of
    ``base_wait * 2**i`` between them; the defaults give reads at 0, 0.5 and 1.5 s.
    """
    sleep = sleep or time.sleep
    key = idempotency_key or f"{run_id}:{step}"
    base = {"run_id": run_id, "step": step, "tool_name": tool_name, "tool_version": tool_version}

    def block(reason: str) -> None:
        sink({"type": "block", **base, "reason": reason, "args": redact(args)})
        raise Blocked(reason)

    def log(raw: dict, outcome: str, payload=None, diff=None, error: str | None = None) -> None:
        vr = {"outcome": outcome, "payload": redact(payload), "diff": redact(diff)}
        if error:
            vr["error"] = error
        sink({"type": "tool", **base, "args": redact(args),
              "raw_result": redact(raw), "verification_read": vr})

    try:
        allowed, reason = guard(args)
    except Exception as e:
        block(f"guard raised {type(e).__name__}")
    if not allowed:
        block(reason)

    try:
        cached = idempotency.get(key, args)
    except ValueError as e:
        block(str(e))
    if cached is not None:
        return cached

    try:
        result = tool.call(args, idempotency_key=key)
    except Exception as e:
        log({}, "error", error=type(e).__name__)
        raise VerificationFailed("error") from e
    raw, rid = _raw(result), _id(result)

    rows: list[dict] = []
    diff: dict | None = None
    for i in range(retries):
        try:
            rows = spec.find(key)
        except Exception as e:
            log(raw, "error", error=type(e).__name__)
            raise VerificationFailed("error") from e
        diff = None
        if len(rows) == 1:
            diff = compare({**spec.expected(args), "id": rid},
                           rows[0], ["id", *spec.fields])
        elif rows:
            diff = {"row_count": {"expected": 1, "got": len(rows)}}
        if rows and not diff:
            break
        if i < retries - 1:
            sleep(base_wait * 2 ** i)

    if not rows:
        log(raw, "unverifiable")
        raise VerificationFailed("unverifiable")
    payload = rows[0] if len(rows) == 1 else {"rows": rows}
    if diff:
        log(raw, "mismatch", payload, diff)
        raise VerificationFailed("mismatch", diff)

    log(raw, "verified", payload)
    idempotency.put(key, args, result)
    return result
