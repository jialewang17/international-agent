"""S1-5B host adapter: build a Fact Lock from trusted server-side artifacts.

Nothing here performs semantic judgment, retrieval or a model call. Every input
is a server-owned object:

* ``ContentVersion`` from ``ContentVersionStore`` (the exact evaluated body);
* ``EvaluationResult`` from ``EvaluationResultStore`` (identity + content digest);
* the ``part1`` block of the EvaluationAudit written by the same commit;
* the canonical ``EvidencePack`` (original excerpts / spans).

The adapter never trusts a request body, a generator self-report or a
``evidence_map``. If Part 1 does not expose enough detail to locate the
original excerpt, the lock is refused (``FACT_LOCK_EVIDENCE_INCOMPLETE``)
instead of being fabricated or re-judged.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass, replace
import json
from hashlib import sha256
from typing import Any, Dict, List, Mapping, Optional, Tuple

from api.fact_lock import (
    EvidenceRef,
    EvaluationIdentity,
    FactLock,
    FactLockError,
    Part1Approval,
    VerifiedFact,
    checked_lock,
)

#: Content roles that own a fact lock. Master and legacy versions keep their
#: existing behaviour: formal revision is target-only
#: (``revision_input.UNSUPPORTED_CONTENT_ROLE``), so a master lock could never
#: be consumed, and the active spec requires no master lock.
LOCKABLE_CONTENT_ROLE = "target"

FACTUAL_CLAIM = "FACTUAL_CLAIM"
GATE_PASSED = "PASSED"
FULLY_PRESERVED = "FULLY_PRESERVED"
NOT_APPLICABLE = "NOT_APPLICABLE"
SEMANTIC_APPLIED = "APPLIED"
PART1_PASS = "PASS"


def _mapping(value: Any) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return asdict(value)
    raise FactLockError("unsupported Part 1 payload", "FACT_LOCK_PART1_INVALID")


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _sha(text: str) -> str:
    return sha256((text or "").encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Canonical evidence excerpts
# --------------------------------------------------------------------------- #
def evidence_index(evidence_pack: Any) -> Dict[str, Dict[str, Any]]:
    """Index the canonical pack by evidence_id, keeping original spans only."""
    sources = {}
    for source in getattr(evidence_pack, "sources", ()) or ():
        if source.source_id in sources:
            raise FactLockError("ambiguous source ID", "FACT_LOCK_EVIDENCE_UNBOUND")
        sources[source.source_id] = source
    index: Dict[str, Dict[str, Any]] = {}
    for item in getattr(evidence_pack, "items", ()) or ():
        if item.evidence_id in index:
            raise FactLockError("ambiguous evidence ID", "FACT_LOCK_EVIDENCE_UNBOUND")
        source = sources.get(item.source_id)
        spans: List[Dict[str, str]] = []
        for span in item.spans or ():
            if span.source_id != item.source_id:
                continue
            if not _nonempty(span.text):
                continue
            spans.append({"span_id": str(span.span_id or ""), "text": span.text})
        index[item.evidence_id] = {
            "source_id": str(item.source_id or "") if source is not None else "",
            "source_locator": str(getattr(source, "uri", "") or ""),
            "spans": spans,
        }
    return index


def _evidence_refs(
    evidence_id: str,
    pack_index: Mapping[str, Dict[str, Any]],
) -> Tuple[EvidenceRef, ...]:
    entry = pack_index.get(evidence_id)
    if entry is None:
        raise FactLockError(
            f"evidence {evidence_id} is not in the canonical pack",
            "FACT_LOCK_EVIDENCE_MISSING",
        )
    source_ref = entry["source_id"] or entry["source_locator"]
    locator = entry["source_locator"]
    if not _nonempty(source_ref):
        raise FactLockError(
            f"evidence {evidence_id} has no canonical source",
            "FACT_LOCK_EVIDENCE_INCOMPLETE",
        )
    spans = entry["spans"]
    if (not spans or any(not _nonempty(span["span_id"]) for span in spans)
            or len({span["span_id"] for span in spans}) != len(spans)):
        raise FactLockError(
            f"evidence {evidence_id} has no original excerpt",
            "FACT_LOCK_EVIDENCE_INCOMPLETE",
        )
    return tuple(
        EvidenceRef(
            evidence_id=evidence_id,
            source_ref=source_ref,
            original_excerpt=span["text"],
            span_ref=span["span_id"],
            source_locator=locator,
        )
        for span in spans
    )


# --------------------------------------------------------------------------- #
# Identity / approval / facts
# --------------------------------------------------------------------------- #
def build_identity(version: Any, evaluation: Any) -> EvaluationIdentity:
    """Derive the lock identity from the stored version and its evaluation."""
    version_id = str(getattr(version, "content_version_id", "") or "")
    content = getattr(version, "content", "")
    if evaluation is None:
        raise FactLockError("evaluation is unavailable", "FACT_LOCK_EVALUATION_MISSING")
    if str(evaluation.content_version_id or "") != version_id:
        raise FactLockError(
            "evaluation does not target this version", "FACT_LOCK_IDENTITY_MISMATCH"
        )
    if str(evaluation.task_id or "") != str(version.task_id or ""):
        raise FactLockError("evaluation task differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if str(evaluation.evidence_pack_id or "") != str(version.evidence_pack_id or ""):
        raise FactLockError("evidence pack differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if evaluation.plan_revision != version.plan_revision:
        raise FactLockError("plan revision differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if str(evaluation.content_sha256 or "") != _sha(content):
        raise FactLockError("content digest differs", "FACT_LOCK_CONTENT_MISMATCH")
    if version.master_ref != evaluation.master_version_id:
        raise FactLockError("master version differs", "FACT_LOCK_IDENTITY_MISMATCH")
    master_version_id = str(version.master_ref or "")
    if not _nonempty(master_version_id):
        raise FactLockError(
            "version has no master reference", "FACT_LOCK_IDENTITY_INCOMPLETE"
        )
    return EvaluationIdentity(
        task_id=str(version.task_id or ""),
        version_id=version_id,
        evaluation_id=str(evaluation.evaluation_id or ""),
        content_sha256=str(evaluation.content_sha256 or ""),
        evidence_pack_id=str(version.evidence_pack_id or ""),
        plan_revision=int(version.plan_revision),
        master_version_id=master_version_id,
        parent_version_id=getattr(version, "parent_version_id", None),
        source_evaluation_id=getattr(version, "revision_of_evaluation_id", None),
    )


def build_part1_approval(identity: EvaluationIdentity, part1: Any) -> Part1Approval:
    """Translate the stored Part 1 result/audit into an approval record."""
    data = _mapping(part1)
    claims = [row for row in data.get("claims") or [] if isinstance(row, Mapping)]
    semantic = data.get("semantic_judge") or {}
    if not isinstance(semantic, Mapping):
        raise FactLockError("semantic judge block is invalid", "FACT_LOCK_PART1_INVALID")

    if data.get("status") != PART1_PASS or semantic.get("status") != SEMANTIC_APPLIED:
        raise FactLockError("Part 1 did not pass", "FACT_LOCK_PART1_NOT_PASSED")
    preservation_status = data.get("protected_fact_status")
    summary = data.get("fact_preservation_summary")
    if not isinstance(summary, Mapping) or not _nonempty(summary.get("status")):
        raise FactLockError("missing preservation summary", "FACT_LOCK_PART1_INVALID")
    summary_status = summary["status"]
    if (preservation_status != summary_status
            or ("preservation_status" in semantic
                and semantic["preservation_status"] != summary_status)):
        raise FactLockError("conflicting preservation states", "FACT_LOCK_PART1_INVALID")
    if summary.get("blocking_protected_claim_ids"):
        raise FactLockError("blocked parent facts", "FACT_LOCK_PART1_INVALID")
    semantic_preservation_status = summary_status

    passed_ids = tuple(str(x) for x in (data.get("passed_claim_ids") or []))
    blocking_ids = tuple(str(x) for x in (data.get("blocking_claim_ids") or []))
    factual_passed = tuple(
        str(row.get("claim_id") or "")
        for row in claims
        if str(row.get("claim_class") or "") == FACTUAL_CLAIM
        and str(row.get("claim_gate_status") or "") == GATE_PASSED
    )
    if set(factual_passed) != set(passed_ids):
        raise FactLockError(
            "Part 1 passed claims disagree with its claim rows",
            "FACT_LOCK_PART1_INVALID",
        )
    checks = data.get("protected_fact_checks")
    if not isinstance(checks, (list, tuple)):
        raise FactLockError("missing preservation checks", "FACT_LOCK_PART1_INVALID")
    preserved_ids = set()
    for check in checks:
        if (not isinstance(check, Mapping)
                or not _nonempty(check.get("protected_claim_id"))
                or check["protected_claim_id"] in preserved_ids
                or check.get("preservation_status") != FULLY_PRESERVED):
            raise FactLockError("invalid protected fact check", "FACT_LOCK_PRESERVATION_INCOMPLETE")
        preserved_ids.add(check["protected_claim_id"])
    if ("protected_claim_count" in summary
            and summary["protected_claim_count"] != len(preserved_ids)):
        raise FactLockError("inconsistent protection count", "FACT_LOCK_PART1_INVALID")
    preserved = tuple(sorted(preserved_ids))
    return Part1Approval(
        identity=identity,
        status=str(data.get("status") or ""),
        semantic_status=str(semantic.get("status") or ""),
        preservation_status=preservation_status,
        semantic_preservation_status=semantic_preservation_status,
        blocking_claim_ids=blocking_ids,
        passed_factual_claim_ids=factual_passed,
        preserved_parent_claim_ids=preserved,
    )


def build_verified_facts(
    part1: Any,
    pack_index: Mapping[str, Dict[str, Any]],
) -> Tuple[VerifiedFact, ...]:
    """Collect one verified fact per passed factual claim, with excerpts."""
    data = _mapping(part1)
    facts: List[VerifiedFact] = []
    for row in data.get("claims") or []:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("claim_class") or "") != FACTUAL_CLAIM:
            continue
        if str(row.get("claim_gate_status") or "") != GATE_PASSED:
            continue
        claim_id = str(row.get("claim_id") or "")
        statement = str(row.get("claim_text") or "")
        detail = row.get("semantic_support_detail") or {}
        if not isinstance(detail, Mapping):
            raise FactLockError(
                f"{claim_id}: semantic support detail is invalid", "FACT_LOCK_PART1_INVALID"
            )
        cited = [eid for eid in (detail.get("evidence_ids") or []) if _nonempty(eid)]
        if not cited:
            raise FactLockError(
                f"{claim_id}: no cited evidence", "FACT_LOCK_EVIDENCE_MISSING"
            )
        candidates = [eid for eid in (row.get("candidate_evidence_ids") or []) if _nonempty(eid)]
        outside = [eid for eid in cited if eid not in candidates]
        if outside:
            raise FactLockError(
                f"{claim_id}: cited evidence outside the candidate set",
                "FACT_LOCK_EVIDENCE_UNBOUND",
            )
        refs: List[EvidenceRef] = []
        for evidence_id in cited:
            refs.extend(_evidence_refs(evidence_id, pack_index))
        facts.append(
            VerifiedFact(claim_id=claim_id, statement=statement, evidence=tuple(refs))
        )
    return tuple(facts)


def pack_digest(pack: Any) -> str:
    """Bind even a same-ID evidence replacement. Production uses Pydantic JSON."""
    if hasattr(pack, "model_dump"):
        data = pack.model_dump(mode="json")
    else:
        # Structural doubles in the isolated adapter probe.
        data = {"id": pack.evidence_pack_id, "index": evidence_index(pack)}
    return _sha(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def require_parent_pack(lock: FactLock, pack: Any) -> None:
    if (getattr(pack, "evidence_pack_id", None) != lock.identity.evidence_pack_id
            or pack_digest(pack) != lock.identity.pack_digest):
        raise FactLockError("parent evidence changed", "FACT_LOCK_PLAN_OR_EVIDENCE_CHANGED")


def build_fact_lock(
    *,
    version: Any,
    evaluation: Any,
    part1: Any,
    evidence_pack: Any,
    parent: Optional[FactLock] = None,
) -> FactLock:
    """Validate identity + Part 1 + evidence and return an immutable lock."""
    identity = build_identity(version, evaluation)
    if _sha(getattr(version, "content", "")) != identity.content_sha256:
        raise FactLockError("content digest differs", "FACT_LOCK_CONTENT_MISMATCH")
    data = _mapping(part1)
    if str(data.get("content_version_id") or "") != identity.version_id:
        raise FactLockError("Part 1 version differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if str(data.get("content_sha256") or "") != identity.content_sha256:
        raise FactLockError("Part 1 digest differs", "FACT_LOCK_CONTENT_MISMATCH")
    if str(data.get("evidence_pack_id") or "") != identity.evidence_pack_id:
        raise FactLockError("Part 1 evidence pack differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if str(data.get("task_id") or "") != identity.task_id:
        raise FactLockError("Part 1 task differs", "FACT_LOCK_IDENTITY_MISMATCH")
    if getattr(evidence_pack, "evidence_pack_id", None) != identity.evidence_pack_id:
        raise FactLockError("canonical evidence pack differs", "FACT_LOCK_IDENTITY_MISMATCH")
    identity = replace(identity, pack_digest=pack_digest(evidence_pack))
    approval = build_part1_approval(identity, data)
    facts = build_verified_facts(data, evidence_index(evidence_pack))
    return checked_lock(identity, getattr(version, "content", ""), approval, facts, parent)


# --------------------------------------------------------------------------- #
# Entry-point helpers
# --------------------------------------------------------------------------- #
def initial_lock_applicability(version: Any) -> Tuple[bool, str]:
    """Decide whether this version is an initial draft that may own a lock."""
    role = str(getattr(version, "content_role", "") or "")
    if role != LOCKABLE_CONTENT_ROLE:
        return False, f"CONTENT_ROLE_NOT_LOCKED:{role or 'UNKNOWN'}"
    if getattr(version, "parent_version_id", None) is not None:
        return False, "VERSION_HAS_PARENT"
    if getattr(version, "revision_of_evaluation_id", None) is not None:
        return False, "VERSION_HAS_SOURCE_EVALUATION"
    return True, ""


def try_build_initial_lock(
    *,
    version: Any,
    evaluation: Any,
    part1: Any,
    evidence_pack: Any,
) -> Tuple[Optional[FactLock], str]:
    """Build the initial lock without ever raising.

    Returns ``(lock, "")`` on success or ``(None, reason)`` when the version is
    not lockable / Part 1 did not pass / the excerpt chain is incomplete. A
    missing lock is never fabricated later: a later revision of a lock-less
    version is refused by the revision entry point.
    """
    applicable, reason = initial_lock_applicability(version)
    if not applicable:
        return None, reason
    try:
        lock = build_fact_lock(
            version=version,
            evaluation=evaluation,
            part1=part1,
            evidence_pack=evidence_pack,
            parent=None,
        )
    except FactLockError as exc:
        return None, f"{exc.code}:{exc.reason}"
    return lock, ""


def verify_parent_lock(lock: FactLock, revision_input: Any) -> None:
    """Cross-check a parent lock against the trusted revision input."""
    identity = lock.identity
    checks = (
        (identity.version_id == revision_input.base_version_id, "PARENT_VERSION_MISMATCH"),
        (identity.evaluation_id == revision_input.evaluation_id, "PARENT_EVALUATION_MISMATCH"),
        (identity.task_id == revision_input.task_id, "PARENT_TASK_MISMATCH"),
        (
            identity.content_sha256 == revision_input.base_content_sha256,
            "PARENT_CONTENT_MISMATCH",
        ),
        (
            identity.evidence_pack_id == revision_input.evidence_pack_id,
            "PARENT_EVIDENCE_PACK_MISMATCH",
        ),
        (identity.plan_revision == revision_input.plan_revision, "PARENT_PLAN_MISMATCH"),
        (
            identity.master_version_id == revision_input.master_version_id,
            "PARENT_MASTER_MISMATCH",
        ),
    )
    for ok, code in checks:
        if not ok:
            raise FactLockError(
                f"parent lock does not match the revision base ({code})",
                f"FACT_LOCK_{code}",
            )
    locked_ids = {fact.claim_id for fact in lock.facts}
    bound = {
        str(row.get("claim_id") or "") for row in revision_input.protected_fact_claims
    }
    if locked_ids != bound:
        raise FactLockError(
            "parent lock facts and the trusted protected-fact binding differ",
            "FACT_LOCK_PARENT_BINDING_MISMATCH",
        )
    by_id = {fact.claim_id: fact for fact in lock.facts}
    for row in revision_input.protected_fact_claims:
        claim_id = str(row.get("claim_id") or "")
        fact = by_id.get(claim_id)
        if fact is None or fact.statement != str(row.get("claim_text") or ""):
            raise FactLockError(
                f"parent lock statement differs for {claim_id}",
                "FACT_LOCK_PARENT_BINDING_MISMATCH",
            )


