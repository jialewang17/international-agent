"""Trusted read-only context for the formal Create path (S1-1A).

This module does not generate content, call a model, write a ContentVersion,
mutate workflow state, or re-run evidence evaluation. It only assembles an
isolated snapshot from canonical server-side stores after all existing
workflow guards have passed.
"""
from __future__ import annotations

import json
import os
import time
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List, Optional

from api.workflow import GateActorError
from api.gate_contract import EVIDENCE_GATE, GATE_SCHEMA_VERSION, JOINT_GATE
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore, ClaimStoreError
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from api.generation_audit_store import (
    GenerationAuditStore,
    GenerationAuditStoreError,
    GenerationDiagnosticStore,
)
from api.revision_fact_binding import (
    build_candidate_rows,
    create_forbidden_fragments,
    create_prompt_required_fragments,
    create_trusted_corpus,
    genre_display_fields,
)
from api.revision_fact_guard import (
    FactReviewRequired,
    check_candidate,
    check_companion_facts,
    check_display_fields,
    check_outbound,
    message_payload,
)
from api.schemas import EvidencePack
from api.versioning import ContentVersionStore, VersioningError
from api.story_session import (
    GENRES,
    DraftTaskContext,
    NarrativePlan,
    StorySession,
    StorySessionStore,
)
from api.workflow import FORMAL_COMMIT_LOCK, PASS_DECISIONS, WorkflowError, WorkflowState
from langchain_core.messages import HumanMessage, SystemMessage

from model.factory import get_text_generation_model
from tools.content_master_gen import (
    CONTENT_MASTER_SYSTEM_PROMPT,
    ContentMasterDraft,
    build_content_master_prompt,
    compose_master_content,
    parse_content_master_output,
)
from tools.generation_support import (
    GenerationSkillBundle,
    GenerationSupportError,
    extract_formal_answer,
    get_model_profile_metadata,
    load_generation_skills,
    load_transcreation_skills,
    parse_model_json,
    response_diagnostics,
)
from tools.transcreation_gen import (
    TRANSCREATION_SYSTEM_PROMPT,
    TargetDraft,
    build_transcreation_prompt,
    parse_target_output,
)
from utils.step_audit import PIPELINE_GENERATION, StepAudit

DEFAULT_GENERATION_AUDIT_STORE = GenerationAuditStore()
DEFAULT_GENERATION_DIAGNOSTIC_STORE = GenerationDiagnosticStore()


class CreateContextError(Exception):
    """Fail-closed, machine-readable error for formal Create context reads."""

    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class CreateContext:
    task_id: str
    task_context: DraftTaskContext
    narrative_plan: NarrativePlan
    evidence_pack: EvidencePack
    plan_revision: int
    evidence_pack_id: str


def _stage_code(reason: str) -> str:
    return "STAGE_INVALID" if "stage" in reason.lower() else "CREATE_NOT_READY"


def _map_workflow_error(exc: WorkflowError) -> CreateContextError:
    gate = getattr(exc, "gate", "")
    if gate == "schema":
        return CreateContextError("GATE_SCHEMA_MISMATCH", "gate schema mismatch")
    if isinstance(exc, GateActorError):
        if gate == JOINT_GATE:
            return CreateContextError("GATE_B_NOT_HUMAN", str(exc))
        if gate == EVIDENCE_GATE:
            return CreateContextError("GATE_A_NOT_TRUSTED", str(exc))
    if gate == JOINT_GATE:
        return CreateContextError("GATE_B_MISSING", "Gate B joint confirmation is missing or stale")
    if gate == EVIDENCE_GATE:
        return CreateContextError("GATE_A_MISSING", "Gate A evidence verdict is missing or stale")
    if gate == "stage":
        return CreateContextError("STAGE_INVALID", "workflow is not at CREATE")
    return CreateContextError(_stage_code(str(exc)),
                              "workflow is not ready for formal Create")


def _require_versions(state: WorkflowState, plan: NarrativePlan) -> None:
    if plan.version <= 0:
        raise CreateContextError("PLAN_MISSING", "saved Narrative Plan version is required")
    if (plan.version != state.plan_revision
            or state.confirmed_plan_revision != state.plan_revision
            or state.evidence_checked_revision != state.plan_revision):
        raise CreateContextError(
            "STALE_PLAN",
            "Plan, Gate B confirmation and Gate A verdict must target the same revision",
        )


def _require_gates(state: WorkflowState, session: StorySession) -> None:
    if state.gate_schema_version != GATE_SCHEMA_VERSION:
        raise CreateContextError("GATE_SCHEMA_MISMATCH", "gate schema mismatch")
    joint = state.gates.get(JOINT_GATE)
    evidence = state.gates.get(EVIDENCE_GATE)
    if (not session.joint_confirmed or joint is None or joint.gate != JOINT_GATE
            or joint.decision.lower().strip() not in PASS_DECISIONS):
        raise CreateContextError("GATE_B_MISSING", "explicit Gate B confirmation is required")
    if joint.decided_by.lower().strip() not in {"human", "user"}:
        raise CreateContextError("GATE_B_NOT_HUMAN", "Gate B must be confirmed by a human")
    if evidence is None or evidence.gate != EVIDENCE_GATE or evidence.decision.lower().strip() not in PASS_DECISIONS:
        raise CreateContextError("GATE_A_MISSING", "a passed Gate A verdict is required")
    if evidence.decided_by.lower().strip() != "system":
        raise CreateContextError("GATE_A_NOT_TRUSTED", "Gate A must be written by the trusted service")
    if state.evidence_status != "SUFFICIENT":
        raise CreateContextError("GATE_A_MISSING", "Gate A evidence status is not SUFFICIENT")


def _require_evidence_binding(
    session: StorySession, state: WorkflowState, store: Optional[EvidencePackStore]
) -> tuple[EvidencePack, str]:
    if session.ground is None or not session.ground.evidence_pack_id:
        raise CreateContextError("EVIDENCE_PACK_MISSING", "Ground must bind a canonical EvidencePack")
    pack_id = session.ground.evidence_pack_id
    if not state.evidence_checked_pack_id:
        raise CreateContextError(
            "EVIDENCE_PACK_BINDING_MISSING",
            "Gate A result has no explicit EvidencePack binding",
        )
    if state.evidence_checked_pack_id != pack_id:
        raise CreateContextError(
            "STALE_EVIDENCE_PACK",
            "Gate A verdict does not target the attached EvidencePack",
        )
    if store is None:
        raise CreateContextError("EVIDENCE_PACK_MISSING", "canonical EvidencePack store is not bound")
    try:
        pack = store.get(pack_id)
    except EvidenceStoreError as exc:
        raise CreateContextError(
            "EVIDENCE_PACK_MISSING", "canonical EvidencePack is unavailable"
        ) from exc
    return pack, pack_id


def _require_plan_evidence(plan: NarrativePlan, pack: EvidencePack) -> None:
    by_id = {item.evidence_id: item for item in pack.items}
    source_ids = {source.source_id for source in pack.sources}
    if not plan.sections:
        raise CreateContextError("PLAN_SECTION_MISSING", "Narrative Plan has no sections")
    for section in plan.sections:
        if not section.evidence_ids:
            raise CreateContextError(
                "EVIDENCE_ID_MISSING", "every plan section must cite evidence"
            )
        for evidence_id in section.evidence_ids:
            item = by_id.get(evidence_id)
            if item is None:
                raise CreateContextError(
                    "EVIDENCE_ID_MISSING", "plan cites an unknown evidence_id"
                )
            if not item.statement.strip():
                raise CreateContextError(
                    "EVIDENCE_STATEMENT_EMPTY", "cited evidence has no statement"
                )
            if not item.source_id or item.source_id not in source_ids:
                raise CreateContextError(
                    "SOURCE_MISSING", "cited evidence has no canonical source"
                )


def prepare_create_context(
    task_id: str,
    *,
    session_store: StorySessionStore,
) -> CreateContext:
    """Return a trusted, isolated snapshot for formal Create.

    All checks run under the store lock. No network, model, retrieval, store
    write, stage advance or content generation is performed here.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise CreateContextError("TASK_NOT_FOUND", "task_id is required")
    with session_store.lock:
        if not session_store.exists(task_id):
            raise CreateContextError("TASK_NOT_FOUND", "Story Task does not exist")
        try:
            session = session_store.get(task_id)
            state: WorkflowState = session_store.machine.get(task_id)
        except KeyError as exc:
            raise CreateContextError("TASK_NOT_FOUND", "Story Task does not exist") from exc
        if session.task.task_id != task_id or state.task_id != task_id:
            raise CreateContextError(
                "TASK_IDENTITY_MISMATCH", "session, task and workflow identities differ"
            )
        try:
            session_store.machine.assert_create_ready(task_id)
        except WorkflowError as exc:
            raise _map_workflow_error(exc) from exc
        if session.plan is None:
            raise CreateContextError("PLAN_MISSING", "Narrative Plan is missing")
        if session.plan_update_pending:
            raise CreateContextError("PLAN_UPDATE_PENDING", "Narrative Plan update is pending")
        if session.plan.planning_status == "EVIDENCE_REFRESH_REQUIRED":
            raise CreateContextError(
                "EVIDENCE_REFRESH_REQUIRED", "Plan requires a fresh evidence check"
            )
        _require_versions(state, session.plan)
        _require_gates(state, session)

        task = session.task
        # 2026-12-29：受众改为选填；Create 仅强校验 language / genre。
        if (not task.language or not task.genre
                or task.genre not in GENRES):
            raise CreateContextError(
                "CONFIRMED_FIELDS_MISSING", "confirmed language or genre is invalid"
            )

        pack, pack_id = _require_evidence_binding(session, state, session_store.evidence_pack_store)
        if session.review_required:
            try:
                session.require_current_review(state, pack)
            except WorkflowError as exc:
                raise CreateContextError("STALE_REVIEW", "candidate review no longer matches") from exc
        _require_plan_evidence(session.plan, pack)

        return CreateContext(
            task_id=task_id,
            task_context=task.model_copy(deep=True),
            narrative_plan=session.plan.model_copy(deep=True),
            evidence_pack=pack.model_copy(deep=True),
            plan_revision=state.plan_revision,
            evidence_pack_id=pack_id,
        )


class ContentMasterError(RuntimeError):
    """Formal Chinese master generation failed without a partial draft."""

    def __init__(self, code: str, reason: str, *, diagnostic_id: Optional[str] = None):
        self.code = code
        self.reason = reason
        self.diagnostic_id = diagnostic_id
        super().__init__(reason)


@dataclass(frozen=True)
class ContentMasterResult:
    """Draft plus independent sidecar audit; audit is not a draft field."""

    draft: ContentMasterDraft
    step_audit: Dict[str, Any]


def _context_fingerprint(ctx: CreateContext) -> tuple:
    return (
        ctx.task_id,
        ctx.task_context.model_dump(mode="json"),
        ctx.narrative_plan.model_dump(mode="json"),
        ctx.evidence_pack.model_dump(mode="json"),
        ctx.plan_revision,
        ctx.evidence_pack_id,
    )


@dataclass(frozen=True)
class FormalGenerationResult:
    """Paired Chinese master + target draft; both audits are independent sidecars."""

    master: ContentMasterDraft
    target: TargetDraft
    master_audit: Dict[str, Any]
    target_audit: Dict[str, Any]


def _reserve_or_raise(session_store: StorySessionStore, task_id: str) -> str:
    try:
        return session_store.reserve_generation(task_id)
    except WorkflowError as exc:
        if getattr(exc, "gate", "") == "task":
            raise ContentMasterError("TASK_NOT_FOUND", str(exc)) from exc
        raise ContentMasterError("GENERATION_IN_FLIGHT", str(exc)) from exc


def _load_skills_or_raise(loader, genre: str) -> GenerationSkillBundle:
    try:
        return loader(genre)
    except GenerationSupportError as exc:
        raise ContentMasterError(exc.code, exc.reason) from exc


def _write_debug_diagnostic(diag_id: str, record: Dict[str, Any], answer_text: Optional[str]) -> None:
    """Write a local-only diagnostic sample; never includes headers/keys/reasoning."""
    debug_dir = (os.environ.get("FORMAL_CREATE_DIAGNOSTIC_DIR") or "").strip()
    if not debug_dir:
        return
    try:
        base = Path(debug_dir)
        base.mkdir(parents=True, exist_ok=True)
        payload = deepcopy(record)
        if answer_text is not None:
            payload["formal_answer_sample"] = answer_text[:20000]
            payload["formal_answer_sample_truncated"] = len(answer_text) > 20000
        (base / f"{diag_id}.json").write_text(
            __import__("json").dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        # Diagnostics must never turn a model failure into a different error.
        pass


def _record_diagnostic(
    base: Dict[str, Any],
    *,
    status: str,
    elapsed_seconds: float,
    model_created: bool,
    raw: Any = None,
    answer_text: Optional[str] = None,
    error_code: Optional[str] = None,
    parse_error: Optional[str] = None,
    reason: str = "",
) -> str:
    record = deepcopy(base)
    record.update({
        "status": status,
        "elapsed_seconds": round(elapsed_seconds, 4),
        "model_calls": 1 if model_created else 0,
        "error_code": error_code,
        "parse_error": parse_error,
        "reason": reason,
        "response_type": None,
        "content_type": None,
        "answer_source": None,
        "answer_chars": None,
        "content_block_types": [],
        "ignored_reasoning_blocks": 0,
        "reasoning_metadata_present": False,
        "finish_reason": None,
        "usage_metadata": None,
    })
    if raw is not None:
        if answer_text is None:
            answer_text, info = extract_formal_answer(raw)
        else:
            _, info = extract_formal_answer(raw)
        record.update(info)
        record["answer_chars"] = len(answer_text)
        record.update(response_diagnostics(raw))
    diag_id = DEFAULT_GENERATION_DIAGNOSTIC_STORE.add(record)
    _write_debug_diagnostic(diag_id, record, answer_text if raw is not None else None)
    return diag_id


def _bind_json_mode(model: Any) -> Any:
    """Bind OpenAI-compatible JSON object mode for Formal Create calls only."""
    binder = getattr(model, "bind", None)
    if callable(binder):
        try:
            return binder(response_format={"type": "json_object"})
        except Exception:
            return model
    return model


def _outbound_messages(system_prompt: str, prompt: str) -> List[Any]:
    """The final text-only SDK messages of one generation call.

    Kept as a named constructor so the outbound fact review always sees
    exactly the message list that is handed to the model.
    """
    return [
        SystemMessage(content=system_prompt),
        HumanMessage(content=prompt),
    ]


def _check_outbound_create(
    *,
    system_prompt: str,
    prompt: str,
    expected_user_sha256: str,
    required_fragments: List[str],
    forbidden_fragments: List[str],
) -> None:
    """Bind the outbound Create prompt to the trusted rendering.

    ``expected_user_sha256`` is produced by the host from its own trusted
    rendering; it is never computed from the message under inspection. The
    trusted blocks are recomputed by the host from the canonical store
    objects, so a renderer that silently drops or rewrites the evidence
    projection, the confirmed task parameters or the Narrative Plan is
    refused before any model request is made.
    """
    messages = _outbound_messages(system_prompt, prompt)
    try:
        check_outbound(
            message_payload(messages),
            expected_system_sha256=sha256(system_prompt.encode("utf-8")).hexdigest(),
            expected_user_sha256=expected_user_sha256,
            required_user_fragments=list(required_fragments),
            forbidden_user_fragments=list(forbidden_fragments),
        )
    except FactReviewRequired as exc:
        raise ContentMasterError(
            "FACT_REVIEW_REQUIRED",
            "outbound prompt failed the fact review",
        ) from exc


def _diagnostic_base(
    ctx: CreateContext,
    *,
    phase: str,
    genre: str,
    prompt: str,
    skills: GenerationSkillBundle,
) -> Dict[str, Any]:
    meta = get_model_profile_metadata("text_generation")
    return {
        "task_id": ctx.task_id,
        "phase": phase,
        "plan_revision": ctx.plan_revision,
        "evidence_pack_id": ctx.evidence_pack_id,
        "genre": genre,
        "provider": meta.get("provider"),
        "model": meta.get("model"),
        "profile": meta.get("profile"),
        "prompt_chars": len(prompt),
        "skill_ids": list(skills.skill_ids),
        "skill_sha256": skills.loaded.sha256,
        "model_calls": 0,
        "elapsed_seconds": 0.0,
    }


def _run_master(
    ctx: CreateContext,
    *,
    skills: GenerationSkillBundle,
    generator: Any,
    audit: StepAudit,
    expected_user_sha256: str,
) -> ContentMasterDraft:
    audit.ok("C00", task_id=ctx.task_id, genre=ctx.task_context.genre,
             plan_revision=ctx.plan_revision)
    audit.ok("C01", evidence_pack_id=ctx.evidence_pack_id, evidence_status="SUFFICIENT")
    audit.ok("C02", skill_ids=list(skills.skill_ids),
             method_skill_id=skills.method_skill_id, skill_sha256=skills.loaded.sha256)
    prompt = build_content_master_prompt(ctx, skills)
    base = _diagnostic_base(ctx, phase="master", genre=skills.genre, prompt=prompt, skills=skills)
    start = time.perf_counter()
    try:
        _check_outbound_create(
            system_prompt=CONTENT_MASTER_SYSTEM_PROMPT,
            prompt=prompt,
            expected_user_sha256=expected_user_sha256,
            required_fragments=create_prompt_required_fragments(ctx),
            forbidden_fragments=create_forbidden_fragments(
                ctx, corpus=create_trusted_corpus(ctx)),
        )
    except ContentMasterError as exc:
        diag_id = _record_diagnostic(
            base, status="outbound_fact_review_failed",
            elapsed_seconds=time.perf_counter() - start,
            model_created=False, error_code=exc.code, reason=exc.reason)
        audit.failed("C03", exc.reason, code=exc.code, diagnostic_id=diag_id)
        raise
    audit.ok("C03", prompt_chars=len(prompt), genre=skills.genre)
    try:
        model = generator if generator is not None else get_text_generation_model()
    except Exception as exc:
        diag_id = _record_diagnostic(
            base, status="model_unavailable", elapsed_seconds=time.perf_counter() - start,
            model_created=False, error_code="MODEL_UNAVAILABLE", reason="model factory unavailable")
        audit.failed("C04", "model factory unavailable", error_type=type(exc).__name__,
                     diagnostic_id=diag_id)
        raise ContentMasterError("MODEL_UNAVAILABLE", "text generation model is unavailable",
                                 diagnostic_id=diag_id) from exc
    model = _bind_json_mode(model)
    try:
        raw = model.invoke(_outbound_messages(CONTENT_MASTER_SYSTEM_PROMPT, prompt))
    except Exception as exc:
        diag_id = _record_diagnostic(
            base, status="model_execution_failed", elapsed_seconds=time.perf_counter() - start,
            model_created=True, error_code="MODEL_EXECUTION_FAILED", reason="model execution failed")
        audit.failed("C04", "model execution failed", error_type=type(exc).__name__,
                     diagnostic_id=diag_id)
        raise ContentMasterError("MODEL_EXECUTION_FAILED", "model execution failed",
                                 diagnostic_id=diag_id) from exc
    elapsed = time.perf_counter() - start
    answer_text, answer_info = extract_formal_answer(raw)
    audit.ok("C04", model_call="text_generation", answer_chars=len(answer_text),
             answer_source=answer_info.get("answer_source"),
             response_type=answer_info.get("response_type"))
    try:
        payload = parse_model_json(raw)
        draft = parse_content_master_output(payload, ctx=ctx)
    except GenerationSupportError as exc:
        diag_id = _record_diagnostic(
            base, status="output_invalid", elapsed_seconds=elapsed, model_created=True,
            raw=raw, answer_text=answer_text, error_code=exc.code,
            parse_error=exc.category or None, reason=exc.reason)
        audit.failed("C05", exc.reason, code=exc.code, diagnostic_id=diag_id)
        raise ContentMasterError(exc.code, exc.reason, diagnostic_id=diag_id) from exc
    diag_id = _record_diagnostic(
        base, status="ok", elapsed_seconds=elapsed, model_created=True,
        raw=raw, answer_text=answer_text, reason="master candidate validated")
    audit.ok("C05", evidence_refs=len(draft.evidence_map),
             research_gaps=len(draft.research_gaps), diagnostic_id=diag_id)
    return draft


def _run_target(
    ctx: CreateContext,
    master: ContentMasterDraft,
    *,
    skills: GenerationSkillBundle,
    generator: Any,
    audit: StepAudit,
    expected_user_sha256: str,
) -> TargetDraft:
    audit.ok("C00", task_id=ctx.task_id, genre=skills.genre,
             plan_revision=ctx.plan_revision, stage="transcreation")
    audit.ok("C01", evidence_pack_id=ctx.evidence_pack_id, evidence_status="SUFFICIENT")
    audit.ok("C02", skill_ids=list(skills.skill_ids),
             method_skill_id=skills.method_skill_id,
             transcreation_sha256=skills.loaded.sha256)
    prompt = build_transcreation_prompt(ctx, master, skills)
    base = _diagnostic_base(ctx, phase="target", genre=skills.genre, prompt=prompt, skills=skills)
    start = time.perf_counter()
    try:
        _check_outbound_create(
            system_prompt=TRANSCREATION_SYSTEM_PROMPT,
            prompt=prompt,
            expected_user_sha256=expected_user_sha256,
            required_fragments=create_prompt_required_fragments(
                ctx,
                extra=[json.dumps(
                    {
                        "title": master.title,
                        "text": master.text,
                        "evidence_map": master.evidence_map,
                        "research_gaps": master.research_gaps,
                        "master_language": master.master_language,
                    },
                    ensure_ascii=False,
                )],
            ),
            forbidden_fragments=create_forbidden_fragments(
                ctx, corpus=create_trusted_corpus(ctx)),
        )
    except ContentMasterError as exc:
        diag_id = _record_diagnostic(
            base, status="outbound_fact_review_failed",
            elapsed_seconds=time.perf_counter() - start,
            model_created=False, error_code=exc.code, reason=exc.reason)
        audit.failed("C03", exc.reason, code=exc.code, diagnostic_id=diag_id)
        raise
    audit.ok("C03", prompt_chars=len(prompt), genre=skills.genre,
             target_language=ctx.task_context.language)
    try:
        model = generator if generator is not None else get_text_generation_model()
    except Exception as exc:
        diag_id = _record_diagnostic(
            base, status="model_unavailable", elapsed_seconds=time.perf_counter() - start,
            model_created=False, error_code="MODEL_UNAVAILABLE", reason="model factory unavailable")
        audit.failed("C04", "model factory unavailable", error_type=type(exc).__name__,
                     diagnostic_id=diag_id)
        raise ContentMasterError("MODEL_UNAVAILABLE", "text generation model is unavailable",
                                 diagnostic_id=diag_id) from exc
    model = _bind_json_mode(model)
    try:
        raw = model.invoke(_outbound_messages(TRANSCREATION_SYSTEM_PROMPT, prompt))
    except Exception as exc:
        diag_id = _record_diagnostic(
            base, status="model_execution_failed", elapsed_seconds=time.perf_counter() - start,
            model_created=True, error_code="MODEL_EXECUTION_FAILED", reason="model execution failed")
        audit.failed("C04", "model execution failed", error_type=type(exc).__name__,
                     diagnostic_id=diag_id)
        raise ContentMasterError("MODEL_EXECUTION_FAILED", "model execution failed",
                                 diagnostic_id=diag_id) from exc
    elapsed = time.perf_counter() - start
    answer_text, answer_info = extract_formal_answer(raw)
    audit.ok("C04", model_call="text_generation", answer_chars=len(answer_text),
             answer_source=answer_info.get("answer_source"),
             response_type=answer_info.get("response_type"))
    try:
        payload = parse_model_json(raw)
        target = parse_target_output(payload, ctx=ctx, skills=skills)
    except GenerationSupportError as exc:
        diag_id = _record_diagnostic(
            base, status="output_invalid", elapsed_seconds=elapsed, model_created=True,
            raw=raw, answer_text=answer_text, error_code=exc.code,
            parse_error=exc.category or None, reason=exc.reason)
        audit.failed("C05", exc.reason, code=exc.code, diagnostic_id=diag_id)
        raise ContentMasterError(exc.code, exc.reason, diagnostic_id=diag_id) from exc
    diag_id = _record_diagnostic(
        base, status="ok", elapsed_seconds=elapsed, model_created=True,
        raw=raw, answer_text=answer_text, reason="target candidate validated")
    audit.ok("C05", evidence_refs=len(target.evidence_map),
             research_gaps=len(target.research_gaps), output_chars=len(target.content),
             diagnostic_id=diag_id)
    return target


def _assert_same_context(before: CreateContext, after: CreateContext) -> None:
    if _context_fingerprint(before) != _context_fingerprint(after):
        raise ContentMasterError(
            "STALE_CREATE_CONTEXT", "trusted context changed during generation")


def _expected_master_digest(ctx: CreateContext, skills: GenerationSkillBundle) -> str:
    """Host-side trusted rendering of the master user message.

    The digest is produced from the host's own rendering, never from the
    message that is about to be sent, so the outbound review compares two
    independent constructions.
    """
    expected = build_content_master_prompt(ctx, skills)
    return sha256(expected.encode("utf-8")).hexdigest()


def _expected_target_digest(
    ctx: CreateContext, master: ContentMasterDraft, skills: GenerationSkillBundle
) -> str:
    """Host-side trusted rendering of the transcreation user message."""
    expected = build_transcreation_prompt(ctx, master, skills)
    return sha256(expected.encode("utf-8")).hexdigest()


def generate_content_master(
    task_id: str,
    *,
    session_store: StorySessionStore,
    generator: Optional[Any] = None,
) -> ContentMasterResult:
    """Generate only a Chinese Content Master candidate (compatibility entry)."""
    audit = StepAudit(PIPELINE_GENERATION, context={"task_id": task_id, "path": "content_master_zh"})
    token = _reserve_or_raise(session_store, task_id)
    try:
        before = prepare_create_context(task_id, session_store=session_store)
        skills = _load_skills_or_raise(load_generation_skills, before.task_context.genre or "")
        draft = _run_master(
            before, skills=skills, generator=generator, audit=audit,
            expected_user_sha256=_expected_master_digest(before, skills))
        _assert_same_context(before, prepare_create_context(task_id, session_store=session_store))
        return ContentMasterResult(draft=draft, step_audit=audit.finish())
    finally:
        session_store.release_generation(task_id, token)


def _generate_pair_core_with_source(
    task_id: str,
    *,
    session_store: StorySessionStore,
    master_generator: Optional[Any] = None,
    target_generator: Optional[Any] = None,
) -> tuple[FormalGenerationResult, CreateContext]:
    master_audit = StepAudit(PIPELINE_GENERATION, context={"task_id": task_id, "path": "content_master_zh"})
    target_audit = StepAudit(PIPELINE_GENERATION, context={"task_id": task_id, "path": "transcreation_target"})
    before = prepare_create_context(task_id, session_store=session_store)
    master_skills = _load_skills_or_raise(
        load_generation_skills, before.task_context.genre or "")
    target_skills = _load_skills_or_raise(
        load_transcreation_skills, before.task_context.genre or "")
    master = _run_master(
        before, skills=master_skills, generator=master_generator, audit=master_audit,
        expected_user_sha256=_expected_master_digest(before, master_skills))
    _assert_same_context(
        before, prepare_create_context(task_id, session_store=session_store))
    target = _run_target(
        before, master, skills=target_skills, generator=target_generator, audit=target_audit,
        expected_user_sha256=_expected_target_digest(before, master, target_skills))
    _assert_same_context(
        before, prepare_create_context(task_id, session_store=session_store))
    return FormalGenerationResult(
        master=master, target=target,
        master_audit=master_audit.finish(), target_audit=target_audit.finish(),
    ), before


def _generate_pair_core(
    task_id: str,
    *,
    session_store: StorySessionStore,
    master_generator: Optional[Any] = None,
    target_generator: Optional[Any] = None,
) -> FormalGenerationResult:
    result, _ = _generate_pair_core_with_source(
        task_id, session_store=session_store,
        master_generator=master_generator, target_generator=target_generator)
    return result


def generate_formal_pair(
    task_id: str,
    *,
    session_store: StorySessionStore,
    master_generator: Optional[Any] = None,
    target_generator: Optional[Any] = None,
) -> FormalGenerationResult:
    """Generate a paired candidate under one reservation; no persistence."""
    token = _reserve_or_raise(session_store, task_id)
    try:
        return _generate_pair_core(
            task_id, session_store=session_store,
            master_generator=master_generator, target_generator=target_generator)
    finally:
        session_store.release_generation(task_id, token)


def _extract_claims(extractor: Any, text: str) -> list:
    try:
        claims = list(extractor.extract(text))
    except Exception as exc:  # noqa: BLE001 - normalize extractor failures
        raise ContentMasterError("CLAIM_EXTRACTION_FAILED", "claim extraction failed") from exc
    if not claims:
        raise ContentMasterError("CLAIM_EXTRACTION_EMPTY", "no candidate claims extracted")
    return claims


def _complete_handoff_audit(
    audit: Dict[str, Any],
    *,
    content_version_id: str,
    content_chars: int,
    phase: str,
) -> Dict[str, Any]:
    """Record C06 self-check/handoff after a formal save+advance succeeds.

    Six-question results mirror the legacy _finish_success_audit semantics:
    only what actually ran is PASS; fact support, fabrication and cross-lingual
    consistency remain explicitly NOT_VERIFIED/PENDING_HUMAN.
    """
    out = deepcopy(audit)
    previous = {s.get("step_id"): s.get("status") for s in out.get("steps", [])}
    six_questions = {
        "unique_genre_card": "PASS" if previous.get("C02") == "OK" else "NOT_VERIFIED",
        "gate_and_always_on_injected": (
            "PASS" if previous.get("C01") == "OK" and previous.get("C02") == "OK"
            else "NOT_VERIFIED"
        ),
        "every_fact_citable": (
            "NOT_VERIFIED（证据预检/正文结构通过，但不等于逐 Claim 语义支持）"
        ),
        "no_fabricated_quote_or_link": "PENDING_HUMAN（结构校验无法判定引语/链接真伪）",
        "master_target_consistent": (
            "NOT_VERIFIED（中文母稿与目标稿均已保存；跨语言语义一致性尚未独立核查）"
            if phase == "target"
            else "NOT_APPLICABLE（中文母稿阶段；目标稿另行生成，尚未进行跨语言一致性核查）"
        ),
        "human_review_only": "PASS（human_review=PENDING，未自动发布）",
    }
    for step in out.get("steps", []):
        if step.get("step_id") == "C06":
            step["status"] = "OK"
            step["reason"] = "human review handoff pending; not auto-published; facts not independently verified"
            step["detail"] = {
                "phase": phase,
                "content_version_id": content_version_id,
                "content_chars": content_chars,
                "human_review": "PENDING",
                "publishable": False,
                "published": False,
                "self_check": six_questions,
            }
    out["not_run"] = [s["step_id"] for s in out.get("steps", []) if s.get("status") == "NOT_RUN"]
    out["completed"] = [s["step_id"] for s in out.get("steps", []) if s.get("status") == "OK"]
    if all(s.get("status") == "OK" for s in out.get("steps", [])):
        out["verdict"] = "COMPLETE"
    return out


def _formal_response(
    *,
    ctx: CreateContext,
    master_version: Any,
    target_version: Any,
    master_claims: list,
    target_claims: list,
    snapshot: Dict[str, Any],
    master_audit: Optional[Dict[str, Any]] = None,
    target_audit: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "task_id": ctx.task_id,
        "plan_revision": ctx.plan_revision,
        "evidence_pack_id": ctx.evidence_pack_id,
        "master_content_version_id": master_version.content_version_id,
        "content_version_id": target_version.content_version_id,
        "master_ref": target_version.master_ref,
        "language": target_version.language,
        "master_language": master_version.language,
        "genre": target_version.genre,
        "format": target_version.format,
        "claim_ids": list(target_version.claim_ids),
        "master_claim_ids": list(master_version.claim_ids),
        "candidate_claim_ids": {
            "master": list(master_version.claim_ids),
            "target": list(target_version.claim_ids),
        },
        "candidate_evidence_map": {
            "master": list(master_version.evidence_map or []),
            "target": list(target_version.evidence_map or []),
        },
        "master": {
            "content_version_id": master_version.content_version_id,
            "content": master_version.content,
            "language": master_version.language,
            "genre_output": master_version.genre_output,
            "evidence_map": master_version.evidence_map,
            "research_gaps": master_version.research_gaps,
            "claim_ids": list(master_version.claim_ids),
        },
        "target": {
            "content_version_id": target_version.content_version_id,
            "content": target_version.content,
            "language": target_version.language,
            "genre": target_version.genre,
            "format": target_version.format,
            "genre_output": target_version.genre_output,
            "evidence_map": target_version.evidence_map,
            "research_gaps": target_version.research_gaps,
            "claim_ids": list(target_version.claim_ids),
        },
        "workflow": snapshot.get("workflow", {}),
        "master_step_audit": master_audit,
        "target_step_audit": target_audit,
    }


def create_formal_task(
    task_id: str,
    *,
    session_store: StorySessionStore,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    claim_extractor: Optional[Any] = None,
    audit_store: Optional[GenerationAuditStore] = None,
    master_generator: Optional[Any] = None,
    target_generator: Optional[Any] = None,
) -> Dict[str, Any]:
    """Generate, validate, save and advance a formal Story Task Create.

    One reservation covers generation through persistence and workflow advance.
    Persistence uses a short process-local commit lock and compensating rollback;
    it is not a database transaction.
    """
    token = _reserve_or_raise(session_store, task_id)
    audit_store = audit_store if audit_store is not None else DEFAULT_GENERATION_AUDIT_STORE
    try:
        extraction = claim_extractor or DeterministicClaimExtractor()
        result, source_ctx = _generate_pair_core_with_source(
            task_id, session_store=session_store,
            master_generator=master_generator, target_generator=target_generator)
        master_content = compose_master_content(result.master.title, result.master.text)
        master_claims = _extract_claims(extraction, master_content)
        target_claims = _extract_claims(extraction, result.target.content)

        # Fact review before anything is persisted: every candidate sentence of
        # the generated body has to be reviewable, and every displayed
        # companion field has to be part of the reviewed body.
        try:
            check_candidate(master_content, build_candidate_rows(master_claims))
            check_candidate(result.target.content, build_candidate_rows(target_claims))
            check_display_fields(
                result.target.content,
                result.target.genre_output,
                genre_display_fields(result.target.genre),
            )
            # Factual companion fields (5W / used quotes) are public copy even
            # though they are not prepended into the body. They must be backed
            # by the reviewed body or by the canonical EvidencePack; editorial
            # strategy fields such as wire_plan are not factual claims.
            check_companion_facts(
                result.target.content,
                result.target.genre_output,
                evidence_statements=[
                    item.statement for item in source_ctx.evidence_pack.items
                ],
            )
        except FactReviewRequired as exc:
            raise ContentMasterError(
                "FACT_REVIEW_REQUIRED",
                "generated candidate failed the fact review",
            ) from exc

        created_versions: List[str] = []
        inserted_claims: List[tuple[str, str]] = []
        created_audits: List[str] = []
        bound = False
        with FORMAL_COMMIT_LOCK:
            session_store.assert_generation_reservation(task_id, token)
            ctx = prepare_create_context(task_id, session_store=session_store)
            _assert_same_context(source_ctx, ctx)
            try:
                master_version = version_store.create_initial_version(
                    task_id, master_content,
                    evidence_pack_id=ctx.evidence_pack_id,
                    claim_ids=[claim.claim_id for claim in master_claims],
                    content_role="master", language=result.master.master_language,
                    plan_revision=ctx.plan_revision, genre=ctx.task_context.genre,
                    format=result.target.format,
                    genre_output={}, evidence_map=result.master.evidence_map,
                    research_gaps=result.master.research_gaps,
                )
                created_versions.append(master_version.content_version_id)
                target_version = version_store.create_initial_version(
                    task_id, result.target.content,
                    evidence_pack_id=ctx.evidence_pack_id,
                    claim_ids=[claim.claim_id for claim in target_claims],
                    content_role="target", language=ctx.task_context.language,
                    master_ref=master_version.content_version_id,
                    plan_revision=ctx.plan_revision, genre=ctx.task_context.genre,
                    format=result.target.format,
                    genre_output=result.target.genre_output,
                    evidence_map=result.target.evidence_map,
                    research_gaps=result.target.research_gaps,
                )
                created_versions.append(target_version.content_version_id)

                _, keys_master = claim_store.put_many_tracked(ctx.evidence_pack_id, master_claims)
                inserted_claims.extend(keys_master)
                _, keys_target = claim_store.put_many_tracked(ctx.evidence_pack_id, target_claims)
                inserted_claims.extend(keys_target)

                session_store.machine.bind_formal_content(
                    task_id,
                    master_version_id=master_version.content_version_id,
                    target_version_id=target_version.content_version_id,
                    plan_revision=ctx.plan_revision,
                    evidence_pack_id=ctx.evidence_pack_id,
                )
                bound = True
                session_store.machine.advance(task_id, "REVISE_AUDIT")
                snapshot = session_store.snapshot(task_id)
                master_audit = _complete_handoff_audit(
                    result.master_audit,
                    content_version_id=master_version.content_version_id,
                    content_chars=len(master_version.content), phase="master",
                )
                target_audit = _complete_handoff_audit(
                    result.target_audit,
                    content_version_id=target_version.content_version_id,
                    content_chars=len(target_version.content), phase="target",
                )
                audit_store.put(master_version.content_version_id, master_audit)
                created_audits.append(master_version.content_version_id)
                audit_store.put(target_version.content_version_id, target_audit)
                created_audits.append(target_version.content_version_id)
                return _formal_response(
                    ctx=ctx, master_version=master_version, target_version=target_version,
                    master_claims=master_claims, target_claims=target_claims,
                    snapshot=snapshot, master_audit=master_audit, target_audit=target_audit,
                )
            except Exception as exc:
                if created_audits:
                    audit_store.rollback(created_audits)
                if bound:
                    session_store.machine.clear_formal_binding(task_id, restore_stage="CREATE")
                if inserted_claims:
                    claim_store.rollback_inserted(inserted_claims)
                if created_versions:
                    version_store.rollback_created_versions(created_versions)
                if isinstance(exc, ContentMasterError):
                    raise
                if isinstance(exc, VersioningError):
                    code = "FORMAL_VERSION_WRITE_FAILED"
                elif isinstance(exc, ClaimStoreError):
                    code = "FORMAL_CLAIM_WRITE_FAILED"
                elif isinstance(exc, WorkflowError):
                    code = "FORMAL_WORKFLOW_UPDATE_FAILED"
                else:
                    code = "FORMAL_SAVE_FAILED"
                raise ContentMasterError(code, "formal Create persistence failed") from exc
    finally:
        session_store.release_generation(task_id, token)
