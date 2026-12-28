"""S1-3A formal Evaluation orchestration (Part 1 gate + Part 3 Rubric judge).

Uses the trusted S1-2 ``FormalEvaluationInput``, runs the formal Part 1 gate
(with an optional pluggable semantic-support judge), and only when Part 1
passes calls the existing Part 3 adapter with a concrete ``ChinaStoryJudge``.
The model input is assembled exclusively from trusted server-side data
(ContentVersion, StorySession TaskContext, confirmed NarrativePlan, actual
master ContentVersion text for targets, canonical EvidencePack and Part 1
summary). No Store is mutated; legacy ``evaluate_content_version`` is untouched.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from api.evaluation_judge import EvaluationJudgeError, ModelChinaStoryJudge, ModelPart1SemanticJudge
from api.evaluation_part3 import (
    STATUS_INSUFFICIENT_CONTEXT,
    STATUS_RETURN_TO_PART1,
    Part3Error,
    evaluate_part3_with_audit,
    validate_runtime_evaluation,
)
from api.formal_claim_association import FormalEvaluationInput
from api.formal_evaluation_part1 import (
    PART1_PASS,
    FormalPart1Result,
    Part1SemanticJudge,
    evaluate_formal_part1,
)
from api.rubric_loader import Rubric, load_rubric
from api.schemas import (
    Claim,
    ContentVersion,
    EvaluationAuditMetadata,
    EvaluationResult,
    EvidencePack,
)
from api.versioning import ContentVersionStore, VersioningError, same_version_snapshot
from utils import step_audit as sa
from utils.step_audit import StepAudit

EVALUATION_INPUT_VERSION = "s1-3a-evaluation-input-v1"


class FormalEvaluationError(RuntimeError):
    """Fail-closed formal evaluation error with optional StepAudit sidecar."""

    def __init__(
        self,
        code: str,
        reason: str,
        *,
        step_audit: Optional[Dict[str, Any]] = None,
        diagnostic_id: str = "",
    ):
        self.code = code
        self.reason = reason
        self.step_audit = step_audit
        self.diagnostic_id = diagnostic_id
        super().__init__(reason)


@dataclass
class FormalEvaluationOutcome:
    result: EvaluationResult
    part1: FormalPart1Result
    step_audit: Dict[str, Any]
    judge_execution: Dict[str, Any]
    trusted_context: Dict[str, Any]
    evaluation_input: FormalEvaluationInput


def default_evaluation_judges() -> Tuple[Optional[Part1SemanticJudge], Optional[Any]]:
    """Production judge provider.

    Real model calls are only enabled when ``EVALUATION_ENABLE_LIVE=1`` (the
    same explicit live gate pattern as Gate A). Offline/test environments get
    ``(None, None)``; callers may inject test doubles through the function
    parameters or by replacing this provider in the API layer.
    """
    if os.environ.get("EVALUATION_ENABLE_LIVE") != "1":
        return None, None
    return ModelPart1SemanticJudge(), ModelChinaStoryJudge()


@dataclass(frozen=True)
class _TrustedContext:
    # Private deep copy. Never send version metadata to either judge.
    version_snapshot: ContentVersion
    version_content: str
    version_language: str
    version_role: str
    task_projection: Dict[str, Any]
    audience_profile: Dict[str, Any]
    narrative_plan: Optional[Dict[str, Any]]
    master_version_id: str
    master_content: str
    master_language: str
    master_sha256: str
    missing_context: Tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.missing_context


def _sha256(text: str) -> str:
    from hashlib import sha256

    return sha256((text or "").encode("utf-8")).hexdigest()


def _session_snapshot(session_store: Any, task_id: str) -> Optional[Dict[str, Any]]:
    if session_store is None:
        return None
    try:
        if hasattr(session_store, "exists") and not session_store.exists(task_id):
            return None
        lock = getattr(session_store, "lock", None)
        if lock is not None:
            with lock:
                return session_store.snapshot(task_id)
        return session_store.snapshot(task_id)
    except Exception:
        return None


def _prepare_trusted_context(
    *,
    formal_input: FormalEvaluationInput,
    version_store: ContentVersionStore,
    session_store: Any,
) -> _TrustedContext:
    try:
        version = version_store.get_version(
            formal_input.content_version_id
        ).model_copy(deep=True)
    except VersioningError as exc:
        raise FormalEvaluationError("VERSION_NOT_FOUND", str(exc)) from exc
    if version.content_version_id != formal_input.content_version_id:
        raise FormalEvaluationError("VERSION_INVALID", "content version identity mismatch")
    if version.content_role != formal_input.content_role:
        raise FormalEvaluationError("VERSION_INVALID", "content role mismatch")
    if (
        version.task_id != formal_input.task_id
        or version.evidence_pack_id != formal_input.evidence_pack_id
        or version.master_ref != formal_input.master_ref
        or tuple(version.claim_ids) != formal_input.claim_association.formal_claim_ids
        or (version.language or "") != formal_input.language
    ):
        raise FormalEvaluationError(
            "CONTENT_CHANGED_DURING_EVALUATION", "version bindings changed before evaluation"
        )
    if type(version.plan_revision) is not int or version.plan_revision != formal_input.plan_revision:
        raise FormalEvaluationError(
            "PLAN_CHANGED_DURING_EVALUATION", "version plan changed before evaluation"
        )
    if _sha256(version.content) != formal_input.content_sha256:
        raise FormalEvaluationError(
            "CONTENT_CHANGED_DURING_EVALUATION",
            "content version changed before evaluation input was consumed",
        )

    missing: List[str] = []
    snapshot = _session_snapshot(session_store, formal_input.task_id)
    task_projection: Dict[str, Any] = {}
    audience_profile: Dict[str, Any] = {}
    narrative_plan: Optional[Dict[str, Any]] = None
    if snapshot is None:
        missing.extend(["task_context", "narrative_plan"])
    else:
        raw_task = dict(snapshot.get("task") or {})
        # Never pass raw user material into the Judge prompt.
        raw_task.pop("user_materials", None)
        task_projection = {
            "topic": raw_task.get("topic", ""),
            "audience": raw_task.get("audience") or "",
            "audience_knowledge": raw_task.get("audience_knowledge", "unknown"),
            "genre": version.genre or raw_task.get("genre") or "",
            "platform": raw_task.get("platform") or "",
            "language": raw_task.get("language") or version.language or "",
            "target_language": raw_task.get("language") or version.language or "",
            "format": version.format or "",
            "user_requirements": raw_task.get("user_requirements", ""),
            "plan_revision": formal_input.plan_revision,
        }
        audience_profile = {
            "description": task_projection.get("audience", ""),
            "prior_knowledge": task_projection.get("audience_knowledge", "unknown"),
        }
        narrative_plan = snapshot.get("plan")
        if narrative_plan is None:
            missing.append("narrative_plan")
        else:
            plan_version = narrative_plan.get("version")
            if plan_version != formal_input.plan_revision:
                raise FormalEvaluationError(
                    "PLAN_REVISION_MISMATCH",
                    f"session plan version {plan_version!r} does not match version plan_revision "
                    f"{formal_input.plan_revision}",
                )
        for field in ("topic", "genre", "language", "audience", "platform"):
            if not str(task_projection.get(field) or "").strip():
                missing.append(field)

    # Actual master ContentVersion text is required for cross-lingual review.
    master_version_id = ""
    master_content = ""
    master_language = ""
    if version.content_role == "target":
        master_version_id = str(formal_input.master_version_id or "")
        if not master_version_id:
            raise FormalEvaluationError(
                "MASTER_LINK_INVALID", "target version has no resolved master_version_id"
            )
        try:
            master = version_store.get_version(master_version_id).model_copy(deep=True)
        except VersioningError as exc:
            raise FormalEvaluationError(
                "MASTER_LINK_INVALID", f"master version not found: {master_version_id}"
            ) from exc
        if (
            master.content_version_id != master_version_id
            or master.content_role != "master"
            or master.task_id != version.task_id
            or master.evidence_pack_id != version.evidence_pack_id
            or master.plan_revision != version.plan_revision
        ):
            raise FormalEvaluationError(
                "MASTER_LINK_INVALID", "master version does not match task/pack/plan"
            )
        if not (master.content or "").strip():
            raise FormalEvaluationError("MASTER_CONTENT_MISSING", "master content is empty")
        master_content = master.content
        master_language = master.language or ""
    else:
        master_version_id = version.content_version_id
        master_content = version.content
        master_language = version.language or ""

    return _TrustedContext(
        version_snapshot=version,
        version_content=version.content,
        version_language=version.language or "",
        version_role=version.content_role,
        task_projection=task_projection,
        audience_profile=audience_profile,
        narrative_plan=narrative_plan,
        master_version_id=master_version_id,
        master_content=master_content,
        master_language=master_language,
        master_sha256=_sha256(master_content),
        missing_context=tuple(dict.fromkeys(missing)),
    )


def _trusted_summary(ctx: _TrustedContext) -> Dict[str, Any]:
    return {
        "complete": ctx.complete,
        "missing_context": list(ctx.missing_context),
        "task_context": ctx.task_projection,
        "audience_profile": ctx.audience_profile,
        "narrative_plan_present": ctx.narrative_plan is not None,
        "master_version_id": ctx.master_version_id,
        "master_language": ctx.master_language,
        "master_content_sha256": ctx.master_sha256,
        "master_content_chars": len(ctx.master_content),
        "content_language": ctx.version_language,
        "content_role": ctx.version_role,
    }


PART3_EVIDENCE_MAX_EXCERPT_CHARS = 500
PART3_EVIDENCE_TOTAL_CHARS = 4000


def build_part3_evidence_context(
    *,
    part1: FormalPart1Result,
    evidence_pack: Optional[EvidencePack],
) -> Dict[str, Any]:
    """Minimal, read-only Part 3 evidence context.

    Only facts that already passed Part 1 are exposed, together with their
    canonical evidence IDs and original excerpts. Evidence statements, source
    URIs/titles, task parameters and credentials are deliberately excluded.
    """
    context: Dict[str, Any] = {
        "available": False,
        "role": "part3_context_only_untrusted_data",
        "part1_authority": "PART1_OWNS_FACT_VERDICTS",
        "part2_status": "NOT_CONNECTED",
        "facts": [],
        "missing": [],
        "truncated": [],
        "limits": {
            "max_excerpt_chars": PART3_EVIDENCE_MAX_EXCERPT_CHARS,
            "max_total_chars": PART3_EVIDENCE_TOTAL_CHARS,
        },
    }
    if evidence_pack is None:
        context["missing"].append("evidence_pack")
        return context

    items = {item.evidence_id: item for item in evidence_pack.items}
    total = 0
    facts: List[Dict[str, Any]] = []
    passed_ids = set(part1.passed_claim_ids or [])
    for claim in part1.claims:
        claim_id = str(claim.get("claim_id", ""))
        if claim_id not in passed_ids:
            continue
        if claim.get("claim_gate_status") != "PASSED":
            continue
        if claim.get("semantic_support_status") != "SUPPORTED":
            continue
        if claim.get("original_span_status") != "ORIGINAL_SPAN_AVAILABLE":
            context["missing"].append(f"{claim_id}:original_span")
            continue
        # A retrieval candidate is not necessarily a supporting source.
        selected = (claim.get("semantic_support_detail") or {}).get("evidence_ids")
        candidates = set(claim.get("candidate_evidence_ids") or [])
        evidence_ids = []
        if (isinstance(selected, list) and selected
                and all(isinstance(e, str) and e in candidates and e in items for e in selected)):
            evidence_ids = list(dict.fromkeys(selected))
        if not evidence_ids:
            context["missing"].append(f"{claim_id}:evidence_ids")
            continue
        excerpts: List[Dict[str, Any]] = []
        for evidence_id in evidence_ids:
            item = items[evidence_id]
            for span in item.spans:
                text = str(span.text or "")
                if not text or span.source_id != item.source_id:
                    continue
                if len(text) > PART3_EVIDENCE_MAX_EXCERPT_CHARS:
                    text = text[:PART3_EVIDENCE_MAX_EXCERPT_CHARS]
                    context["truncated"].append(f"{claim_id}:{evidence_id}:{span.span_id}")
                if total + len(text) > PART3_EVIDENCE_TOTAL_CHARS:
                    context["truncated"].append(f"{claim_id}:{evidence_id}:total_budget")
                    break
                excerpts.append(
                    {
                        "evidence_id": evidence_id,
                        "source_id": span.source_id,
                        "span_id": span.span_id,
                        "text": text,
                    }
                )
                total += len(text)
            if total >= PART3_EVIDENCE_TOTAL_CHARS:
                break
        if not excerpts:
            context["missing"].append(f"{claim_id}:original_excerpts")
            continue
        facts.append(
            {
                "claim_id": claim_id,
                "claim_text": str(claim.get("claim_text", "")),
                "evidence_ids": evidence_ids,
                "original_excerpts": excerpts,
            }
        )
    context["facts"] = facts
    context["available"] = bool(facts)
    return context


def _part3_context(
    *,
    evaluation_id: str,
    formal_input: FormalEvaluationInput,
    trusted: _TrustedContext,
    part1: FormalPart1Result,
    rubric: Rubric,
    claims: Optional[List[Claim]] = None,
    evidence_pack: Optional[EvidencePack] = None,
) -> Dict[str, Any]:
    return {
        "evaluation_id": evaluation_id,
        "task_id": formal_input.task_id,
        "content_version_id": formal_input.content_version_id,
        "content_role": formal_input.content_role,
        "content_language": trusted.version_language,
        "content_sha256": formal_input.content_sha256,
        "rubric_version": rubric.rubric_version,
        "task_context": trusted.task_projection,
        "audience_profile": trusted.audience_profile,
        "narrative_plan": trusted.narrative_plan or {},
        "master_content": {
            "version_id": trusted.master_version_id,
            "language": trusted.master_language,
            "text": trusted.master_content,
        },
        "upstream_evaluation": {
            "part1_status": part1.status,
            "part2_status": "NOT_CONNECTED",
            "part2_results": [],
            "part1_summary": {
                "status": part1.status,
                "blocking_claim_ids": list(part1.blocking_claim_ids),
                "issues": list(part1.issues),
                "evidence_summary": dict(part1.evidence_summary),
                "semantic_judge": dict(part1.semantic_judge),
                "claim_outcomes": [
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": claim["claim_class"],
                        "claim_trace_status": claim["claim_trace_status"],
                        "semantic_support_status": claim["semantic_support_status"],
                        "original_span_status": claim["original_span_status"],
                    }
                    for claim in part1.claims
                ],
                "protected_fact_status": part1.protected_fact_status,
                "fact_preservation_summary": dict(part1.fact_preservation_summary),
            },
        },
        "evidence_context": build_part3_evidence_context(
            part1=part1, evidence_pack=evidence_pack
        ),
        "version": EVALUATION_INPUT_VERSION,
    }


def _part1_judge_meta(part1: FormalPart1Result, semantic_judge: Any) -> Dict[str, Any]:
    meta = dict(part1.semantic_judge or {})
    called = bool(meta.get("called", False))
    is_td = bool(
        meta.get("is_test_double", getattr(semantic_judge, "is_test_double", False))
    )
    raw_calls = meta.get("model_calls")
    if isinstance(raw_calls, int) and not isinstance(raw_calls, bool):
        calls = raw_calls
    else:
        calls = 1 if called else 0
    return {
        "phase": "part1_semantic_support",
        "called": called,
        "judge": str(
            meta.get("name") or getattr(semantic_judge, "name", "") or ""
        ),
        "model": str(meta.get("model") or getattr(semantic_judge, "model", "") or ""),
        "status": str(meta.get("status", "")),
        "is_test_double": is_td,
        "provider": str(meta.get("provider", "")),
        "profile": str(meta.get("profile", "")),
        "prompt_version": str(meta.get("prompt_version", "")),
        "model_calls": calls,
        "real_model_calls": calls if called and not is_td else 0,
        "mock_calls": calls if called and is_td else 0,
        "diagnostic_id": str(meta.get("diagnostic_id", "")),
        "error_code": str(meta.get("error_code", "")),
        "elapsed_seconds": meta.get("elapsed_seconds"),
        "prompt_chars": meta.get("prompt_chars"),
        "finish_reason": meta.get("finish_reason"),
        "usage_metadata": meta.get("usage_metadata"),
    }


def _judge_execution_meta(
    *,
    judge: Any,
    called: bool,
    reason: str = "",
    diagnostic_id: str = "",
) -> Dict[str, Any]:
    execution = getattr(judge, "last_execution", None) if called else None
    execution = dict(execution) if isinstance(execution, Mapping) else {}
    is_td = bool(getattr(judge, "is_test_double", False))
    raw_calls = execution.get("model_calls")
    if isinstance(raw_calls, int) and not isinstance(raw_calls, bool):
        calls = raw_calls
    else:
        calls = 1 if called else 0
    return {
        "phase": "part3_rubric_judge",
        "called": called,
        "judge_called": called,
        "judge": getattr(judge, "name", "") if judge is not None else "",
        "model": getattr(judge, "model", "") if judge is not None else "",
        "prompt_version": getattr(judge, "prompt_version", "") if judge is not None else "",
        "is_test_double": is_td,
        "provider": execution.get("provider", ""),
        "profile": execution.get("profile", ""),
        "model_calls": calls,
        "real_model_calls": calls if called and not is_td else 0,
        "mock_calls": calls if called and is_td else 0,
        "elapsed_seconds": execution.get("elapsed_seconds"),
        "prompt_chars": execution.get("prompt_chars"),
        "usage_metadata": execution.get("usage_metadata"),
        "finish_reason": execution.get("finish_reason"),
        "diagnostic_id": diagnostic_id or str(execution.get("diagnostic_id", "") or ""),
        "skill_sha256": execution.get("skill_sha256", ""),
        "skill_chars": execution.get("skill_chars"),
        "skill_files": list(execution.get("skill_files") or []),
        "rubric_version": execution.get("rubric_version", ""),
        "content_sha256": execution.get("content_sha256", ""),
        "reason": reason,
    }


def _combine_judge_execution(
    part1_judge: Mapping[str, Any],
    part3_judge: Mapping[str, Any],
    *,
    reason: str = "",
) -> Dict[str, Any]:
    p1 = dict(part1_judge)
    p3 = dict(part3_judge)
    calls1 = int(p1.get("model_calls", 0) or 0)
    calls3 = int(p3.get("model_calls", 0) or 0)
    real_calls = int(p1.get("real_model_calls", 0) or 0) + int(
        p3.get("real_model_calls", 0) or 0
    )
    mock_calls = int(p1.get("mock_calls", 0) or 0) + int(
        p3.get("mock_calls", 0) or 0
    )
    combined = {
        "judge_called": bool(p3.get("called", False)),
        "judge": str(p3.get("judge", "")),
        "model": str(p3.get("model", "")),
        "prompt_version": str(p3.get("prompt_version", "")),
        "is_test_double": bool(p3.get("is_test_double", False)),
        "provider": str(p3.get("provider", "") or p1.get("provider", "")),
        "profile": str(p3.get("profile", "") or p1.get("profile", "")),
        # Total judge invocations across Part 1 + Part 3.
        "model_calls": calls1 + calls3,
        "part1_model_calls": calls1,
        "part3_model_calls": calls3,
        "real_model_calls": real_calls,
        "mock_calls": mock_calls,
        "elapsed_seconds": p3.get("elapsed_seconds"),
        "prompt_chars": p3.get("prompt_chars"),
        "usage_metadata": p3.get("usage_metadata"),
        "finish_reason": p3.get("finish_reason"),
        "diagnostic_id": str(
            p3.get("diagnostic_id", "") or p1.get("diagnostic_id", "") or ""
        ),
        "skill_sha256": p3.get("skill_sha256", ""),
        "skill_chars": p3.get("skill_chars"),
        "skill_files": list(p3.get("skill_files") or []),
        "rubric_version": p3.get("rubric_version", ""),
        "content_sha256": p3.get("content_sha256", ""),
        "reason": reason,
        "part1_judge": p1,
        "part3_judge": p3,
    }
    return combined


def _verify_trusted_context_unchanged(
    *,
    formal_input: FormalEvaluationInput,
    trusted: _TrustedContext,
    version_store: ContentVersionStore,
    session_store: Any,
    judge_execution: Optional[Mapping[str, Any]] = None,
) -> None:
    """Re-check version, master and Plan snapshot consistency (fail-closed)."""

    def _fail(code: str, reason: str) -> None:
        error = FormalEvaluationError(code, reason)
        if judge_execution is not None:
            error.judge_execution = dict(judge_execution)  # type: ignore[attr-defined]
            diag = str(judge_execution.get("diagnostic_id", "") or "")
            if diag:
                error.diagnostic_id = diag
        raise error

    try:
        latest = version_store.get_version(
            formal_input.content_version_id
        ).model_copy(deep=True)
    except VersioningError as exc:
        _fail(
            "CONTENT_CHANGED_DURING_EVALUATION",
            f"content version disappeared during evaluation: {exc}",
        )
        return
    if (
        latest.content_version_id != formal_input.content_version_id
        or latest.content_role != formal_input.content_role
        or _sha256(latest.content) != formal_input.content_sha256
    ):
        _fail(
            "CONTENT_CHANGED_DURING_EVALUATION",
            "content version changed during evaluation",
        )
    if latest.plan_revision != formal_input.plan_revision:
        _fail(
            "PLAN_CHANGED_DURING_EVALUATION",
            "content version plan_revision changed during evaluation",
        )
    if not same_version_snapshot(latest, trusted.version_snapshot):
        _fail(
            "CONTENT_CHANGED_DURING_EVALUATION",
            "content version fields changed during evaluation",
        )
    if trusted.version_role == "target":
        try:
            master_latest = version_store.get_version(
                trusted.master_version_id
            ).model_copy(deep=True)
        except VersioningError as exc:
            _fail(
                "MASTER_CHANGED_DURING_EVALUATION",
                f"master version disappeared during evaluation: {exc}",
            )
            return
        if (
            master_latest.content_version_id != trusted.master_version_id
            or master_latest.content_role != "master"
            or master_latest.task_id != formal_input.task_id
            or master_latest.evidence_pack_id != formal_input.evidence_pack_id
            or master_latest.plan_revision != formal_input.plan_revision
            or _sha256(master_latest.content) != trusted.master_sha256
        ):
            _fail(
                "MASTER_CHANGED_DURING_EVALUATION",
                "master content changed during target evaluation",
            )
    if trusted.narrative_plan is not None:
        snap_after = _session_snapshot(session_store, formal_input.task_id)
        plan_after = snap_after.get("plan") if snap_after is not None else None
        if plan_after != trusted.narrative_plan:
            _fail(
                "PLAN_CHANGED_DURING_EVALUATION",
                "narrative plan changed during evaluation",
            )
        if (
            isinstance(plan_after, Mapping)
            and plan_after.get("version") != formal_input.plan_revision
        ):
            _fail(
                "PLAN_CHANGED_DURING_EVALUATION",
                "narrative plan version no longer matches content plan_revision",
            )


def _audit_metadata(
    *,
    formal_input: FormalEvaluationInput,
    rubric: Rubric,
    evaluator: str,
    evaluator_type: str,
    part1_status: str,
    master_version_id: str,
    judge_exec: Mapping[str, Any],
    step_audit: Mapping[str, Any],
) -> EvaluationAuditMetadata:
    if judge_exec.get("is_test_double"):
        evaluator_type = "test_double_judge"
    return EvaluationAuditMetadata(
        evaluator=evaluator,
        evaluator_type=evaluator_type,
        rubric_version=rubric.rubric_version,
        prompt_version=str(judge_exec.get("prompt_version", "")),
        task_context_version=EVALUATION_INPUT_VERSION,
        part1_status=part1_status,
        created_at=datetime.now(timezone.utc),
        plan_revision=formal_input.plan_revision,
        evidence_pack_id=formal_input.evidence_pack_id,
        content_sha256=formal_input.content_sha256,
        master_version_id=master_version_id,
        model_provider=str(judge_exec.get("provider", "")),
        model_profile=str(judge_exec.get("profile", "")),
        model_calls=int(judge_exec.get("model_calls", 0) or 0),
        diagnostic_id=str(judge_exec.get("diagnostic_id", "")),
        step_audit_verdict=str(step_audit.get("verdict", "")),
    )


def evaluate_formal_content_version(
    *,
    formal_input: FormalEvaluationInput,
    claims: List[Claim],
    evidence_pack: EvidencePack,
    version_store: ContentVersionStore,
    session_store: Any = None,
    evaluation_id: str,
    semantic_judge: Optional[Part1SemanticJudge] = None,
    judge: Any = None,
    rubric: Optional[Rubric] = None,
    protected_fact_claims: Optional[Sequence[Mapping[str, Any]]] = None,
    after_part1: Optional[Callable[[FormalPart1Result], None]] = None,
) -> FormalEvaluationOutcome:
    """Run formal Part 1 then (only if PASS) Part 3 under the trusted context.

    ``after_part1`` runs between the Part 1 gate and the Part 3 judge call.
    A caller-supplied fact review that raises keeps Part 3 at zero calls and
    fails the whole evaluation closed.
    """
    rubric = rubric or load_rubric()
    trusted = _prepare_trusted_context(
        formal_input=formal_input, version_store=version_store, session_store=session_store
    )
    pack_items = [item.model_dump(mode="json") for item in evidence_pack.items]

    part1 = evaluate_formal_part1(
        formal_input,
        content=trusted.version_content,
        semantic_judge=semantic_judge,
        evidence_pack_items=pack_items,
        protected_fact_claims=protected_fact_claims,
    )
    part1_judge = _part1_judge_meta(part1, semantic_judge)
    trusted_summary = _trusted_summary(trusted)

    def _verify_final(
        judge_execution: Mapping[str, Any],
        step_audit: Optional[Mapping[str, Any]] = None,
    ) -> None:
        try:
            _verify_trusted_context_unchanged(
                formal_input=formal_input,
                trusted=trusted,
                version_store=version_store,
                session_store=session_store,
                judge_execution=judge_execution,
            )
        except FormalEvaluationError as exc:
            if step_audit is not None and exc.step_audit is None:
                exc.step_audit = dict(step_audit)  # type: ignore[assignment]
            raise

    def _assert_runtime_valid(
        final: EvaluationResult,
        judge_execution: Mapping[str, Any],
        step_audit: Optional[Mapping[str, Any]] = None,
    ) -> None:
        errors = validate_runtime_evaluation(final, trusted.version_content)
        if errors:
            error = FormalEvaluationError(
                "RUNTIME_EVALUATION_INVALID",
                "; ".join(errors),
                step_audit=dict(step_audit) if step_audit is not None else None,
            )
            error.judge_execution = dict(judge_execution)  # type: ignore[attr-defined]
            raise error

    # After the Part 1 model call (whether it ran or was skipped), re-check
    # that version/master/Plan snapshots are still the evaluated ones. Blocked
    # outcomes must not be bound to a changed context either.
    _verify_final(
        _combine_judge_execution(
            part1_judge,
            _judge_execution_meta(
                judge=judge, called=False, reason="context_recheck_after_part1"
            ),
            reason="context_recheck_after_part1",
        )
    )

    # ------------------------------------------------------------------ #
    # Part 1 gate blocked -> no Part 3 judge call, return structured gate
    # ------------------------------------------------------------------ #
    if part1.status != PART1_PASS:
        gate_ctx = _part3_context(
            evaluation_id=evaluation_id,
            formal_input=formal_input,
            trusted=trusted,
            part1=part1,
            rubric=rubric,
            claims=claims,
            evidence_pack=evidence_pack,
        )
        p3_result, step_audit = evaluate_part3_with_audit(
            formal_input.content_version_id,
            trusted.version_content,
            gate_ctx,
            None,
            rubric=rubric,
            part1_status=part1.status,
            evaluation_id=evaluation_id,
            task_id=formal_input.task_id,
        )
        judge_exec = _combine_judge_execution(
            part1_judge,
            _judge_execution_meta(
                judge=None, called=False, reason="part1_not_pass"
            ),
            reason="part1_not_pass",
        )
        issues = list(part1.issues)
        if not issues:
            issues.append("Part 1 gate did not pass")
        audit = _audit_metadata(
            formal_input=formal_input,
            rubric=rubric,
            evaluator="formal_part1_gate",
            evaluator_type="deterministic_gate",
            part1_status=part1.status,
            master_version_id=trusted.master_version_id,
            judge_exec=judge_exec,
            step_audit=step_audit,
        )
        final = EvaluationResult(
            evaluation_id=evaluation_id,
            content_version_id=formal_input.content_version_id,
            part="evaluation",
            status=STATUS_RETURN_TO_PART1,
            issues=issues,
            scores={},
            task_id=formal_input.task_id,
            rubric_version=rubric.rubric_version,
            claim_traces=part1.to_claim_traces(),
            dimensions=[],
            priority_issues=[],
            revision_suggestions=[],
            overall_score=None,
            return_to_part1=True,
            real_audience_evaluation="NOT_EVALUATED",
            human_review="PENDING",
            plan_revision=formal_input.plan_revision,
            evidence_pack_id=formal_input.evidence_pack_id,
            content_sha256=formal_input.content_sha256,
            master_version_id=trusted.master_version_id,
            audit=audit,
        )
        _verify_final(judge_exec, step_audit)
        _assert_runtime_valid(final, judge_exec, step_audit)
        return FormalEvaluationOutcome(
            result=final,
            part1=part1,
            step_audit=step_audit,
            judge_execution=judge_exec,
            trusted_context=trusted_summary,
            evaluation_input=formal_input,
        )

    # ------------------------------------------------------------------ #
    # Part 1 passed. Trusted context completeness (Skill E00 preflight)
    # ------------------------------------------------------------------ #
    if after_part1 is not None:
        # Caller-owned fact review runs before any Part 3 work. A failure
        # must leave the Part 3 judge call count at zero.
        after_part1(part1)
    if not trusted.complete:
        audit_ctx = {
            "evaluation_id": evaluation_id,
            "content_version_id": formal_input.content_version_id,
            "task_id": formal_input.task_id,
            "part1_status": part1.status,
            "judge": getattr(judge, "name", "none"),
        }
        step = StepAudit(sa.PIPELINE_EVALUATION, context=audit_ctx)
        step.blocked(
            "E00",
            "insufficient_context: " + ", ".join(trusted.missing_context),
            missing_context=list(trusted.missing_context),
            part1_status=part1.status,
        )
        step_audit = step.finish()
        judge_exec = _combine_judge_execution(
            part1_judge,
            _judge_execution_meta(
                judge=judge, called=False, reason="insufficient_context"
            ),
            reason="insufficient_context",
        )
        issues = [f"missing trusted evaluation context: {', '.join(trusted.missing_context)}"]
        audit = _audit_metadata(
            formal_input=formal_input,
            rubric=rubric,
            evaluator=getattr(judge, "name", "none") if judge is not None else "none",
            evaluator_type="judge" if judge is not None else "unconfigured",
            part1_status=part1.status,
            master_version_id=trusted.master_version_id,
            judge_exec=judge_exec,
            step_audit=step_audit,
        )
        final = EvaluationResult(
            evaluation_id=evaluation_id,
            content_version_id=formal_input.content_version_id,
            part="evaluation",
            status=STATUS_INSUFFICIENT_CONTEXT,
            issues=issues,
            scores={},
            task_id=formal_input.task_id,
            rubric_version=rubric.rubric_version,
            claim_traces=part1.to_claim_traces(),
            dimensions=[],
            priority_issues=[],
            revision_suggestions=[],
            overall_score=None,
            return_to_part1=False,
            real_audience_evaluation="NOT_EVALUATED",
            human_review="PENDING",
            plan_revision=formal_input.plan_revision,
            evidence_pack_id=formal_input.evidence_pack_id,
            content_sha256=formal_input.content_sha256,
            master_version_id=trusted.master_version_id,
            audit=audit,
        )
        _verify_final(judge_exec, step_audit)
        _assert_runtime_valid(final, judge_exec, step_audit)
        return FormalEvaluationOutcome(
            result=final,
            part1=part1,
            step_audit=step_audit,
            judge_execution=judge_exec,
            trusted_context=trusted_summary,
            evaluation_input=formal_input,
        )

    context = _part3_context(
        evaluation_id=evaluation_id,
        formal_input=formal_input,
        trusted=trusted,
        part1=part1,
        rubric=rubric,
        claims=claims,
        evidence_pack=evidence_pack,
    )

    # No configured judge: deterministic contract path, never fabricate scores.
    if judge is None:
        p3_result, step_audit = evaluate_part3_with_audit(
            formal_input.content_version_id,
            trusted.version_content,
            context,
            None,
            rubric=rubric,
            part1_status=part1.status,
            evaluation_id=evaluation_id,
            task_id=formal_input.task_id,
        )
        judge_exec = _combine_judge_execution(
            part1_judge,
            _judge_execution_meta(
                judge=None, called=False, reason="judge_unconfigured"
            ),
            reason="judge_unconfigured",
        )
        audit = _audit_metadata(
            formal_input=formal_input,
            rubric=rubric,
            evaluator="none",
            evaluator_type="unconfigured",
            part1_status=part1.status,
            master_version_id=trusted.master_version_id,
            judge_exec=judge_exec,
            step_audit=step_audit,
        )
        final = p3_result.model_copy(
            update={
                "evaluation_id": evaluation_id,
                "part": "evaluation",
                "task_id": formal_input.task_id,
                "issues": list(p3_result.issues),
                "scores": dict(p3_result.scores),
                "claim_traces": part1.to_claim_traces(),
                "overall_score": None,
                "return_to_part1": bool(p3_result.return_to_part1),
                "part2_status": "NOT_CONNECTED",
                "limitations": list(p3_result.limitations or []),
                "human_review": "PENDING",
                "plan_revision": formal_input.plan_revision,
                "evidence_pack_id": formal_input.evidence_pack_id,
                "content_sha256": formal_input.content_sha256,
                "master_version_id": trusted.master_version_id,
                "audit": audit,
            }
        )
        _verify_final(judge_exec, step_audit)
        _assert_runtime_valid(final, judge_exec, step_audit)
        return FormalEvaluationOutcome(
            result=final,
            part1=part1,
            step_audit=step_audit,
            judge_execution=judge_exec,
            trusted_context=trusted_summary,
            evaluation_input=formal_input,
        )

    # ------------------------------------------------------------------ #
    # Real/mock judge path
    # ------------------------------------------------------------------ #
    try:
        p3_result, step_audit = evaluate_part3_with_audit(
            formal_input.content_version_id,
            trusted.version_content,
            context,
            judge,
            rubric=rubric,
            part1_status=part1.status,
            evaluation_id=evaluation_id,
            task_id=formal_input.task_id,
        )
    except Part3Error as exc:
        step_audit = getattr(exc, "step_audit", None)
        if isinstance(exc, EvaluationJudgeError):
            code = {
                "MODEL_UNAVAILABLE": "MODEL_UNAVAILABLE",
                "MODEL_EXECUTION_FAILED": "EVALUATION_MODEL_FAILED",
                "JUDGE_OUTPUT_INVALID": "EVALUATION_OUTPUT_INVALID",
            }.get(exc.code, exc.code)
            diagnostic_id = exc.diagnostic_id or ""
            reason = exc.reason
        else:
            code = "EVALUATION_OUTPUT_INVALID"
            diagnostic_id = ""
            reason = str(exc)
        p3_meta = _judge_execution_meta(
            judge=judge,
            called=True,
            reason="judge_failed",
            diagnostic_id=diagnostic_id,
        )
        combined = _combine_judge_execution(
            part1_judge, p3_meta, reason="judge_failed"
        )
        error = FormalEvaluationError(
            code, reason, step_audit=step_audit, diagnostic_id=diagnostic_id
        )
        error.judge_execution = combined  # type: ignore[attr-defined]
        raise error from exc

    # Post-evaluation consistency checks: never accept a stale result.
    judge_exec = _combine_judge_execution(
        part1_judge,
        _judge_execution_meta(judge=judge, called=True),
        reason="",
    )
    _verify_final(judge_exec, step_audit)
    audit = _audit_metadata(
        formal_input=formal_input,
        rubric=rubric,
        evaluator=getattr(judge, "name", "judge"),
        evaluator_type="judge",
        part1_status=part1.status,
        master_version_id=trusted.master_version_id,
        judge_exec=judge_exec,
        step_audit=step_audit,
    )
    final = p3_result.model_copy(
        update={
            "evaluation_id": evaluation_id,
            "part": "evaluation",
            "task_id": formal_input.task_id,
            "issues": list(p3_result.issues),
            "scores": dict(p3_result.scores),
            "claim_traces": part1.to_claim_traces(),
            "overall_score": None,
            "return_to_part1": bool(p3_result.return_to_part1),
            "human_review": "PENDING",
            "plan_revision": formal_input.plan_revision,
            "evidence_pack_id": formal_input.evidence_pack_id,
            "content_sha256": formal_input.content_sha256,
            "master_version_id": trusted.master_version_id,
            "audit": audit,
        }
    )
    _assert_runtime_valid(final, judge_exec, step_audit)
    return FormalEvaluationOutcome(
        result=final,
        part1=part1,
        step_audit=step_audit,
        judge_execution=judge_exec,
        trusted_context=trusted_summary,
        evaluation_input=formal_input,
    )
