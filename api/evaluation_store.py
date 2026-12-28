"""In-memory snapshots of canonical EvaluationResult records.

I2-B-004B. No approval authority, publication, or durable database.
"""

from copy import deepcopy
from threading import RLock
from typing import Any, Callable, Dict, Iterable, Optional

from api.schemas import EvaluationResult

__all__ = ["EvaluationStoreError", "EvaluationResultStore", "EvaluationAuditStore"]


class EvaluationStoreError(ValueError):
    """Invalid result identity or immutable evaluation collision."""


def _insert_new(lock, rows, key, expected, write) -> Callable[[], None]:
    """Reserve an absent key and remember the actual object while holding one RLock."""
    with lock:
        if key in rows:
            raise EvaluationStoreError(f"evaluation identity collision: {key}")
        try:
            write()
            inserted = rows[key]
            if inserted != expected:
                raise EvaluationStoreError(f"unexpected evaluation write: {key}")
        except Exception:
            # The underlying put may have inserted the snapshot before raising.
            if rows.get(key) == expected:
                rows.pop(key, None)
            raise

    def undo() -> None:
        with lock:
            if rows.get(key) is inserted:
                rows.pop(key)

    return undo


class EvaluationResultStore:
    """Store defensive EvaluationResult snapshots by evaluation_id."""

    def __init__(self) -> None:
        self._results: dict[str, EvaluationResult] = {}
        self._lock = RLock()

    @staticmethod
    def _check_id(evaluation_id: str) -> None:
        if (
            not isinstance(evaluation_id, str)
            or not evaluation_id.strip()
        ):
            raise EvaluationStoreError(
                "evaluation_id must be a non-empty str"
            )

    def put(self, result: EvaluationResult) -> EvaluationResult:
        if not isinstance(result, EvaluationResult):
            raise EvaluationStoreError(
                "result must be api.schemas.EvaluationResult"
            )

        self._check_id(result.evaluation_id)

        if (
            not isinstance(result.content_version_id, str)
            or not result.content_version_id.strip()
        ):
            raise EvaluationStoreError(
                "content_version_id must be a non-empty str"
            )

        if not result.task_id.strip():
            raise EvaluationStoreError(
                "task_id must be a non-empty str"
            )

        if result.part != "evaluation":
            raise EvaluationStoreError(
                "only whole-pipeline EvaluationResult is accepted"
            )

        if result.status in {"APPROVED", "PUBLISHED"}:
            raise EvaluationStoreError(
                "evaluation has no approval or publishing authority"
            )

        snapshot = result.model_copy(deep=True)

        with self._lock:
            existing = self._results.get(result.evaluation_id)

            if existing is not None:
                if existing != snapshot:
                    raise EvaluationStoreError(
                        f"evaluation_id collision: {result.evaluation_id}"
                    )
                return existing.model_copy(deep=True)

            self._results[result.evaluation_id] = snapshot
            return snapshot.model_copy(deep=True)

    def put_new_tracked(self, result: EvaluationResult) -> Callable[[], None]:
        return _insert_new(
            self._lock, self._results, result.evaluation_id, result, lambda: self.put(result)
        )

    def get(
        self,
        evaluation_id: str,
    ) -> Optional[EvaluationResult]:
        self._check_id(evaluation_id)

        with self._lock:
            existing = self._results.get(evaluation_id)
            if existing is None:
                return None
            return existing.model_copy(deep=True)

    def rollback(self, evaluation_ids: Iterable[str]) -> None:
        """Remove only newly created evaluation results from a failed operation."""
        with self._lock:
            for evaluation_id in evaluation_ids:
                self._results.pop(evaluation_id, None)

    def all(self) -> list[EvaluationResult]:
        """Return defensive snapshots of all committed evaluations (read-only)."""
        with self._lock:
            return [item.model_copy(deep=True) for item in self._results.values()]

    def __len__(self) -> int:
        with self._lock:
            return len(self._results)


class EvaluationAuditStore:
    """Sidecar audit records keyed by evaluation_id (StepAudit + Part 1 + judge)."""

    def __init__(self) -> None:
        self._records: Dict[str, dict] = {}
        self._lock = RLock()

    @staticmethod
    def _check_id(evaluation_id: str) -> None:
        if not isinstance(evaluation_id, str) or not evaluation_id.strip():
            raise EvaluationStoreError("evaluation_id must be a non-empty str")

    def put(self, evaluation_id: str, audit: Dict[str, Any]) -> dict:
        self._check_id(evaluation_id)
        if not isinstance(audit, dict):
            raise EvaluationStoreError("evaluation audit must be a dict")
        snapshot = deepcopy(audit)
        with self._lock:
            existing = self._records.get(evaluation_id)
            if existing is not None:
                if existing != snapshot:
                    raise EvaluationStoreError(
                        f"evaluation audit collision: {evaluation_id}"
                    )
                return deepcopy(existing)
            self._records[evaluation_id] = snapshot
            return deepcopy(snapshot)

    def put_new_tracked(self, evaluation_id: str, audit: dict) -> Callable[[], None]:
        return _insert_new(
            self._lock, self._records, evaluation_id, audit, lambda: self.put(evaluation_id, audit)
        )

    def get(self, evaluation_id: str) -> Optional[dict]:
        self._check_id(evaluation_id)
        with self._lock:
            existing = self._records.get(evaluation_id)
            return deepcopy(existing) if existing is not None else None

    def rollback(self, evaluation_ids: Iterable[str]) -> None:
        """Remove sidecar audits for newly created evaluations on rollback."""
        with self._lock:
            for evaluation_id in evaluation_ids:
                self._records.pop(evaluation_id, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)
