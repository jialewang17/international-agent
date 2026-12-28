"""S1-5B Fact Lock core: one immutable fact lock per version.

The lock records *already verified* facts and their original evidence excerpts.
It performs no semantic judgment, no retrieval and no model invocation: Part 1
remains the only fact judge, and ``api.fact_lock_binding`` is the only adapter
that may build an ``Part1Approval`` / ``VerifiedFact`` tuple, using trusted
server-side artifacts only (EvaluationResult, its audit Part 1 block, the
canonical EvidencePack and the ContentVersion).

Design rules enforced here:

* a version owns at most one lock. The source evaluation remains part of
  the provenance and cannot be substituted, even for identical claims;
* a first draft must be ``PASS`` + semantic judge ``APPLIED`` + both
  preservation states ``NOT_APPLICABLE`` (it has no parent version to preserve);
* a revision must be ``PASS`` + both preservation states ``FULLY_PRESERVED``,
  must name its exact parent ``(parent_version_id, source_evaluation_id)``, and
  every parent fact must appear in ``preserved_parent_claim_ids``;
* the parent lock must still exist when the child is written, and the same
  plan revision / evidence pack must still hold - otherwise the change is a
  re-validation case (supplemental retrieval belongs to S1-5C);
* the store never overwrites: an equal re-put is idempotent, a conflicting put
  is an error, and undo removes only the object created by that call.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from threading import RLock
from typing import Any, Callable, Dict, Optional, Tuple


class FactLockError(ValueError):
    """Fail-closed error raised whenever a lock cannot be trusted."""

    def __init__(self, message: str, code: str = "FACT_LOCK_INVALID"):
        super().__init__(message)
        self.code = code
        self.reason = message


def require(condition: Any, message: str, code: str = "FACT_LOCK_INVALID") -> None:
    if not condition:
        raise FactLockError(message, code)


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """One verified evidence excerpt behind a locked fact."""

    evidence_id: str
    source_ref: str
    original_excerpt: str
    # Canonical span identity (``span_id``) so the excerpt stays traceable.
    span_ref: str
    # Canonical source locator when the pack provides one; audit readability only.
    source_locator: str = ""

    def to_snapshot(self) -> Dict[str, str]:
        return {
            "evidence_id": self.evidence_id,
            "source_ref": self.source_ref,
            "source_locator": self.source_locator,
            "span_ref": self.span_ref,
            "original_excerpt": self.original_excerpt,
        }


@dataclass(frozen=True, slots=True)
class VerifiedFact:
    """One factual claim that passed Part 1, with its evidence excerpts."""

    claim_id: str
    statement: str
    evidence: Tuple[EvidenceRef, ...]

    def to_snapshot(self) -> Dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "statement": self.statement,
            "evidence": [ref.to_snapshot() for ref in self.evidence],
        }


@dataclass(frozen=True, slots=True)
class EvaluationIdentity:
    """Exact provenance of one evaluated version."""

    task_id: str
    version_id: str
    evaluation_id: str
    content_sha256: str
    evidence_pack_id: str
    plan_revision: int
    master_version_id: str
    parent_version_id: Optional[str] = None
    source_evaluation_id: Optional[str] = None
    pack_digest: str = ""

    def to_snapshot(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "version_id": self.version_id,
            "evaluation_id": self.evaluation_id,
            "content_sha256": self.content_sha256,
            "evidence_pack_id": self.evidence_pack_id,
            "plan_revision": self.plan_revision,
            "master_version_id": self.master_version_id,
            "parent_version_id": self.parent_version_id,
            "source_evaluation_id": self.source_evaluation_id,
            "pack_digest": self.pack_digest,
        }


@dataclass(frozen=True, slots=True)
class Part1Approval:
    """The server-owned Part 1 outcome that authorizes (or refuses) a lock."""

    identity: EvaluationIdentity
    status: str
    semantic_status: str
    preservation_status: str
    semantic_preservation_status: str
    blocking_claim_ids: Tuple[str, ...]
    passed_factual_claim_ids: Tuple[str, ...]
    # Parent claim IDs the existing Part 1 preservation checks confirmed.
    preserved_parent_claim_ids: Tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FactLock:
    identity: EvaluationIdentity
    facts: Tuple[VerifiedFact, ...]
    preserved_parent_claim_ids: Tuple[str, ...]

    @property
    def key(self) -> Tuple[str, str]:
        return self.identity.version_id, self.identity.evaluation_id

    def to_snapshot(self) -> Dict[str, Any]:
        """Desensitized, JSON-ready view of the lock (no raw body text)."""
        return {
            "version_id": self.identity.version_id,
            "evaluation_id": self.identity.evaluation_id,
            "task_id": self.identity.task_id,
            "content_sha256": self.identity.content_sha256,
            "evidence_pack_id": self.identity.evidence_pack_id,
            "plan_revision": self.identity.plan_revision,
            "master_version_id": self.identity.master_version_id,
            "parent_version_id": self.identity.parent_version_id,
            "source_evaluation_id": self.identity.source_evaluation_id,
            "preserved_parent_claim_ids": list(self.preserved_parent_claim_ids),
            "fact_count": len(self.facts),
            "facts": [fact.to_snapshot() for fact in self.facts],
        }


def checked_lock(
    identity: EvaluationIdentity,
    content: str,
    approval: Part1Approval,
    facts: Tuple[VerifiedFact, ...],
    parent: Optional[FactLock] = None,
) -> FactLock:
    """Validate one Part 1 PASS and freeze it into an immutable lock.

    ``content`` is the exact evaluated body; its digest must equal
    ``identity.content_sha256`` so a lock can never describe a different body.
    """
    require(
        all(
            nonempty(x)
            for x in (
                identity.task_id,
                identity.version_id,
                identity.evaluation_id,
                identity.evidence_pack_id,
                identity.master_version_id,
            )
        ),
        "missing evaluation identity",
        "FACT_LOCK_IDENTITY_INCOMPLETE",
    )
    require(identity == approval.identity, "evaluation/audit identity mismatch")
    require(
        identity.content_sha256 == sha256(content.encode("utf-8")).hexdigest(),
        "content digest mismatch",
        "FACT_LOCK_CONTENT_MISMATCH",
    )
    require(
        approval.status == "PASS"
        and approval.semantic_status == "APPLIED"
        and not approval.blocking_claim_ids,
        "Part 1 did not pass",
        "FACT_LOCK_PART1_NOT_PASSED",
    )
    require(type(facts) is tuple and bool(facts), "missing verified facts")
    ids = tuple(f.claim_id for f in facts)
    require(
        len(ids) == len(set(ids))
        and set(ids) == set(approval.passed_factual_claim_ids)
        and len(ids) == len(approval.passed_factual_claim_ids),
        "incomplete/duplicate factual claims",
    )
    for f in facts:
        require(
            nonempty(f.claim_id)
            and nonempty(f.statement)
            and type(f.evidence) is tuple
            and bool(f.evidence),
            "missing fact or bound evidence",
        )
        for e in f.evidence:
            require(
                all(nonempty(x) for x in (e.evidence_id, e.source_ref, e.original_excerpt)),
                "missing evidence provenance",
                "FACT_LOCK_EVIDENCE_INCOMPLETE",
            )

    states = (approval.preservation_status, approval.semantic_preservation_status)
    preserved = approval.preserved_parent_claim_ids
    if identity.parent_version_id is None and identity.source_evaluation_id is None:
        require(
            parent is None and not preserved and states == ("NOT_APPLICABLE",) * 2,
            "invalid initial version preservation",
            "FACT_LOCK_INITIAL_PRESERVATION_INVALID",
        )
    else:
        require(
            nonempty(identity.parent_version_id)
            and nonempty(identity.source_evaluation_id)
            and parent is not None,
            "revision parent lock required",
            "FACT_LOCK_PARENT_MISSING",
        )
        p = parent.identity
        require(
            (p.version_id, p.evaluation_id)
            == (identity.parent_version_id, identity.source_evaluation_id)
            and p.task_id == identity.task_id
            and p.master_version_id == identity.master_version_id
            and p.version_id != identity.version_id
            and p.evaluation_id != identity.evaluation_id,
            "wrong parent lock",
            "FACT_LOCK_PARENT_MISMATCH",
        )
        # S1-5B reuses the existing same-plan/same-pack revision flow; anything
        # else needs the existing re-validation flow (supplemental retrieval is
        # S1-5C).
        require(
            (p.plan_revision, p.evidence_pack_id, p.pack_digest)
            == (identity.plan_revision, identity.evidence_pack_id, identity.pack_digest),
            "plan or evidence changed; revalidation required",
            "FACT_LOCK_PLAN_OR_EVIDENCE_CHANGED",
        )
        require(
            states == ("FULLY_PRESERVED",) * 2
            and len(preserved) == len(set(preserved))
            and set(preserved) == {f.claim_id for f in parent.facts},
            "parent facts not fully covered by Part 1",
            "FACT_LOCK_PRESERVATION_INCOMPLETE",
        )
    return FactLock(
        identity,
        tuple(sorted(facts, key=lambda f: f.claim_id)),
        tuple(sorted(preserved)),
    )


class FactLockStore:
    """One lock per globally unique version_id. Check the exact source on reads.

    ``put_tracked`` returns the exact undo handle so the caller can coordinate
    the lock with the surrounding evaluation/audit/version transaction: a
    failure must remove only what this call created.
    """

    def __init__(self) -> None:
        self._rows: Dict[str, FactLock] = {}
        self._lock = RLock()

    def for_version(self, version_id: str) -> Optional[FactLock]:
        """Internal lookup. A public read must still check the exact evaluation."""
        with self._lock:
            return self._rows.get(version_id)

    def get(self, version_id: str, evaluation_id: str) -> Optional[FactLock]:
        with self._lock:
            row = self._rows.get(version_id)
            return row if row is not None and row.identity.evaluation_id == evaluation_id else None

    def get_snapshot(self, version_id: str, evaluation_id: str) -> Optional[Dict[str, Any]]:
        lock = self.get(version_id, evaluation_id)
        return lock.to_snapshot() if lock is not None else None

    def put_tracked(self, value: FactLock) -> Callable[[], None]:
        key = value.identity.version_id
        with self._lock:
            old = self._rows.get(key)
            if old is not None:
                require(old == value, "conflicting immutable fact lock", "FACT_LOCK_CONFLICT")
                return lambda: None
            i = value.identity
            if i.parent_version_id is not None or i.source_evaluation_id is not None:
                p = self.get(i.parent_version_id, i.source_evaluation_id)
                require(
                    p is not None
                    and p.identity.task_id == i.task_id
                    and p.identity.master_version_id == i.master_version_id
                    and p.identity.plan_revision == i.plan_revision
                    and p.identity.evidence_pack_id == i.evidence_pack_id
                    and p.identity.pack_digest == i.pack_digest
                    and set(value.preserved_parent_claim_ids) == {f.claim_id for f in p.facts},
                    "parent lock no longer available",
                    "FACT_LOCK_PARENT_MISSING",
                )
            self._rows[key] = value

        def undo() -> None:
            with self._lock:
                if self._rows.get(key) is value:
                    self._rows.pop(key)

        return undo

    def register_write(self, value: FactLock, undo_chain: list) -> None:
        """Register undo under the store lock, including an exception after insert."""
        key = value.identity.version_id
        with self._lock:
            old = self._rows.get(key)
            try:
                undo_chain.append(self.put_tracked(value))
            except Exception:
                if old is None and self._rows.get(key) is value:
                    self._rows.pop(key)
                raise

    def __len__(self) -> int:
        with self._lock:
            return len(self._rows)
