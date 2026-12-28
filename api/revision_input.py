"""S1-4A trusted Revision Input assembled from canonical server-side stores.

Reads only stores; no model call, no mutation. Every binding that the
evaluation result claims (task, version, master, Plan revision, EvidencePack,
Rubric, Part 1 PASS) is re-verified against the canonical stores before a
revision is allowed to start.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any, Dict, List, Mapping, Optional, Tuple

from api.claim_store import ClaimStore, ClaimStoreError
from api.evidence_store import EvidencePackStore
from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore
from api.formal_claim_association import (
    FormalClaimAssociationError,
    resolve_formal_evaluation_context,
)
from api.rubric_loader import load_rubric
from api.schemas import Claim, ContentVersion, EvaluationResult, EvidencePack
from api.versioning import ContentVersionStore, VersioningError

ELIGIBLE_EVALUATION_STATUSES = frozenset(
    {"REVISION_RECOMMENDED", "HUMAN_REVIEW_PENDING", "COMPLETED"}
)
CANONICAL_DIMENSIONS = (
    "cross_cultural_comprehensibility",
    "cultural_expression_quality",
    "audience_fit",
    "narrative_engagement_potential",
    "genre_platform_fit",
    "naturalness_non_sloganeering",
)


class RevisionInputError(ValueError):
    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def _sha(text: str) -> str:
    return sha256((text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FormalRevisionInput:
    """Trusted, immutable snapshot for one formal directed revision."""

    task_id: str
    base_version_id: str
    content_role: str
    base_content: str
    base_content_sha256: str
    language: str
    genre: str
    format: str
    plan_revision: int
    evidence_pack_id: str
    master_version_id: str
    master_content: str
    master_content_sha256: str
    rubric_version: str
    evaluation_id: str
    evaluation: EvaluationResult
    evaluation_audit: Dict[str, Any]
    part1: Dict[str, Any]
    step_audit: Dict[str, Any]
    judge_execution: Dict[str, Any]
    trusted_context: Dict[str, Any]
    task_context: Dict[str, Any]
    narrative_plan: Dict[str, Any]
    evidence_pack: EvidencePack
    claims: Tuple[Claim, ...]
    base_evidence_map: Tuple[Dict[str, Any], ...]
    claim_association: Any
    part1_claim_traces: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    protected_fact_claims: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    protected_fact_binding_sha256: str = ""

    def compact_summary(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "base_version_id": self.base_version_id,
            "content_role": self.content_role,
            "language": self.language,
            "genre": self.genre,
            "format": self.format,
            "plan_revision": self.plan_revision,
            "evidence_pack_id": self.evidence_pack_id,
            "master_version_id": self.master_version_id,
            "base_content_sha256": self.base_content_sha256,
            "master_content_sha256": self.master_content_sha256,
            "rubric_version": self.rubric_version,
            "evaluation_id": self.evaluation_id,
            "evaluation_status": self.evaluation.status,
            "part1_status": self.part1.get("status", ""),
            "claim_ids": [c.claim_id for c in self.claims],
            "protected_fact_claim_ids": [
                str(row.get("claim_id", "")) for row in self.protected_fact_claims
            ],
            "protected_fact_binding_sha256": self.protected_fact_binding_sha256,
            "task_context": deepcopy(self.task_context),
            "narrative_plan_title": self.narrative_plan.get("title", ""),
        }


_SEMANTIC_CANONICAL = {
    "SUPPORTED": "SUPPORTED",
    "PARTIAL_SUPPORT": "PARTIAL_SUPPORT",
    "UNSUPPORTED": "UNSUPPORTED",
    "CONTRADICTED": "CONTRADICTED",
    "INSUFFICIENT_EVIDENCE": "INSUFFICIENT_EVIDENCE",
    "NOT_EVALUATED": "NOT_EVALUATED",
    "NOT_APPLICABLE": "NOT_APPLICABLE",
}
_TRACE_CANONICAL = {
    "supported": "SUPPORTED",
    "partial_support": "PARTIAL_SUPPORT",
    "unsupported": "UNSUPPORTED",
    "contradicted": "CONTRADICTED",
    "missing_evidence": "INSUFFICIENT_EVIDENCE",
    "pending_verification": "NOT_EVALUATED",
    "non_factual_expression": "NOT_APPLICABLE",
}


def _canonical_semantic(value: Any) -> str:
    return _SEMANTIC_CANONICAL.get(str(value or "").strip().upper(), "UNKNOWN")


def _canonical_trace(value: Any) -> str:
    return _TRACE_CANONICAL.get(str(value or "").strip().lower(), "UNKNOWN")


def _validate_protected_fact_binding(
    *,
    claims: Any,
    claim_association: Any,
    evaluation: EvaluationResult,
    part1: Mapping[str, Any],
) -> tuple[Tuple[Dict[str, Any], ...], str]:
    """Cross-check every bound Claim across the four trusted layers.

    Returns only fully passed factual claims (including factual presuppositions
    of question-form claims) and a deterministic binding digest.
    """
    store_by_id = {c.claim_id: c for c in claims}
    assoc_by_id = {str(row.get("claim_id", "")): row for row in claim_association.claims}
    trace_by_id = {str(row.claim_id): row for row in evaluation.claim_traces}
    part1_rows = list(part1.get("claims") or [])
    if not part1_rows:
        raise RevisionInputError(
            "PROTECTED_FACTS_MISSING",
            "Part 1 audit contains no claim facts; revision cannot be treated as an initial evaluation",
        )
    part1_by_id: Dict[str, Dict[str, Any]] = {}
    for row in part1_rows:
        cid = str(row.get("claim_id", "")) if isinstance(row, Mapping) else ""
        if not cid or cid in part1_by_id:
            raise RevisionInputError(
                "PROTECTED_FACT_BINDING_MISMATCH", "Part 1 claim IDs are missing or duplicated"
            )
        part1_by_id[cid] = dict(row)

    claim_ids = [c.claim_id for c in claims]
    id_set = set(claim_ids)
    if (
        len(claim_ids) != len(id_set)
        or len(assoc_by_id) != len(claim_association.claims)
        or len(trace_by_id) != len(evaluation.claim_traces)
        or set(assoc_by_id) != id_set
        or set(trace_by_id) != id_set
        or set(part1_by_id) != id_set
    ):
        raise RevisionInputError(
            "PROTECTED_FACT_BINDING_MISMATCH",
            "Claim IDs do not correspond one-to-one across store, association, evaluation and Part 1",
        )

    def mismatch(reason: str) -> None:
        raise RevisionInputError("PROTECTED_FACT_BINDING_MISMATCH", reason)

    def unique_ids(raw: Any, field_name: str) -> set[str]:
        if (not isinstance(raw, (list, tuple))
                or any(not isinstance(x, str) or not x.strip() for x in raw)
                or len(set(raw)) != len(raw)):
            mismatch(f"invalid or duplicate IDs in {field_name}")
        return set(raw)

    passed = unique_ids(part1.get("passed_claim_ids"), "passed_claim_ids")
    excluded = unique_ids(part1.get("non_factual_claim_ids"), "non_factual_claim_ids")
    if (passed & excluded or (passed | excluded) != id_set
            or part1.get("blocking_claim_ids") != [] or part1.get("status") != "PASS"):
        mismatch("Part 1 summary disagrees with the complete set of claims")
    sources = {x["evidence_id"]: x for x in claim_association.evidence_provenance}
    protected: List[Dict[str, Any]] = []
    for claim_id in claim_ids:
        store_claim = store_by_id[claim_id]
        assoc_row = assoc_by_id[claim_id]
        trace = trace_by_id[claim_id]
        row = part1_by_id[claim_id]

        if str(assoc_row.get("claim_text", "")) != store_claim.text:
            raise RevisionInputError(
                "PROTECTED_FACT_BINDING_MISMATCH", f"{claim_id}: association text differs"
            )
        if str(row.get("claim_text", "")) != store_claim.text:
            raise RevisionInputError(
                "PROTECTED_FACT_BINDING_MISMATCH", f"{claim_id}: Part 1 text differs"
            )
        semantic = _canonical_semantic(row.get("semantic_support_status"))
        trace_status = _canonical_trace(getattr(trace, "status", ""))
        if semantic != trace_status:
            raise RevisionInputError(
                "PROTECTED_FACT_BINDING_MISMATCH",
                f"{claim_id}: semantic support status and evaluation trace disagree",
            )

        candidates = unique_ids(assoc_row.get("candidate_evidence_ids"), "association")
        stored = unique_ids(store_claim.evidence_ids, "claim store")
        detail = row.get("semantic_support_detail")
        flags = assoc_row.get("structural_flags") or []
        if (not isinstance(detail, Mapping)
                or flags != row.get("structural_flags")
                or row.get("candidate_association_status") != assoc_row.get("candidate_link_status")
                or candidates != unique_ids(row.get("candidate_evidence_ids"), "audit candidates")
                or stored != unique_ids(row.get("claim_store_evidence_ids"), "audit store")
                or (stored and stored != candidates)
                or row.get("claim_trace_status") != trace.status
                or row.get("blocking_reasons") != []):
            mismatch(f"{claim_id}: inconsistent structural, trace or evidence state")

        selected = unique_ids(detail.get("evidence_ids"), "semantic support")
        claim_class = row.get("claim_class")
        question = "QUESTION_FORM" in flags
        if claim_id in excluded:
            if not (question and claim_class == "NON_FACTUAL_EXPRESSION"
                    and row.get("question_classification") == "NON_FACTUAL_EXPRESSION"
                    and row.get("claim_gate_status") == "NON_FACTUAL_EXPRESSION"
                    and semantic == "NOT_APPLICABLE" and not selected):
                mismatch(f"{claim_id}: inconsistent non-factual exemption")
            continue

        expected = "FACTUAL_PRESUPPOSITION" if question else "NOT_QUESTION_FORM"
        span_detail = row.get("original_span_detail")
        trace_detail = row.get("evidence_traceability_detail")
        if (not isinstance(span_detail, Mapping) or not isinstance(trace_detail, Mapping)
                or span_detail.get("status") != row.get("original_span_status")
                or trace_detail.get("status") != row.get("evidence_traceability_status")
                or candidates != unique_ids(span_detail.get("available_evidence_ids"), "available spans")
                or candidates != unique_ids(trace_detail.get("traceable_evidence_ids"), "traceable IDs")
                or span_detail.get("missing_span_evidence_ids")
                or trace_detail.get("missing_source_evidence_ids")
                or trace_detail.get("missing_from_pack_evidence_ids")):
            mismatch(f"{claim_id}: contradictory provenance details")
        valid_classes = ("FACTUAL_CLAIM", "FACTUAL_PRESUPPOSITION") if question else ("FACTUAL_CLAIM",)
        if (claim_class != "FACTUAL_CLAIM" or semantic != "SUPPORTED"
                or row.get("question_classification") != expected
                or row.get("claim_gate_status") != "PASSED"
                or row.get("candidate_association_status") != "CANDIDATE_LINKED"
                or row.get("evidence_traceability_status") != "TRACEABLE_TO_CANONICAL_PACK"
                or row.get("original_span_status") != "ORIGINAL_SPAN_AVAILABLE"
                or detail.get("claim_class") not in valid_classes
                or any(detail.get(k) != [] for k in
                       ("unsupported_aspects", "contradictions", "missing_information"))
                or not selected or not selected.issubset(candidates)):
            mismatch(f"{claim_id}: incomplete or inconsistent passed fact")
        for eid in candidates:
            source = sources.get(eid, {})
            if (source.get("source_binding_status") != "SOURCE_PRESENT"
                    or not source.get("original_span_available")
                    or not source.get("original_spans")):
                mismatch(f"{claim_id}: original source is no longer available")
        # Preserve candidate order for deterministic snapshots, but authorize
        # only the subset actually cited by the semantic judge.
        assoc_evidence = [eid for eid in assoc_row["candidate_evidence_ids"] if eid in selected]
        protected.append(
            {
                "claim_id": claim_id,
                "claim_text": store_claim.text,
                "semantic_support_status": semantic,
                "evidence_ids": assoc_evidence,
                "claim_class": claim_class,
                "question_classification": str(row.get("question_classification", "")),
                "original_span_status": str(row.get("original_span_status", "")),
            }
        )

    if not protected:
        raise RevisionInputError(
            "PROTECTED_FACTS_MISSING",
            "no fully passed, traceable factual claim is available for protected-fact preservation",
        )
    binding_payload = {
        "task_id": evaluation.task_id,
        "content_version_id": evaluation.content_version_id,
        "evaluation_id": evaluation.evaluation_id,
        "evidence_pack_id": evaluation.evidence_pack_id,
        "claims": protected,
    }
    digest = sha256(
        json.dumps(binding_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return tuple(protected), digest


def build_formal_revision_input(
    *,
    base_version_id: str,
    evaluation_id: str,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    evaluation_result_store: EvaluationResultStore,
    evaluation_audit_store: EvaluationAuditStore,
    session_store: Any,
    task_id: str = "",
    expected_content_sha256: str = "",
) -> FormalRevisionInput:
    if not isinstance(base_version_id, str) or not base_version_id.strip():
        raise RevisionInputError("INVALID_REQUEST", "content_version_id is required")
    if not isinstance(evaluation_id, str) or not evaluation_id.strip():
        raise RevisionInputError("INVALID_REQUEST", "evaluation_id is required")
    base_version_id = base_version_id.strip()
    evaluation_id = evaluation_id.strip()

    try:
        version: ContentVersion = version_store.get_version(base_version_id).model_copy(
            deep=True
        )
    except VersioningError as exc:
        raise RevisionInputError("VERSION_NOT_FOUND", str(exc)) from exc
    if version.content_version_id != base_version_id:
        raise RevisionInputError("VERSION_INVALID", "content version identity mismatch")
    if version.content_role != "target":
        if version.content_role == "master":
            raise RevisionInputError(
                "UNSUPPORTED_CONTENT_ROLE",
                "S1-4A implements target-language revision only; master revision is out of scope",
            )
        raise RevisionInputError(
            "NOT_FORMAL_VERSION", "formal revision requires a formal target ContentVersion"
        )
    if task_id.strip() and task_id.strip() != version.task_id:
        raise RevisionInputError("TASK_MISMATCH", "task_id does not match content version")
    if not version.task_id.strip():
        raise RevisionInputError("VERSION_INVALID", "content version has no canonical task_id")
    if not isinstance(version.content, str) or not version.content.strip():
        raise RevisionInputError("VERSION_INVALID", "content version body is empty")
    if (
        not isinstance(version.plan_revision, int)
        or isinstance(version.plan_revision, bool)
        or not isinstance(version.evidence_pack_id, str)
        or not version.evidence_pack_id.strip()
        or not (version.master_ref or "").strip()
    ):
        raise RevisionInputError(
            "VERSION_INVALID", "formal version lacks plan_revision, evidence_pack_id or master_ref"
        )
    base_sha = _sha(version.content)
    if expected_content_sha256 and expected_content_sha256 != base_sha:
        raise RevisionInputError(
            "CONTENT_SHA_MISMATCH", "expected_content_sha256 does not match current content"
        )

    evaluation = evaluation_result_store.get(evaluation_id)
    if evaluation is None:
        raise RevisionInputError("EVALUATION_NOT_FOUND", "evaluation result not found")
    evaluation = evaluation.model_copy(deep=True)
    if evaluation.part != "evaluation":
        raise RevisionInputError("EVALUATION_NOT_QUALIFIED", "not a whole-pipeline evaluation")
    if evaluation.task_id != version.task_id:
        raise RevisionInputError("CROSS_TASK_EVALUATION", "evaluation belongs to another task")
    if evaluation.content_version_id != version.content_version_id:
        raise RevisionInputError(
            "EVALUATION_VERSION_MISMATCH",
            "evaluation does not target the supplied content version",
        )
    if evaluation.status == "RETURN_TO_PART1" or evaluation.return_to_part1:
        raise RevisionInputError(
            "PART1_NOT_PASSED", "Part 1 blocked evaluation cannot be a revision input"
        )
    if evaluation.status == "INSUFFICIENT_CONTEXT":
        raise RevisionInputError(
            "EVALUATION_NOT_QUALIFIED", "insufficient-context evaluation cannot drive revision"
        )
    if evaluation.status not in ELIGIBLE_EVALUATION_STATUSES:
        raise RevisionInputError(
            "EVALUATION_NOT_QUALIFIED",
            f"evaluation status {evaluation.status!r} cannot drive a quality revision",
        )
    if evaluation.overall_score is not None or evaluation.human_review != "PENDING":
        raise RevisionInputError(
            "EVALUATION_NOT_QUALIFIED", "evaluation overall_score/human_review contract violated"
        )
    if evaluation.content_sha256 != base_sha:
        raise RevisionInputError(
            "EVALUATION_SHA_MISMATCH", "evaluation is stale for current content SHA-256"
        )
    if evaluation.plan_revision != version.plan_revision:
        raise RevisionInputError(
            "EVALUATION_PLAN_MISMATCH", "evaluation plan_revision does not match content version"
        )
    if evaluation.evidence_pack_id != version.evidence_pack_id:
        raise RevisionInputError(
            "EVALUATION_PACK_MISMATCH", "evaluation evidence_pack_id does not match content version"
        )

    rubric = load_rubric()
    if evaluation.rubric_version != rubric.rubric_version:
        raise RevisionInputError(
            "RUBRIC_VERSION_MISMATCH", "evaluation rubric_version is not the current rubric"
        )
    dim_ids = [d.dimension_id for d in evaluation.dimensions]
    if len(dim_ids) != 6 or set(dim_ids) != set(CANONICAL_DIMENSIONS):
        raise RevisionInputError(
            "EVALUATION_INCOMPLETE", "complete six-dimension Part 3 result is required"
        )
    audit = evaluation.audit
    if audit is None:
        raise RevisionInputError("EVALUATION_INCOMPLETE", "evaluation audit metadata missing")
    if (
        audit.rubric_version != rubric.rubric_version
        or audit.content_sha256 != base_sha
        or audit.plan_revision != version.plan_revision
        or audit.evidence_pack_id != version.evidence_pack_id
        or audit.part1_status != "PASS"
        or audit.step_audit_verdict != "COMPLETE"
        or audit.evaluator_type not in {"judge", "test_double_judge"}
    ):
        raise RevisionInputError(
            "EVALUATION_AUDIT_MISMATCH",
            "evaluation audit metadata does not prove a complete Part 1+Part 3 run",
        )
    if audit.master_version_id != (version.master_ref or ""):
        raise RevisionInputError(
            "MASTER_LINK_MISMATCH", "evaluation audit master_version_id differs from master_ref"
        )

    sidecar = evaluation_audit_store.get(evaluation_id)
    if not isinstance(sidecar, Mapping):
        raise RevisionInputError("EVALUATION_AUDIT_MISSING", "evaluation audit sidecar missing")
    sidecar = deepcopy(dict(sidecar))
    part1 = sidecar.get("part1")
    step_audit = sidecar.get("step_audit")
    judge_execution = sidecar.get("judge_execution")
    trusted_context = sidecar.get("trusted_context")
    if not isinstance(part1, Mapping) or not isinstance(step_audit, Mapping):
        raise RevisionInputError(
            "EVALUATION_AUDIT_MISMATCH", "evaluation sidecar lacks Part 1 or StepAudit"
        )
    if (
        part1.get("content_version_id") != version.content_version_id
        or part1.get("task_id") != version.task_id
        or part1.get("evidence_pack_id") != version.evidence_pack_id
        or part1.get("content_sha256") != base_sha
        or part1.get("status") != "PASS"
        or part1.get("blocking_claim_ids")
    ):
        raise RevisionInputError(
            "EVALUATION_AUDIT_MISMATCH", "Part 1 sidecar is not a PASS for this exact version"
        )
    if step_audit.get("verdict") != "COMPLETE":
        raise RevisionInputError(
            "EVALUATION_NOT_QUALIFIED", "evaluation StepAudit is not COMPLETE"
        )
    if not isinstance(judge_execution, Mapping) or judge_execution.get("judge_called") is not True:
        raise RevisionInputError(
            "EVALUATION_NOT_QUALIFIED", "Part 3 judge was not called in this evaluation"
        )

    # Master version must be the canonical actual master body for this task/pack/plan.
    try:
        master: ContentVersion = version_store.get_version(version.master_ref).model_copy(
            deep=True
        )
    except VersioningError as exc:
        raise RevisionInputError("MASTER_NOT_FOUND", str(exc)) from exc
    if (
        master.content_role != "master"
        or master.task_id != version.task_id
        or master.evidence_pack_id != version.evidence_pack_id
        or master.plan_revision != version.plan_revision
        or not (master.content or "").strip()
    ):
        raise RevisionInputError(
            "MASTER_LINK_INVALID", "master version does not match task/pack/plan"
        )
    if evaluation.master_version_id != master.content_version_id:
        raise RevisionInputError(
            "MASTER_LINK_MISMATCH", "evaluation master_version_id does not match master"
        )

    # Session / confirmed task / current Plan snapshot.
    if session_store is None:
        raise RevisionInputError("TASK_SESSION_MISSING", "story session store is required")
    try:
        exists = session_store.exists(version.task_id)
    except Exception:
        exists = False
    if not exists:
        raise RevisionInputError("TASK_SESSION_MISSING", "story task session not found")
    lock = getattr(session_store, "lock", None)
    try:
        if lock is not None:
            with lock:
                snapshot = session_store.snapshot(version.task_id)
                state = (
                    session_store.machine.get(version.task_id)
                    if hasattr(session_store, "machine")
                    else None
                )
        else:
            snapshot = session_store.snapshot(version.task_id)
            state = (
                session_store.machine.get(version.task_id)
                if hasattr(session_store, "machine")
                else None
            )
    except KeyError as exc:
        raise RevisionInputError("TASK_SESSION_MISSING", "story task session not found") from exc
    snapshot = deepcopy(snapshot)
    plan_snapshot = snapshot.get("plan")
    if not isinstance(plan_snapshot, Mapping):
        raise RevisionInputError("PLAN_MISSING", "current NarrativePlan is missing")
    if plan_snapshot.get("version") != version.plan_revision:
        raise RevisionInputError(
            "PLAN_REVISION_MISMATCH",
            "session NarrativePlan version does not match content plan_revision",
        )
    if state is not None and getattr(state, "plan_revision", None) != version.plan_revision:
        raise RevisionInputError(
            "PLAN_REVISION_MISMATCH",
            "workflow Plan revision does not match content plan_revision",
        )
    raw_task = dict(snapshot.get("task") or {})
    raw_task.pop("user_materials", None)
    task_context = {
        "task_id": version.task_id,
        "topic": raw_task.get("topic", ""),
        "audience": raw_task.get("audience", ""),
        "audience_knowledge": raw_task.get("audience_knowledge", "unknown"),
        "language": raw_task.get("language", ""),
        "platform": raw_task.get("platform", ""),
        "genre": raw_task.get("genre", ""),
        "user_requirements": raw_task.get("user_requirements", ""),
    }
    for field_name in ("topic", "audience", "language", "platform", "genre"):
        if not str(task_context.get(field_name) or "").strip():
            raise RevisionInputError(
                "TASK_CONTEXT_INCOMPLETE", f"confirmed task field missing: {field_name}"
            )
    if (
        str(task_context["language"]).strip().lower()
        != str(version.language or "").strip().lower()
    ):
        raise RevisionInputError(
            "TASK_LANGUAGE_MISMATCH",
            "content version language does not match the confirmed task language",
        )
    if version.genre and str(task_context["genre"]).strip() != str(version.genre).strip():
        raise RevisionInputError(
            "TASK_GENRE_MISMATCH",
            "content version genre does not match the confirmed task genre",
        )
    ground = snapshot.get("ground")
    if not isinstance(ground, Mapping) or ground.get("evidence_pack_id") != version.evidence_pack_id:
        raise RevisionInputError(
            "EVIDENCE_PACK_MISMATCH", "task Ground does not bind this content EvidencePack"
        )

    # Canonical EvidencePack + fresh formal Claim / association context.
    try:
        prepared, claims, pack = resolve_formal_evaluation_context(
            version.content_version_id,
            version_store=version_store,
            claim_store=claim_store,
            evidence_pack_store=evidence_pack_store,
            task_id=version.task_id,
            expected_content_sha256=base_sha,
        )
    except FormalClaimAssociationError as exc:
        raise RevisionInputError(exc.code, exc.reason) from exc
    except ClaimStoreError as exc:
        raise RevisionInputError("CLAIMS_UNAVAILABLE", str(exc)) from exc
    if pack.evidence_pack_id != version.evidence_pack_id:
        raise RevisionInputError("EVIDENCE_PACK_MISMATCH", "canonical pack identity mismatch")

    # Part 1 sidecar claims must refer to the same formal Claim snapshot.
    claim_ids = {c.claim_id for c in claims}
    for row in part1.get("claims") or []:
        if isinstance(row, Mapping) and row.get("claim_id") not in claim_ids:
            raise RevisionInputError(
                "EVALUATION_AUDIT_MISMATCH",
                "Part 1 sidecar references a Claim outside this content version",
            )

    protected_fact_claims, protected_binding_sha256 = _validate_protected_fact_binding(
        claims=claims,
        claim_association=prepared.claim_association,
        evaluation=evaluation,
        part1=part1,
    )

    return FormalRevisionInput(
        task_id=version.task_id,
        base_version_id=version.content_version_id,
        content_role=version.content_role,
        base_content=version.content,
        base_content_sha256=base_sha,
        language=version.language or "",
        genre=version.genre or task_context["genre"],
        format=version.format or "",
        plan_revision=version.plan_revision,
        evidence_pack_id=version.evidence_pack_id,
        master_version_id=master.content_version_id,
        master_content=master.content,
        master_content_sha256=_sha(master.content),
        rubric_version=rubric.rubric_version,
        evaluation_id=evaluation_id,
        evaluation=evaluation,
        evaluation_audit=sidecar,
        part1=deepcopy(dict(part1)),
        step_audit=deepcopy(dict(step_audit)),
        judge_execution=deepcopy(dict(judge_execution)),
        trusted_context=deepcopy(dict(trusted_context or {})),
        task_context=task_context,
        narrative_plan=deepcopy(dict(plan_snapshot)),
        evidence_pack=pack.model_copy(deep=True),
        claims=tuple(c.model_copy(deep=True) for c in claims),
        base_evidence_map=tuple(
            deepcopy(list(version.evidence_map or []))
        ),
        claim_association=prepared.claim_association,
        part1_claim_traces=tuple(
            deepcopy(list(part1.get("claims") or []))
        ),
        protected_fact_claims=protected_fact_claims,
        protected_fact_binding_sha256=protected_binding_sha256,
    )
