"""S1-4A formal directed revision closure (Generation Skill -> new version -> re-evaluation).

Reuses ContentVersionStore.create_revision, the trusted formal Evaluation
pipeline (S1-3) and the existing generation model factory/Skill/JSON Mode.
No Fact Lock, Gate C, human approval or publishing is implemented here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import re
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import uuid4

from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore, ClaimStoreError
from api.fact_safety import _fingerprint
from api.revision_fact_binding import (
    build_candidate_rows,
    build_guard_anchors,
    build_guard_base,
    project_guard_part,
    project_guard_plan,
    project_guard_post,
    revision_required_fragments,
)
from api.revision_fact_guard import (
    FactReviewRequired,
    check_base,
    check_candidate,
    check_result,
    checked_actions,
)
from api.source_text_index import revision_tag_lines
from api.evaluation_part3 import validate_runtime_evaluation
from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore
from api.evidence_store import EvidencePackStore
from api.formal_claim_association import (
    FormalClaimAssociationError,
    resolve_formal_evaluation_context,
)
from api.fact_lock import FactLock, FactLockError, FactLockStore
from api.evidence_store import EvidenceStoreError as ParentEvidenceError
from api.fact_lock_binding import (
    require_parent_pack,
    build_fact_lock,
    verify_parent_lock,
)
from api.formal_evaluation import (
    FormalEvaluationError,
    evaluate_formal_content_version,
)
from api.revision_input import (
    FormalRevisionInput,
    RevisionInputError,
    build_formal_revision_input,
)
from api.revision_plan import (
    RevisionPlan,
    RevisionPlanError,
    build_execution_view,
    compile_revision_plan,
    dimension_problems,
)
from api.revision_store import RevisionRecordStore, RevisionStoreError
from api.schemas import Claim, ContentVersion, EvaluationResult
from api.versioning import ContentVersionStore, VersioningError, same_version_snapshot
from api.workflow import FORMAL_COMMIT_LOCK
from tools.generation_support import GenerationSupportError, load_transcreation_skills
from tools.revision_gen import (
    REVISION_DIAGNOSTIC_STORE,
    RevisionDraft,
    RevisionGenerationError,
    _evidence_projection,
    build_revision_prompt,
    generate_revision,
)

DEFAULT_MAX_REVISION_ITERATIONS = 1
MAX_REVISION_ITERATIONS = 3

REVISION_COMPLETED = "REVISION_COMPLETED"
REVISION_PART1_BLOCKED = "REVISION_PART1_BLOCKED"
REVISION_MAX_ITERATIONS_REACHED = "REVISION_MAX_ITERATIONS_REACHED"
REVISION_INCONCLUSIVE = "REVISION_INCONCLUSIVE"
REVISION_FAILED = "REVISION_FAILED"
ALLOWED_REVISION_STATUSES = frozenset(
    {
        REVISION_COMPLETED,
        REVISION_PART1_BLOCKED,
        REVISION_MAX_ITERATIONS_REACHED,
        REVISION_INCONCLUSIVE,
    }
)
FORBIDDEN_STATUSES = frozenset({"APPROVED", "PUBLISHED"})
CANONICAL_DIMENSIONS = (
    "cross_cultural_comprehensibility",
    "cultural_expression_quality",
    "audience_fit",
    "narrative_engagement_potential",
    "genre_platform_fit",
    "naturalness_non_sloganeering",
)


class FormalRevisionError(RuntimeError):
    """Fail-closed formal revision error with audit context."""

    def __init__(
        self,
        code: str,
        reason: str,
        *,
        diagnostic_id: str = "",
        revision_id: str = "",
        revision_record: Optional[Dict[str, Any]] = None,
        detail: Optional[Dict[str, Any]] = None,
    ):
        self.code = code
        self.reason = reason
        self.diagnostic_id = diagnostic_id
        self.revision_id = revision_id
        self.revision_record = revision_record
        self.detail = detail or {}
        super().__init__(reason)


@dataclass
class FormalRevisionOutcome:
    revision_id: str
    status: str
    task_id: str
    base_version_id: str
    new_version_id: str
    source_evaluation_id: str
    new_evaluation: EvaluationResult
    comparison: Dict[str, Any]
    revision_plan: Dict[str, Any]
    generator_execution: Dict[str, Any]
    revision_record: Dict[str, Any]
    iterations: List[Dict[str, Any]] = field(default_factory=list)
    # S1-5B: snapshot of the child fact lock (None when the revision did not
    # pass Part 1, or when no lock store was supplied).
    fact_lock: Optional[Dict[str, Any]] = None


def _sha(text: str) -> str:
    return sha256((text or "").encode("utf-8")).hexdigest()


def _extract_claims(extractor: Any, text: str) -> List[Claim]:
    try:
        claims = list(extractor.extract(text))
    except Exception as exc:  # noqa: BLE001
        raise RevisionInputError("CLAIM_EXTRACTION_FAILED", "claim extraction failed") from exc
    if not claims:
        raise RevisionInputError("CLAIM_EXTRACTION_EMPTY", "no claims extracted from revision")
    seen = {c.claim_id for c in claims}
    for _, _, _, line in revision_tag_lines(text):
        cid = "clm_" + _fingerprint(line)
        if cid not in seen:
            claims.append(Claim(claim_id=cid, text=line, evidence_ids=[]))
            seen.add(cid)
    # Markdown and sentence splitting can also hide a hashtag-only fragment.
    # Never let such a fragment disappear between extraction and Part 1.
    tags = re.compile(r"[＃#]\w+")
    submitted = {tag for claim in claims for tag in tags.findall(claim.text)}
    if set(tags.findall(text)) - submitted:
        raise RevisionInputError("UNSUPPORTED_NEW_FACT", "uncovered hashtag in revised content")
    return claims


def _prepare_fact_review(
    revision_input: FormalRevisionInput,
    plan: RevisionPlan,
    execution_view: Mapping[str, Any],
):
    """Verify the saved base, the plan scope and the executable action slot.

    The base projection and the canonical anchors are rebuilt from the
    canonical stores. They are never copied back from the plan under review,
    and the generator's self-reported support status is never trusted.

    An action form the guard does not know is refused here, so an unsupported
    revision request keeps the original version and creates no empty revision.
    """
    base = build_guard_base(revision_input)
    plan_projection = project_guard_plan(revision_input, plan)
    anchors = build_guard_anchors(revision_input)
    check_base(base, plan_projection, anchors)
    checked_json = checked_actions(base, plan_projection, anchors, execution_view)
    if json.loads(checked_json) != execution_view["actions"]:
        raise FactReviewRequired("UNTRUSTED_ACTION_FIELD")
    return base, plan_projection, anchors


def _problem_count(evaluation: EvaluationResult, dim_id: str) -> int:
    return len(dimension_problems(evaluation, dim_id))


def build_revision_comparison(
    *,
    base_version: ContentVersion,
    new_version: ContentVersion,
    base_evaluation: EvaluationResult,
    new_evaluation: EvaluationResult,
    base_part1: Mapping[str, Any],
    new_part1: Mapping[str, Any],
    plan: RevisionPlan,
) -> Dict[str, Any]:
    """Independent before/after comparison; no aggregate score or pass threshold."""
    dims_before = {d.dimension_id: d for d in base_evaluation.dimensions}
    dims_after = {d.dimension_id: d for d in new_evaluation.dimensions}
    dimensions = []
    for dim_id in CANONICAL_DIMENSIONS:
        before = dims_before.get(dim_id)
        after = dims_after.get(dim_id)
        before_score = before.score if before is not None else None
        after_score = after.score if after is not None else None
        dimensions.append(
            {
                "dimension_id": dim_id,
                "before_score": before_score,
                "after_score": after_score,
                "delta": (
                    after_score - before_score
                    if before_score is not None and after_score is not None
                    else None
                ),
                "before_problem_count": _problem_count(base_evaluation, dim_id),
                "after_problem_count": (
                    _problem_count(new_evaluation, dim_id)
                    if after is not None
                    else None
                ),
                "problems_before": list(before.problems) if before is not None else [],
                "problems_after": list(after.problems) if after is not None else [],
                "after_available": after is not None,
            }
        )
    part1_blocked = (
        new_evaluation.status == "RETURN_TO_PART1" or bool(new_evaluation.return_to_part1)
    )
    target_resolution = []
    for target in plan.targets:
        after = dims_after.get(target.dimension_id)
        if part1_blocked:
            status = "NOT_EVALUATED_PART1_BLOCKED"
            after_count = None
        elif after is None:
            status = "NOT_EVALUATED"
            after_count = None
        else:
            after_count = _problem_count(new_evaluation, target.dimension_id)
            if after_count == 0:
                status = "NO_ISSUES_REPORTED_AFTER"
            elif after_count < target.before_problem_count:
                status = "FEWER_ISSUES_REPORTED_AFTER"
            elif after_count == target.before_problem_count:
                status = "ISSUES_REMAIN_REPORTED"
            else:
                status = "MORE_ISSUES_REPORTED"
        target_resolution.append(
            {
                "target_id": target.target_id,
                "dimension_id": target.dimension_id,
                "priority": target.priority,
                "before_problem_count": target.before_problem_count,
                "after_problem_count": after_count,
                "status": status,
                "resolution_status": "UNKNOWN_WITHOUT_INDEPENDENT_CHECK",
                "resolution_verified": False,
                "problems_after": list(after.problems) if after is not None else [],
            }
        )

    base_claim_ids = list(base_version.claim_ids)
    new_claim_ids = list(new_version.claim_ids)
    base_set, new_set = set(base_claim_ids), set(new_claim_ids)
    base_evidence_ids = sorted(
        {
            str(e)
            for row in (base_version.evidence_map or [])
            for e in (row.get("evidence_ids") or [])
        }
    )
    new_evidence_ids = sorted(
        {
            str(e)
            for row in (new_version.evidence_map or [])
            for e in (row.get("evidence_ids") or [])
        }
    )
    fact_changes = {
        "base_claim_ids": base_claim_ids,
        "new_claim_ids": new_claim_ids,
        "retained_identical_claim_ids": sorted(base_set & new_set),
        "added_claim_ids": sorted(new_set - base_set),
        "removed_claim_ids": sorted(base_set - new_set),
        "base_part1_status": base_part1.get("status", ""),
        "new_part1_status": new_part1.get("status", ""),
        "base_blocking_claim_ids": list(base_part1.get("blocking_claim_ids") or []),
        "new_blocking_claim_ids": list(new_part1.get("blocking_claim_ids") or []),
        "base_claim_count": len(base_claim_ids),
        "new_claim_count": len(new_claim_ids),
        "base_evidence_ids": base_evidence_ids,
        "new_evidence_ids": new_evidence_ids,
        "old_claim_verdicts_copied": False,
        "claims_re_extracted": True,
        "evidence_map_reassociated": True,
        "base_content_sha256": _sha(base_version.content),
        "new_content_sha256": _sha(new_version.content),
        "protected_fact_status": str(new_part1.get("protected_fact_status", "")),
        "fact_preservation_summary": dict(new_part1.get("fact_preservation_summary") or {}),
        "protected_fact_checks": list(new_part1.get("protected_fact_checks") or []),
    }
    return {
        "before_evaluation_id": base_evaluation.evaluation_id,
        "after_evaluation_id": new_evaluation.evaluation_id,
        "before_status": base_evaluation.status,
        "after_status": new_evaluation.status,
        "before_overall_score": None,
        "after_overall_score": None,
        "dimensions": dimensions,
        "target_resolution": target_resolution,
        "fact_changes": fact_changes,
        "part1_blocked": part1_blocked,
        "human_review": "PENDING",
        "aggregate_score_defined": False,
        "approval_or_threshold_defined": False,
    }


def _validate_max_iterations(max_iterations: Any) -> int:
    if isinstance(max_iterations, bool) or not isinstance(max_iterations, int):
        raise FormalRevisionError("INVALID_MAX_ITERATIONS", "max_iterations must be an integer")
    if max_iterations < 1:
        raise FormalRevisionError("INVALID_MAX_ITERATIONS", "max_iterations must be >= 1")
    if max_iterations > MAX_REVISION_ITERATIONS:
        raise FormalRevisionError(
            "MAX_ITERATIONS_EXCEEDED",
            f"max_iterations exceeds hard cap {MAX_REVISION_ITERATIONS}",
        )
    return max_iterations


def _snapshot_plan_matches(snapshot: Mapping[str, Any], revision_input: FormalRevisionInput) -> bool:
    plan = snapshot.get("plan")
    if not isinstance(plan, Mapping):
        return False
    if plan != revision_input.narrative_plan:
        return False
    task = snapshot.get("task") or {}
    for key in ("audience", "language", "platform", "genre", "user_requirements"):
        if str(task.get(key) or "") != str(revision_input.task_context.get(key) or ""):
            return False
    ground = snapshot.get("ground") or {}
    if ground.get("evidence_pack_id") != revision_input.evidence_pack_id:
        return False
    return True


def _assert_revision_snapshot_intact(
    revision_input: FormalRevisionInput,
    *,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    evaluation_result_store: EvaluationResultStore,
    evaluation_audit_store: EvaluationAuditStore,
    session_store: Any,
) -> None:
    """Re-verify original version/master/Plan/EvidencePack/source evaluation."""
    def fail(code: str, reason: str) -> None:
        raise FormalRevisionError(code, reason)

    try:
        current = version_store.get_version(revision_input.base_version_id).model_copy(deep=True)
    except VersioningError as exc:
        fail("CONTENT_CHANGED_DURING_REVISION", f"base content version disappeared: {exc}")
        return
    if (
        current.task_id != revision_input.task_id
        or current.content_role != "target"
        or _sha(current.content) != revision_input.base_content_sha256
        or current.master_ref != revision_input.master_version_id
        or current.plan_revision != revision_input.plan_revision
        or current.evidence_pack_id != revision_input.evidence_pack_id
        or list(current.claim_ids) != [c.claim_id for c in revision_input.claims]
    ):
        fail("CONTENT_CHANGED_DURING_REVISION", "base content version changed during revision")

    try:
        master = version_store.get_version(revision_input.master_version_id).model_copy(deep=True)
    except VersioningError as exc:
        fail("MASTER_CHANGED_DURING_REVISION", f"master version disappeared: {exc}")
        return
    if (
        master.content_role != "master"
        or master.task_id != revision_input.task_id
        or _sha(master.content) != revision_input.master_content_sha256
        or master.plan_revision != revision_input.plan_revision
        or master.evidence_pack_id != revision_input.evidence_pack_id
    ):
        fail("MASTER_CHANGED_DURING_REVISION", "master content changed during revision")

    try:
        claim_snapshots = claim_store.get_many(
            revision_input.evidence_pack_id, [c.claim_id for c in revision_input.claims]
        )
    except ClaimStoreError as exc:
        fail("CLAIM_SNAPSHOT_CHANGED_DURING_REVISION", str(exc))
        return
    if [
        {"claim_id": c.claim_id, "text": c.text, "evidence_ids": list(c.evidence_ids)}
        for c in claim_snapshots
    ] != [
        {"claim_id": c.claim_id, "text": c.text, "evidence_ids": list(c.evidence_ids)}
        for c in revision_input.claims
    ]:
        fail("CLAIM_SNAPSHOT_CHANGED_DURING_REVISION", "formal Claim snapshot changed")

    try:
        pack_now = evidence_pack_store.get(revision_input.evidence_pack_id)
    except Exception as exc:  # noqa: BLE001 - store errors fail closed
        fail("EVIDENCE_PACK_CHANGED_DURING_REVISION", f"EvidencePack unavailable: {exc}")
        return
    if pack_now.model_dump(mode="json") != revision_input.evidence_pack.model_dump(mode="json"):
        fail("EVIDENCE_PACK_CHANGED_DURING_REVISION", "canonical EvidencePack changed")

    source_eval = evaluation_result_store.get(revision_input.evaluation_id)
    if source_eval is None or source_eval != revision_input.evaluation:
        fail(
            "SOURCE_EVALUATION_CHANGED_DURING_REVISION",
            "source EvaluationResult snapshot changed",
        )
    source_audit = evaluation_audit_store.get(revision_input.evaluation_id)
    if source_audit != revision_input.evaluation_audit:
        fail(
            "SOURCE_EVALUATION_AUDIT_CHANGED_DURING_REVISION",
            "source EvaluationAuditStore snapshot changed",
        )

    try:
        exists = bool(session_store is not None and session_store.exists(revision_input.task_id))
    except Exception:
        exists = False
    if not exists:
        fail("PLAN_CHANGED_DURING_REVISION", "story session disappeared during revision")
        return
    lock = getattr(session_store, "lock", None)
    try:
        if lock is not None:
            with lock:
                snapshot = session_store.snapshot(revision_input.task_id)
        else:
            snapshot = session_store.snapshot(revision_input.task_id)
    except Exception as exc:  # noqa: BLE001
        fail("PLAN_CHANGED_DURING_REVISION", f"session snapshot unavailable: {exc}")
        return
    if not _snapshot_plan_matches(snapshot, revision_input):
        fail("PLAN_CHANGED_DURING_REVISION", "NarrativePlan or confirmed task snapshot changed")



def run_formal_revision(
    *,
    base_version_id: str,
    evaluation_id: str,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    evaluation_result_store: EvaluationResultStore,
    evaluation_audit_store: EvaluationAuditStore,
    session_store: Any,
    revision_store: RevisionRecordStore,
    generator: Any,
    semantic_judge: Any = None,
    content_judge: Any = None,
    claim_extractor: Any = None,
    rubric: Any = None,
    max_iterations: int = DEFAULT_MAX_REVISION_ITERATIONS,
    diagnostic_store: Any = None,
    task_id: str = "",
    expected_content_sha256: str = "",
    # S1-5B: the formal entry always supplies the shared lock store, so every
    # revision round must resolve its exact parent lock before generating.
    fact_lock_store: Optional[FactLockStore] = None,
    # The application requests untagged copy. Existing low-level replay clients
    # can still exercise tag association and the Part 1 semantic checks.
    require_untagged: bool = False,
    before_evaluation_write: Optional[Callable[[str], None]] = None,
) -> FormalRevisionOutcome:
    max_iterations = _validate_max_iterations(max_iterations)
    if generator is None:
        raise FormalRevisionError(
            "REVISION_GENERATOR_UNAVAILABLE",
            "revision model generator is not configured",
        )
    revision_id = "rev_" + uuid4().hex
    extractor = claim_extractor or DeterministicClaimExtractor()
    current_version_id = base_version_id
    current_evaluation_id = evaluation_id
    iterations: List[Dict[str, Any]] = []
    final_neweval: Optional[EvaluationResult] = None
    final_plan: Optional[RevisionPlan] = None
    current_plan: Optional[RevisionPlan] = None
    final_draft: Optional[RevisionDraft] = None
    final_version: Optional[ContentVersion] = None
    final_part1: Any = None
    final_fact_lock: Optional[FactLock] = None
    initial_base_version: Optional[ContentVersion] = None
    initial_revision_input: Optional[FormalRevisionInput] = None
    final_status = REVISION_INCONCLUSIVE

    inserted_claim_keys: List[Tuple[str, str]] = []
    undo_evaluation_writes: List[Callable[[], None]] = []
    generation: Dict[str, Any] = {}
    judging: Dict[str, Any] = {}
    current_stage = "precheck"

    # Keep expected values apart from mutable store objects, across all rounds.
    expected_versions: Dict[str, ContentVersion] = {}
    created_objects: Dict[str, ContentVersion] = {}

    def _check_candidates(code: str) -> None:
        for vid, expected in expected_versions.items():
            try:
                stored = version_store.get_version(vid)
                if stored is not created_objects.get(vid):
                    raise FormalRevisionError(code, "candidate object replaced")
                actual = stored.model_copy(deep=True)
            except VersioningError as exc:
                raise FormalRevisionError(code, "candidate disappeared") from exc
            if not same_version_snapshot(actual, expected):
                raise FormalRevisionError(code, "candidate fields or version bindings changed")

    def _rollback_created() -> None:
        with FORMAL_COMMIT_LOCK:
            _rollback_created_locked()

    def _rollback_created_locked() -> None:
        """Caller holds FORMAL_COMMIT_LOCK. Do not reacquire it on partial writes."""
        while undo_evaluation_writes:
            undo = undo_evaluation_writes.pop()
            undo()
        # Handle even a changed task/owner tag. Never delete a replacement object.
        for vid, created in created_objects.items():
            try:
                if version_store.get_version(vid) is created:
                    version_store.rollback_created_versions([vid])
            except VersioningError:
                pass
        created_objects.clear()
        if inserted_claim_keys:
            # A concurrent successful version may now share an immutable Claim.
            retained = version_store.referenced_claim_keys()
            claim_store.rollback_inserted(k for k in inserted_claim_keys if k not in retained)
            inserted_claim_keys.clear()

    def _persist_failure_record(
        error_code: str,
        reason: str,
        extra: Optional[Dict[str, Any]] = None,
        *,
        stage: str = "",
        execution: Optional[Mapping[str, Any]] = None,
        plan: Optional[RevisionPlan] = None,
    ) -> Dict[str, Any]:
        exec_data = dict(generation if execution is None else execution)
        plan = plan or current_plan
        judge_data = dict(judging)
        calls = exec_data.get("model_calls")
        if not isinstance(calls, int) or isinstance(calls, bool):
            calls = 0
        is_test_double = bool(exec_data.get("is_test_double", False))
        record = {
            "revision_id": revision_id,
            "status": REVISION_FAILED,
            "error_code": error_code,
            "reason": reason,
            "stage": stage,
            "task_id": task_id
            or (initial_base_version.task_id if initial_base_version else ""),
            "base_version_id": base_version_id,
            "source_evaluation_id": evaluation_id,
            "plan_id": plan.plan_id if plan is not None else "",
            "execution_snapshot_sha256": (
                plan.execution_snapshot_sha256 if plan is not None else ""
            ),
            "diagnostic_id": str(exec_data.get("diagnostic_id", "") or ""),
            "model": str(exec_data.get("model", "") or ""),
            "iteration": iteration,
            "generator_execution": exec_data,
            "judge_execution": judge_data,
            "model_calls": calls + int(judge_data.get("model_calls") or 0),
            "real_model_calls": (0 if is_test_double else calls) + int(judge_data.get("real_model_calls") or 0),
            "mock_model_calls": (calls if is_test_double else 0) + int(judge_data.get("mock_calls") or 0),
            "elapsed_seconds": exec_data.get("elapsed_seconds"),
            "usage_metadata": exec_data.get("usage_metadata"),
            "system_message_sha256": str(exec_data.get("system_message_sha256", "") or ""),
            "system_message_chars": exec_data.get("system_message_chars"),
            "system_prompt_version": str(exec_data.get("system_prompt_version", "") or ""),
            "user_message_sha256": str(exec_data.get("user_message_sha256", "") or ""),
            "user_message_chars": exec_data.get("user_message_chars"),
            "user_prompt_version": str(exec_data.get("user_prompt_version", "") or ""),
            "max_iterations": max_iterations,
            "iterations": iterations,
            "human_review": "PENDING",
            "publishable": False,
        }
        if extra:
            record.update(extra)
        try:
            revision_store.put_new_atomic(revision_id, record)
        except Exception as exc:
            raise FormalRevisionError(
                "REVISION_FAILURE_RECORD_WRITE_FAILED",
                "revision failure record could not be persisted",
                revision_id=revision_id,
                detail={"original_error": error_code},
            ) from exc
        return record

    try:
        for iteration in range(1, max_iterations + 1):
            generation, judging, current_plan = {}, {}, None
            parent_lock: Optional[FactLock] = None
            child_lock: Optional[FactLock] = None
            current_stage = "precheck"
            _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")
            revision_input = build_formal_revision_input(
                base_version_id=current_version_id,
                evaluation_id=current_evaluation_id,
                version_store=version_store,
                claim_store=claim_store,
                evidence_pack_store=evidence_pack_store,
                evaluation_result_store=evaluation_result_store,
                evaluation_audit_store=evaluation_audit_store,
                session_store=session_store,
                task_id=task_id,
                expected_content_sha256=expected_content_sha256 if iteration == 1 else "",
            )
            if initial_revision_input is None:
                initial_revision_input = revision_input
            if initial_base_version is None:
                initial_base_version = version_store.get_version(base_version_id).model_copy(
                    deep=True
                )
            # ---- S1-5B: the exact parent fact lock of this round ----
            # One round = one (version, evaluation) pair, never "latest lock of
            # the task". A missing or non-matching parent lock stops the round
            # before any model call and before anything is written.
            if fact_lock_store is not None:
                current_stage = "fact_lock"
                parent_lock = fact_lock_store.get(current_version_id, current_evaluation_id)
                if parent_lock is None:
                    raise FormalRevisionError(
                        "REVISION_FACT_LOCK_MISSING",
                        "no fact lock exists for the exact base version/evaluation; "
                        "a lock-less base cannot be revised",
                        revision_id=revision_id,
                    )
                try:
                    verify_parent_lock(parent_lock, revision_input)
                    try:
                        current_pack = evidence_pack_store.get(revision_input.evidence_pack_id)
                    except ParentEvidenceError as exc:
                        raise FactLockError("missing parent evidence", "FACT_LOCK_EVIDENCE_MISSING") from exc
                    require_parent_pack(parent_lock, current_pack)
                except FactLockError as exc:
                    raise FormalRevisionError(
                        "REVISION_FACT_LOCK_INVALID",
                        "parent fact lock does not match the revision base: " + exc.reason,
                        revision_id=revision_id,
                    ) from exc
            plan = compile_revision_plan(revision_input)
            current_plan = plan
            execution_view = build_execution_view(plan, revision_input)
            if not execution_view["actionable"]:
                raise FormalRevisionError(
                    "NO_EXECUTABLE_REVISION_ACTIONS",
                    "no evidence-bound executable revision action is available",
                    detail={
                        "plan_id": plan.plan_id,
                        "execution_snapshot_sha256": plan.execution_snapshot_sha256,
                        "deferred": execution_view["deferred"],
                    },
                )
            # ---- fact review, layer 1: saved base + executable action slot ----
            current_stage = "fact_review"
            _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")
            try:
                guard_base, guard_plan, guard_anchors = _prepare_fact_review(
                    revision_input, plan, execution_view
                )
            except FactReviewRequired as exc:
                raise FormalRevisionError(
                    "REVISION_FACT_REVIEW_REQUIRED",
                    "revision base or action slot failed the fact review: " + str(exc),
                    revision_id=revision_id,
                ) from exc
            try:
                revision_skills = load_transcreation_skills(revision_input.genre or "")
            except GenerationSupportError as exc:
                raise RevisionGenerationError(exc.code, exc.reason) from exc
            evidence_text = json.dumps(
                _evidence_projection(revision_input), ensure_ascii=False
            )
            required_fragments = revision_required_fragments(
                revision_input,
                actions_fragment=json.dumps(execution_view["actions"], ensure_ascii=False),
                evidence_text=evidence_text,
            )
            # The expected outbound message is rendered here from the verified
            # action slot; the generator renders its own copy and both digests
            # have to match before the model is called.
            expected_user = build_revision_prompt(
                revision_input, plan, revision_skills, execution_view=execution_view
            )
            expected_user_sha256 = sha256(expected_user.encode("utf-8")).hexdigest()
            current_stage = "generation"
            _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")
            draft = generate_revision(
                revision_input,
                plan,
                generator=generator,
                diagnostic_store=diagnostic_store or REVISION_DIAGNOSTIC_STORE,
                require_untagged=require_untagged,
                skills=revision_skills,
                execution_view=execution_view,
                expected_user_sha256=expected_user_sha256,
                required_user_fragments=required_fragments,
            )
            generation = dict(draft.execution)
            current_stage = "claim_extraction"
            new_claims = _extract_claims(extractor, draft.content)
            # ---- fact review, layer 2: candidate coverage of the new body ----
            try:
                check_candidate(draft.content, build_candidate_rows(new_claims))
            except FactReviewRequired as exc:
                raise FormalRevisionError(
                    "REVISION_CANDIDATE_COVERAGE_FAILED",
                    "revised candidate set does not cover the returned body: " + str(exc),
                    revision_id=revision_id,
                ) from exc
            current_stage = "snapshot"

            # Re-verify all source snapshots after the revision model call and
            # before any persistence: version/master/Plan/EvidencePack/source
            # evaluation + audit + Claim snapshots must all still match.
            _assert_revision_snapshot_intact(
                revision_input,
                version_store=version_store,
                claim_store=claim_store,
                evidence_pack_store=evidence_pack_store,
                evaluation_result_store=evaluation_result_store,
                evaluation_audit_store=evaluation_audit_store,
                session_store=session_store,
            )

            new_eval_id = str(uuid4())
            revision_metadata = {
                "revision_id": revision_id,
                "iteration": iteration,
                "max_iterations": max_iterations,
                "source_evaluation_id": current_evaluation_id,
                "new_evaluation_id": new_eval_id,
                "revision_plan_id": plan.plan_id,
                "execution_snapshot_sha256": plan.execution_snapshot_sha256,
                "execution_view": execution_view,
                "target_ids": [t.target_id for t in plan.targets],
                "targets": [
                    {
                        "target_id": t.target_id,
                        "dimension_id": t.dimension_id,
                        "priority": t.priority,
                    }
                    for t in plan.targets
                ],
                "before_content_sha256": revision_input.base_content_sha256,
                "after_content_sha256": _sha(draft.content),
                "before_content": revision_input.base_content,
                "after_content": draft.content,
                "generator_diagnostic_id": str(draft.execution.get("diagnostic_id", "")),
                "generator_execution": dict(draft.execution),
                "preserve_global": list(plan.global_preserve),
            }

            new_version: Optional[ContentVersion] = None
            with FORMAL_COMMIT_LOCK:
                _assert_revision_snapshot_intact(
                    revision_input,
                    version_store=version_store,
                    claim_store=claim_store,
                    evidence_pack_store=evidence_pack_store,
                    evaluation_result_store=evaluation_result_store,
                    evaluation_audit_store=evaluation_audit_store,
                    session_store=session_store,
                )
                current_stage = "persistence"
                try:
                    fields = dict(
                        task_id=revision_input.task_id,
                        evidence_pack_id=revision_input.evidence_pack_id,
                        claim_ids=[c.claim_id for c in new_claims],
                        content_role="target",
                        language=revision_input.language,
                        master_ref=revision_input.master_version_id,
                        plan_revision=revision_input.plan_revision,
                        genre=revision_input.genre,
                        format=draft.format or revision_input.format,
                        genre_output=draft.genre_output,
                        evidence_map=draft.evidence_map,
                        research_gaps=draft.research_gaps,
                        revision_of_evaluation_id=current_evaluation_id,
                        revision_metadata=revision_metadata,
                    )
                    created = version_store.create_revision(
                        current_version_id, draft.content, _created=created_objects, **deepcopy(fields)
                    )
                    vid = created.content_version_id
                    if created_objects.get(vid) is not created:
                        raise VersioningError("unexpected revision identity")
                    # Only the id and timestamp originate from the store.
                    new_version = ContentVersion(
                        content_version_id=vid, created_at=created.created_at,
                        parent_version_id=current_version_id, content=draft.content,
                        **deepcopy(fields),
                    )
                    expected_versions[vid] = new_version
                    _, inserted_claims = claim_store.put_revision_claims(
                        revision_input.evidence_pack_id, new_claims
                    )
                    inserted_claim_keys.extend(inserted_claims)
                except Exception as exc:
                    _rollback_created_locked()
                    raise FormalRevisionError(
                        "REVISION_PERSISTENCE_FAILED",
                        "new content version persistence failed",
                    ) from exc
            assert new_version is not None

            # Re-evaluate the NEW version through the S1-3 formal pipeline with
            # protected old facts checked in the SAME Part 1 judge call.
            current_stage = "reevaluation"
            if (evaluation_result_store.get(new_eval_id) is not None
                    or evaluation_audit_store.get(new_eval_id) is not None):
                raise FormalRevisionError("REVISION_PERSISTENCE_FAILED", "evaluation identity collision")
            try:
                _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")
                prepared_new, stored_claims, pack = resolve_formal_evaluation_context(
                    new_version.content_version_id,
                    version_store=version_store,
                    claim_store=claim_store,
                    evidence_pack_store=evidence_pack_store,
                    task_id=revision_input.task_id,
                    expected_content_sha256=_sha(draft.content),
                )
                _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")

                def _after_part1_gate(part1_result: Any) -> None:
                    """Fact review, layer 3: Part 1 result vs. the saved base.

                    Runs after Part 1 and before any Part 3 judge call. A
                    failure must keep Part 3 at zero calls.
                    """
                    check_result(
                        guard_base,
                        guard_plan,
                        guard_anchors,
                        project_guard_post(
                            revision_input,
                            content_version_id=new_version.content_version_id,
                            content=draft.content,
                            claim_ids=[c.claim_id for c in new_claims],
                        ),
                        project_guard_part(part1_result),
                    )

                outcome = evaluate_formal_content_version(
                    formal_input=prepared_new,
                    claims=stored_claims,
                    evidence_pack=pack,
                    version_store=version_store,
                    session_store=session_store,
                    evaluation_id=new_eval_id,
                    semantic_judge=semantic_judge,
                    judge=content_judge,
                    rubric=rubric,
                    protected_fact_claims=plan.protected_fact_claims,
                    after_part1=_after_part1_gate,
                )
                judging = dict(outcome.judge_execution)
                runtime_errors = validate_runtime_evaluation(outcome.result, draft.content)
                if runtime_errors:
                    raise FormalRevisionError(
                        "RUNTIME_EVALUATION_INVALID",
                        "; ".join(runtime_errors),
                        detail={"stage": "reevaluation"},
                    )
                # Re-verify source snapshots and the candidate version after
                # the evaluation calls, before writing anything.
                _assert_revision_snapshot_intact(
                    revision_input,
                    version_store=version_store,
                    claim_store=claim_store,
                    evidence_pack_store=evidence_pack_store,
                    evaluation_result_store=evaluation_result_store,
                    evaluation_audit_store=evaluation_audit_store,
                    session_store=session_store,
                )
                _check_candidates("NEW_VERSION_CHANGED_DURING_REEVALUATION")
                # ---- S1-5B: child fact lock of this revision round ----
                # Built from the same trusted Part 1 result that is about to be
                # persisted, checked against the parent lock, and written in the
                # same undo chain as the evaluation result and its audit.
                if fact_lock_store is not None and outcome.part1.status == "PASS":
                    try:
                        child_lock = build_fact_lock(
                            version=new_version,
                            evaluation=outcome.result,
                            part1=outcome.part1,
                            evidence_pack=pack,
                            parent=parent_lock,
                        )
                    except FactLockError as exc:
                        raise FormalRevisionError(
                            "REVISION_FACT_LOCK_INVALID",
                            "revision passed Part 1 but its fact lock cannot be "
                            "verified: " + exc.reason,
                            revision_id=revision_id,
                        ) from exc
                current_stage = "persistence"
                if outcome.result.evaluation_id != new_eval_id:
                    raise FormalRevisionError("REVISION_PERSISTENCE_FAILED", "evaluation ID mismatch")
                if before_evaluation_write is not None:
                    before_evaluation_write(new_eval_id)
                undo_evaluation_writes.append(evaluation_result_store.put_new_tracked(outcome.result))
                undo_audit = evaluation_audit_store.put_new_tracked(
                    new_eval_id,
                    {
                        "part1": {
                            "content_version_id": outcome.part1.content_version_id,
                            "task_id": outcome.part1.task_id,
                            "evidence_pack_id": outcome.part1.evidence_pack_id,
                            "content_sha256": outcome.part1.content_sha256,
                            "content_role": outcome.part1.content_role,
                            "status": outcome.part1.status,
                            "claims": outcome.part1.claims,
                            "issues": outcome.part1.issues,
                            "blocking_claim_ids": outcome.part1.blocking_claim_ids,
                            "passed_claim_ids": outcome.part1.passed_claim_ids,
                            "non_factual_claim_ids": outcome.part1.non_factual_claim_ids,
                            "evidence_summary": outcome.part1.evidence_summary,
                            "semantic_judge": outcome.part1.semantic_judge,
                            "original_source_verification": outcome.part1.original_source_verification,
                            "human_confirmation": outcome.part1.human_confirmation,
                            "human_review": outcome.part1.human_review,
                            "protected_fact_checks": outcome.part1.protected_fact_checks,
                            "protected_fact_status": outcome.part1.protected_fact_status,
                            "fact_preservation_summary": outcome.part1.fact_preservation_summary,
                        },
                        "step_audit": outcome.step_audit,
                        "judge_execution": outcome.judge_execution,
                        "trusted_context": outcome.trusted_context,
                    },
                )
                undo_evaluation_writes.append(undo_audit)
                if child_lock is not None:
                    try:
                        fact_lock_store.register_write(child_lock, undo_evaluation_writes)
                    except FactLockError as exc:
                        raise FormalRevisionError(
                            "REVISION_FACT_LOCK_INVALID",
                            "revision fact lock could not be stored: " + exc.reason,
                            revision_id=revision_id,
                        ) from exc
            except FactReviewRequired as exc:
                # The candidate failed the fact review before Part 3. Roll back
                # every created artifact; the original version stays intact.
                _rollback_created()
                raise FormalRevisionError(
                    "REVISION_FACT_REVIEW_REQUIRED",
                    "re-evaluation fact review failed before Part 3: " + str(exc),
                    revision_id=revision_id,
                ) from exc
            except FormalRevisionError as exc:
                _rollback_created()
                raise FormalRevisionError(
                    exc.code,
                    exc.reason,
                    diagnostic_id=exc.diagnostic_id
                    or str(draft.execution.get("diagnostic_id", "")),
                    revision_id=revision_id,
                ) from exc
            except FormalEvaluationError as exc:
                judging = dict(getattr(exc, "judge_execution", None) or {})
                _rollback_created()
                raise FormalRevisionError(
                    exc.code,
                    "re-evaluation failed after revision",
                    diagnostic_id=exc.diagnostic_id,
                    revision_id=revision_id,
                    detail={"evaluation_error": True},
                ) from exc
            except FormalClaimAssociationError as exc:
                _rollback_created()
                raise FormalRevisionError(
                    exc.code, exc.reason, revision_id=revision_id
                ) from exc
            except Exception as exc:
                _rollback_created()
                raise FormalRevisionError(
                    "REVISION_REEVALUATION_FAILED",
                    "re-evaluation failed after revision",
                    diagnostic_id=str(draft.execution.get("diagnostic_id", "")),
                    revision_id=revision_id,
                ) from exc

            current_stage = "comparison"
            new_eval = outcome.result
            comparison = build_revision_comparison(
                base_version=version_store.get_version(current_version_id).model_copy(deep=True),
                new_version=new_version.model_copy(deep=True),
                base_evaluation=revision_input.evaluation,
                new_evaluation=new_eval,
                base_part1=revision_input.part1,
                new_part1=asdict(outcome.part1),
                plan=plan,
            )
            iteration_record = {
                "iteration": iteration,
                "base_version_id": current_version_id,
                "new_version_id": new_version.content_version_id,
                "source_evaluation_id": current_evaluation_id,
                "new_evaluation_id": new_eval_id,
                "revision_plan": plan.to_dict(),
                "execution_view": execution_view,
                "generator_execution": dict(draft.execution),
                "base_content": revision_input.base_content,
                "new_content": new_version.content,
                "new_claim_ids": list(new_version.claim_ids),
                "new_claims": [c.model_dump() for c in new_claims],
                "new_evidence_map": draft.evidence_map,
                "comparison": comparison,
                "new_evaluation_status": new_eval.status,
                "judge_execution": dict(judging),
                "step_audit": outcome.step_audit,
                "part1_status": outcome.part1.status,
                "protected_fact_status": outcome.part1.protected_fact_status,
                "fact_preservation_summary": outcome.part1.fact_preservation_summary,
                "protected_fact_checks": outcome.part1.protected_fact_checks,
                "fact_lock": (
                    child_lock.to_snapshot() if child_lock is not None else None
                ),
            }
            iterations.append(iteration_record)
            final_neweval = new_eval
            final_plan = plan
            final_draft = draft
            final_version = new_version
            final_part1 = outcome.part1
            final_fact_lock = child_lock
            if new_eval.status == "RETURN_TO_PART1" or new_eval.return_to_part1:
                final_status = REVISION_PART1_BLOCKED
                break
            if new_eval.status == "REVISION_RECOMMENDED":
                if iteration >= max_iterations:
                    final_status = REVISION_MAX_ITERATIONS_REACHED
                    break
                current_version_id = new_version.content_version_id
                current_evaluation_id = new_eval.evaluation_id
                continue
            if new_eval.status in {"HUMAN_REVIEW_PENDING", "COMPLETED"}:
                final_status = REVISION_COMPLETED
                break
            final_status = REVISION_INCONCLUSIVE
            break
    except (RevisionInputError, RevisionPlanError) as exc:
        _rollback_created()
        record = _persist_failure_record(exc.code, exc.reason, stage=current_stage)
        raise FormalRevisionError(
            exc.code, exc.reason, revision_id=revision_id, revision_record=record
        ) from exc
    except RevisionGenerationError as exc:
        _rollback_created()
        record = _persist_failure_record(
            exc.code,
            exc.reason,
            {"generator_execution": dict(exc.execution or {})},
            stage="generation",
            execution=exc.execution,
            plan=current_plan,
        )
        raise FormalRevisionError(
            exc.code,
            exc.reason,
            diagnostic_id=exc.diagnostic_id,
            revision_id=revision_id,
            revision_record=record,
        ) from exc
    except FormalRevisionError as exc:
        _rollback_created()
        record = _persist_failure_record(
            exc.code, exc.reason, stage=current_stage,
            extra={"failure_diagnostic_id": exc.diagnostic_id},
        )
        exc.revision_id = revision_id
        exc.revision_record = record
        raise
    except Exception as exc:
        _rollback_created()
        record = _persist_failure_record(
            "REVISION_FAILED", "unexpected revision failure", stage=current_stage
        )
        raise FormalRevisionError(
            "REVISION_FAILED",
            "unexpected revision failure",
            revision_id=revision_id,
            revision_record=record,
        ) from exc

    assert final_neweval is not None and final_plan is not None and final_draft is not None
    assert final_version is not None and initial_base_version is not None
    if final_status not in ALLOWED_REVISION_STATUSES:
        final_status = REVISION_INCONCLUSIVE

    try:
        if initial_revision_input is not None:
            _assert_revision_snapshot_intact(
                initial_revision_input,
                version_store=version_store,
                claim_store=claim_store,
                evidence_pack_store=evidence_pack_store,
                evaluation_result_store=evaluation_result_store,
                evaluation_audit_store=evaluation_audit_store,
                session_store=session_store,
            )
        record = {
            "revision_id": revision_id,
            "status": final_status,
            "task_id": initial_base_version.task_id,
            "base_version_id": base_version_id,
            "new_version_id": final_version.content_version_id,
            "source_evaluation_id": evaluation_id,
            "new_evaluation_id": final_neweval.evaluation_id,
            "master_version_id": final_version.master_ref,
            "plan_revision": final_version.plan_revision,
            "evidence_pack_id": final_version.evidence_pack_id,
            "max_iterations": max_iterations,
            "iterations": iterations,
            "before_content": initial_base_version.content,
            "after_content": final_version.content,
            "revision_plan": final_plan.to_dict(),
            "generator_execution": dict(final_draft.execution),
            "comparison": iterations[-1]["comparison"],
            "new_evaluation": final_neweval.model_dump(mode="json"),
            "fact_preservation": {
                "status": getattr(final_part1, "protected_fact_status", ""),
                "summary": getattr(final_part1, "fact_preservation_summary", {}),
                "checks": getattr(final_part1, "protected_fact_checks", []),
            },
            "human_review": "PENDING",
            "publishable": False,
        }
        with FORMAL_COMMIT_LOCK:
            _check_candidates("NEW_VERSION_CHANGED_BEFORE_RECORD")
            revision_store.put_new_atomic(
                revision_id, record,
                validate=lambda: _check_candidates("NEW_VERSION_CHANGED_BEFORE_RECORD"),
            )
    except RevisionStoreError as exc:
        _rollback_created()
        failure = _persist_failure_record(
            "REVISION_RECORD_FAILED",
            "revision record persistence failed",
            stage="record",
            execution=final_draft.execution,
            plan=final_plan,
        )
        raise FormalRevisionError(
            "REVISION_RECORD_FAILED",
            "revision record persistence failed",
            revision_id=revision_id,
            revision_record=failure,
        ) from exc
    except FormalRevisionError as exc:
        _rollback_created()
        failure = _persist_failure_record(
            exc.code,
            exc.reason,
            stage="record",
            execution=final_draft.execution,
            plan=final_plan,
        )
        exc.revision_id = revision_id
        exc.revision_record = failure
        raise
    except Exception as exc:
        _rollback_created()
        failure = _persist_failure_record(
            "REVISION_RECORD_FAILED",
            "unexpected revision record write failure",
            stage="record",
            execution=final_draft.execution,
            plan=final_plan,
        )
        raise FormalRevisionError(
            "REVISION_RECORD_FAILED",
            "unexpected revision record write failure",
            revision_id=revision_id,
            revision_record=failure,
        ) from exc
    return FormalRevisionOutcome(
        revision_id=revision_id,
        status=final_status,
        task_id=initial_base_version.task_id,
        base_version_id=base_version_id,
        new_version_id=final_version.content_version_id,
        source_evaluation_id=evaluation_id,
        new_evaluation=final_neweval,
        comparison=iterations[-1]["comparison"],
        revision_plan=final_plan.to_dict(),
        generator_execution=dict(final_draft.execution),
        revision_record=record,
        iterations=iterations,
        fact_lock=(final_fact_lock.to_snapshot() if final_fact_lock is not None else None),
    )
