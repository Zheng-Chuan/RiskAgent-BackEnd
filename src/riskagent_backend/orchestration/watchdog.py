"""Runtime watchdog guards: step timeouts, max graph steps, and repeated tool-call breaker."""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from typing import Any

DEFAULT_STEP_TIMEOUT_MS = 30_000
DEFAULT_STEP_TIMEOUT_S = DEFAULT_STEP_TIMEOUT_MS / 1000.0
DEFAULT_MAX_GRAPH_STEPS = 50
DEFAULT_MAX_IDENTICAL_TOOL_CALLS = 3
_MAX_TRACKED_RUNS = 1024


def resolve_step_timeout_seconds(
    *,
    task: dict[str, Any],
    node: dict[str, Any],
    default_timeout_s: float = DEFAULT_STEP_TIMEOUT_S,
) -> float:
    """Resolve step timeout with a mandatory fallback so steps never hang unbounded."""
    timeout_ms = node.get("timeout_ms")
    if not isinstance(timeout_ms, int) or timeout_ms <= 0:
        policy = task.get("execution_policy") if isinstance(task.get("execution_policy"), dict) else {}
        timeout_ms = policy.get("default_timeout_ms")
    if isinstance(timeout_ms, int) and timeout_ms > 0:
        return timeout_ms / 1000.0
    return float(default_timeout_s)


def resolve_max_graph_steps(
    *,
    task: dict[str, Any],
    default_max_steps: int = DEFAULT_MAX_GRAPH_STEPS,
) -> int:
    """Resolve max graph steps from task or execution_policy."""
    raw = task.get("max_graph_steps")
    if not isinstance(raw, int) or raw <= 0:
        policy = task.get("execution_policy") if isinstance(task.get("execution_policy"), dict) else {}
        raw = policy.get("max_graph_steps")
    if isinstance(raw, int) and raw > 0:
        return int(raw)
    return int(default_max_steps)


def hash_tool_params(params: dict[str, Any] | None) -> str:
    """Compute a deterministic hash of user-facing tool params (excluding internal _* keys)."""
    if not isinstance(params, dict):
        return hashlib.blake2b(b"{}", digest_size=12).hexdigest()
    cleaned = {
        str(k): v
        for k, v in params.items()
        if not str(k).startswith("_") and k != "idempotency_key"
    }
    encoded = json.dumps(cleaned, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.blake2b(encoded, digest_size=12).hexdigest()


class ToolCallWatchdog:
    """Bounded, thread-safe per-run repeated identical tool-call circuit breaker."""

    def __init__(
        self,
        *,
        max_identical_tool_calls: int = DEFAULT_MAX_IDENTICAL_TOOL_CALLS,
        max_tracked_runs: int = _MAX_TRACKED_RUNS,
    ) -> None:
        self._max_identical = max(1, int(max_identical_tool_calls))
        self._max_runs = max(16, int(max_tracked_runs))
        self._lock = threading.Lock()
        self._runs: OrderedDict[str, dict[tuple[str, str, str], int]] = OrderedDict()

    def check_and_record(
        self,
        *,
        run_id: str,
        target_agent: str,
        action: str,
        params: dict[str, Any] | None = None,
        max_identical_tool_calls: int | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Record a tool invocation for ``run_id`` and return ``(allowed, evidence)``."""
        limit = (
            max(1, int(max_identical_tool_calls))
            if isinstance(max_identical_tool_calls, int) and max_identical_tool_calls > 0
            else self._max_identical
        )
        norm_run = str(run_id or "").strip() or "_anonymous"
        norm_agent = str(target_agent or "").strip() or "unknown"
        norm_action = str(action or "").strip() or "unknown"
        p_hash = hash_tool_params(params)
        sig = (norm_agent, norm_action, p_hash)

        with self._lock:
            run_counts = self._runs.get(norm_run)
            if run_counts is None:
                run_counts = {}
                self._runs[norm_run] = run_counts
                while len(self._runs) > self._max_runs:
                    self._runs.popitem(last=False)
            else:
                self._runs.move_to_end(norm_run)

            current = int(run_counts.get(sig, 0))
            next_count = current + 1
            if next_count > limit:
                return False, {
                    "reason": "watchdog_repeated_tool_call",
                    "run_id": norm_run,
                    "target_agent": norm_agent,
                    "action": norm_action,
                    "params_hash": p_hash,
                    "call_count": current,
                    "max_identical_tool_calls": limit,
                }
            run_counts[sig] = next_count
            return True, {
                "run_id": norm_run,
                "target_agent": norm_agent,
                "action": norm_action,
                "params_hash": p_hash,
                "call_count": next_count,
                "max_identical_tool_calls": limit,
            }

    def clear_run(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(str(run_id or "").strip(), None)

    def reset(self) -> None:
        with self._lock:
            self._runs.clear()


_WATCHDOG: ToolCallWatchdog | None = None
_WATCHDOG_LOCK = threading.Lock()


def get_tool_call_watchdog() -> ToolCallWatchdog:
    global _WATCHDOG
    if _WATCHDOG is None:
        with _WATCHDOG_LOCK:
            if _WATCHDOG is None:
                _WATCHDOG = ToolCallWatchdog()
    return _WATCHDOG


def reset_tool_call_watchdog() -> None:
    if _WATCHDOG is not None:
        _WATCHDOG.reset()


__all__ = [
    "DEFAULT_STEP_TIMEOUT_MS",
    "DEFAULT_STEP_TIMEOUT_S",
    "DEFAULT_MAX_GRAPH_STEPS",
    "DEFAULT_MAX_IDENTICAL_TOOL_CALLS",
    "ToolCallWatchdog",
    "get_tool_call_watchdog",
    "hash_tool_params",
    "reset_tool_call_watchdog",
    "resolve_max_graph_steps",
    "resolve_step_timeout_seconds",
]
