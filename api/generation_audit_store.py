"""Sidecar store for completed formal-generation StepAudit records (S1-1D-FIX).

Audit is not embedded in ContentVersion or draft business objects. Records are
keyed by content_version_id and returned separately by formal Create.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Dict, Iterable
from uuid import uuid4


class GenerationAuditStoreError(ValueError):
    pass


class GenerationAuditStore:
    def __init__(self) -> None:
        self._audits: Dict[str, dict] = {}
        self._lock = RLock()

    def put(self, content_version_id: str, audit: dict) -> dict:
        if not isinstance(content_version_id, str) or not content_version_id.strip():
            raise GenerationAuditStoreError("content_version_id is required")
        if not isinstance(audit, dict):
            raise GenerationAuditStoreError("audit must be a dict")
        with self._lock:
            if content_version_id in self._audits:
                raise GenerationAuditStoreError(
                    f"audit already exists for content version: {content_version_id}")
            snapshot = deepcopy(audit)
            self._audits[content_version_id] = snapshot
            return deepcopy(snapshot)

    def get(self, content_version_id: str) -> dict:
        with self._lock:
            try:
                return deepcopy(self._audits[content_version_id])
            except KeyError as exc:
                raise GenerationAuditStoreError(
                    f"audit not found for content version: {content_version_id}") from exc

    def rollback(self, content_version_ids: Iterable[str]) -> None:
        with self._lock:
            for version_id in content_version_ids:
                self._audits.pop(version_id, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._audits)


class GenerationDiagnosticStore:
    """In-memory sanitized diagnostics for formal model attempts (no secrets)."""

    def __init__(self) -> None:
        self._records: Dict[str, dict] = {}
        self._order: list[str] = []
        self._lock = RLock()

    def add(self, record: Dict[str, Any]) -> str:
        if not isinstance(record, dict):
            raise GenerationAuditStoreError("diagnostic record must be a dict")
        diag_id = f"diag_{uuid4().hex}"
        snapshot = deepcopy(record)
        snapshot["diagnostic_id"] = diag_id
        snapshot.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        with self._lock:
            self._records[diag_id] = snapshot
            self._order.append(diag_id)
        return diag_id

    def get(self, diagnostic_id: str) -> dict:
        with self._lock:
            try:
                return deepcopy(self._records[diagnostic_id])
            except KeyError as exc:
                raise GenerationAuditStoreError(
                    f"diagnostic not found: {diagnostic_id}") from exc

    def all(self) -> list[dict]:
        with self._lock:
            return [deepcopy(self._records[i]) for i in self._order]

    def last(self) -> dict:
        with self._lock:
            if not self._order:
                raise GenerationAuditStoreError("no diagnostics recorded")
            return deepcopy(self._records[self._order[-1]])

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)
