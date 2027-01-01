"""Per-experiment terminal gateway request outcome aggregation (Phase 3).

Consumes non-blocking `LifecycleRecord` events from `InMemoryLifecycleRecorder`,
deduplicates by `(experiment_id, request_id)`, and aggregates terminal outcomes
without performing synchronous database writes on the gateway request path.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Optional, Set
from uuid import UUID

from app.gateway.recorder import LifecycleRecord, VALID_FINAL_OUTCOMES

DEFAULT_MAX_DEDUP_IDS_PER_EXPERIMENT = 100_000


@dataclass(frozen=True)
class ExperimentRequestOutcomes:
    """Immutable snapshot of terminal gateway request counts for one experiment."""

    total_requests: int = 0
    processed_requests: int = 0
    rejected_requests: int = 0
    throttled_requests: int = 0
    unavailable_service_requests: int = 0
    downstream_failures: int = 0

    def to_dict(self, *, complete: bool = True) -> Dict[str, Any]:
        return {
            "totalRequests": self.total_requests,
            "processedRequests": self.processed_requests,
            "rejectedRequests": self.rejected_requests,
            "throttledRequests": self.throttled_requests,
            "unavailableServiceRequests": self.unavailable_service_requests,
            "downstreamFailures": self.downstream_failures,
            "complete": complete,
        }


class _MutableCounters:
    def __init__(self, max_dedup_ids: int) -> None:
        self.total_requests: int = 0
        self.processed_requests: int = 0
        self.rejected_requests: int = 0
        self.throttled_requests: int = 0
        self.unavailable_service_requests: int = 0
        self.downstream_failures: int = 0
        self._seen_ids: Set[str] = set()
        self._seen_order: Deque[str] = deque()
        self._max_dedup_ids = max_dedup_ids

    def mark_seen(self, request_id: str) -> bool:
        """Return True if `request_id` is new, False if already counted."""
        if request_id in self._seen_ids:
            return False
        self._seen_ids.add(request_id)
        self._seen_order.append(request_id)
        if len(self._seen_order) > self._max_dedup_ids:
            oldest = self._seen_order.popleft()
            self._seen_ids.discard(oldest)
        return True

    def snapshot(self) -> ExperimentRequestOutcomes:
        return ExperimentRequestOutcomes(
            total_requests=self.total_requests,
            processed_requests=self.processed_requests,
            rejected_requests=self.rejected_requests,
            throttled_requests=self.throttled_requests,
            unavailable_service_requests=self.unavailable_service_requests,
            downstream_failures=self.downstream_failures,
        )


class ExperimentRequestOutcomeTracker:
    """Thread-safe in-memory per-experiment aggregator for terminal request outcomes."""

    def __init__(
        self,
        *,
        max_dedup_ids_per_experiment: int = DEFAULT_MAX_DEDUP_IDS_PER_EXPERIMENT,
    ) -> None:
        if max_dedup_ids_per_experiment <= 0:
            raise ValueError("max_dedup_ids_per_experiment must be > 0")
        self._max_dedup_ids = max_dedup_ids_per_experiment
        self._lock = threading.Lock()
        self._by_experiment: Dict[str, _MutableCounters] = {}

    def on_record(self, record: LifecycleRecord) -> None:
        """Consume one terminal `LifecycleRecord` without blocking."""
        exp_id = getattr(record, "experiment_id", None)
        if not isinstance(exp_id, str) or not exp_id.strip():
            return
        final_outcome = getattr(record, "final_outcome", None)
        if final_outcome not in VALID_FINAL_OUTCOMES:
            return
        request_id = getattr(record, "request_id", None)
        if not isinstance(request_id, str) or not request_id:
            return
        status_code = getattr(record, "status_code", 0)

        with self._lock:
            bucket = self._by_experiment.get(exp_id)
            if bucket is None:
                bucket = _MutableCounters(self._max_dedup_ids)
                self._by_experiment[exp_id] = bucket
            if not bucket.mark_seen(request_id):
                return

            bucket.total_requests += 1
            if final_outcome == "forwarded":
                bucket.processed_requests += 1
            elif final_outcome == "throttled":
                bucket.rejected_requests += 1
                if status_code == 429:
                    bucket.throttled_requests += 1
            elif final_outcome == "rejected":
                bucket.rejected_requests += 1
                if status_code == 503:
                    bucket.unavailable_service_requests += 1
            elif final_outcome == "failed":
                # Only upstream/downstream transport failures (502/504) are downstream
                # failures; gateway-generated 500 INTERNAL_ERROR is counted only in totalRequests.
                if status_code in (502, 504):
                    bucket.downstream_failures += 1

    def begin_experiment(self, experiment_id: UUID) -> None:
        """Ensure a zero-initialized bucket exists when an experiment starts."""
        key = str(experiment_id)
        with self._lock:
            if key not in self._by_experiment:
                self._by_experiment[key] = _MutableCounters(self._max_dedup_ids)

    def snapshot(self, experiment_id: UUID | str) -> Optional[ExperimentRequestOutcomes]:
        """Return current outcome counts for `experiment_id`, or None if untracked."""
        key = str(experiment_id)
        with self._lock:
            bucket = self._by_experiment.get(key)
            return bucket.snapshot() if bucket is not None else None

    def pop_experiment(self, experiment_id: UUID | str) -> Optional[ExperimentRequestOutcomes]:
        """Return and remove in-memory state after finalization persistence."""
        key = str(experiment_id)
        with self._lock:
            bucket = self._by_experiment.pop(key, None)
            return bucket.snapshot() if bucket is not None else None
