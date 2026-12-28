"""S1-4A sidecar store for formal directed revision records (no version logic)."""
from __future__ import annotations

from copy import deepcopy
from threading import RLock
from typing import Any, Callable, Dict, Optional


class RevisionStoreError(ValueError):
    pass


class RevisionRecordStore:
    """Immutable in-memory snapshots keyed by revision_id."""

    def __init__(self) -> None:
        self._records: Dict[str, Dict[str, Any]] = {}
        self._lock = RLock()

    @staticmethod
    def _check_id(revision_id: str) -> None:
        if not isinstance(revision_id, str) or not revision_id.strip():
            raise RevisionStoreError("revision_id must be a non-empty str")

    def put(self, revision_id: str, record: Dict[str, Any]) -> Dict[str, Any]:
        self._check_id(revision_id)
        if not isinstance(record, dict):
            raise RevisionStoreError("revision record must be a dict")
        snapshot = deepcopy(record)
        with self._lock:
            existing = self._records.get(revision_id)
            if existing is not None:
                if existing != snapshot:
                    raise RevisionStoreError(f"revision record collision: {revision_id}")
                return deepcopy(existing)
            self._records[revision_id] = snapshot
            return deepcopy(snapshot)

    def put_new_atomic(
        self, revision_id: str, record: Dict[str, Any], *,
        validate: Optional[Callable[[], None]] = None,
    ) -> None:
        """Readers never observe a provisional success if the writer raises."""
        with self._lock:
            if revision_id in self._records:
                raise RevisionStoreError(f"revision record collision: {revision_id}")
            try:
                self.put(revision_id, record)
                if validate is not None:
                    validate()
            except Exception:
                self._records.pop(revision_id, None)
                raise

    def get(self, revision_id: str) -> Optional[Dict[str, Any]]:
        self._check_id(revision_id)
        with self._lock:
            existing = self._records.get(revision_id)
            return deepcopy(existing) if existing is not None else None

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)
