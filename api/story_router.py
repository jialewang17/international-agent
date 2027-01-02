"""HTTP surface for the Plan-centred Story Task flow.

Formal HTTP sessions check candidate support before display, then bind
the selected draft to a saved version. Manual confirmation reuses that
result. The standalone saved-plan endpoint remains for compatibility.

Ground (P0-1) runs ``api/ground_service.py`` after the session is created.
Success attaches a real EvidencePack stored in the shared canonical store and
advances to PLAN; an empty result keeps the task in GROUND with truthful gaps.
It never writes ``evidence_status``, never touches Gate A, and never fakes
completion.
"""
from __future__ import annotations

import logging
from uuid import uuid4
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ConfigDict

from api import gate_b_service
from api import ground_service
from api import plan_service
from api.gate_contract import EVIDENCE_GATE, GATE_SCHEMA_VERSION, JOINT_GATE
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from api.http_errors import log_exception
from api.story_session import (
    GENRES, JointConfirmation, ReviewedDirection, StoryTaskNotFound, UserPlanFeedback,
    story_session_store,
)
from api.workflow import WorkflowError
from api.claim_store import ClaimStore
from api.generation_audit_store import GenerationAuditStore
from api.versioning import ContentVersionStore

logger = logging.getLogger("chinastory.story_router")

router = APIRouter(prefix="/api/story-tasks", tags=["story-workflow"])

#: Bound by api/main.py to the *shared* canonical EvidencePackStore so packs
#: built here are visible to Coverage/Binding/Claim paths. Not bound in
#: standalone test apps, where tests must bind their own store explicitly.
_evidence_pack_store: Optional[EvidencePackStore] = None
_content_version_store: Optional[ContentVersionStore] = None
_claim_store: Optional[ClaimStore] = None
_claim_extractor: Optional[object] = None
_generation_audit_store: Optional[GenerationAuditStore] = None


def bind_evidence_pack_store(store: EvidencePackStore) -> None:
    global _evidence_pack_store
    _evidence_pack_store = store


def bind_formal_create_dependencies(
    store: ContentVersionStore,
    claim_store: ClaimStore,
    claim_extractor: object,
    audit_store: Optional[GenerationAuditStore] = None,
) -> None:
    global _content_version_store, _claim_store, _claim_extractor, _generation_audit_store
    _content_version_store = store
    _claim_store = claim_store
    _claim_extractor = claim_extractor
    _generation_audit_store = audit_store


class StoryStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1)
    user_materials: str = ""


class FormalCreateRequest(BaseModel):
    """Trigger-only request. Any client-supplied generation field is rejected."""

    model_config = ConfigDict(extra="forbid")


class GateBCheckRequest(BaseModel):
    """Trigger-only body: Gate A status is never client-supplied.

    ``extra="forbid"`` makes ``{"status": "SUFFICIENT"}`` a 422 instead of
    silently ignoring the field and still spending a model call.
    """

    model_config = ConfigDict(extra="forbid")


def _call(action):
    try:
        return {"ok": True, "data": action()}
    except (plan_service.PlanServiceError, gate_b_service.GateBServiceError) as exc:
        gate = "plan" if isinstance(exc, plan_service.PlanServiceError) else EVIDENCE_GATE
        raise HTTPException(status_code=getattr(exc, "status_code", 503),
                            detail={"gate": gate, "code": exc.code,
                                    "reason": "规划或证据检查未完成，请核对设置后重试"}) from exc
    except StoryTaskNotFound as exc:
        logger.info("story task not found: %s", exc.task_id)
        raise HTTPException(status_code=404, detail="story task not found") from exc
    except KeyError as exc:
        log_exception(logger, "story task action", exc)
        raise HTTPException(status_code=404, detail="story task not found") from exc
    except (ValueError, WorkflowError) as exc:
        raise HTTPException(status_code=409, detail={"gate": getattr(exc, "gate", "input"), "reason": str(exc)}) from exc


@router.post("")
def start_story(body: StoryStartRequest):
    return _call(lambda: _start(body))


def _start(body: StoryStartRequest):
    session = story_session_store.start(body.topic, body.user_materials)
    session.review_required = True
    task_id = session.task.task_id
    try:
        outcome = ground_service.run_ground(body.topic, body.user_materials)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - task creation must not 500 on ground faults
        # Operation + type + call chain only: a Ground fault may carry connection
        # details or credentials in its message.
        log_exception(logger, f"ground integration for task {task_id}", exc)
        story_session_store.record_ground_failure(
            task_id,
            ["Ground 检索服务发生未预期异常，原因已记录日志；不伪造证据包。"],
            "ground_unexpected_error",
        )
        return story_session_store.snapshot(task_id)
    if outcome.succeeded:
        if _evidence_pack_store is None:
            logger.error(
                "evidence pack store not bound in story_router; cannot persist "
                "the pack for task %s", task_id,
            )
            story_session_store.record_ground_failure(
                task_id,
                ["Ground 检索成功，但 EvidencePack 存储未绑定，已按未完成处理。"],
                "evidence_store_not_bound",
            )
        else:
            try:
                _evidence_pack_store.put(outcome.pack)
            except EvidenceStoreError:
                story_session_store.record_ground_failure(
                    task_id, ["证据版本冲突，请核对资料后重新检索"], "pack_collision"
                )
                return story_session_store.snapshot(task_id)
            story_session_store.attach_ground(task_id, outcome.digest)
    else:
        logger.warning(
            "ground empty for task %s (error=%r); keeping GROUND stage",
            task_id, outcome.error,
        )
        story_session_store.record_ground_failure(
            task_id, outcome.digest.evidence_gaps, outcome.digest.retrieval_note
        )
    return story_session_store.snapshot(task_id)


@router.get("/{task_id}")
def read_story(task_id: str):
    return _call(lambda: story_session_store.snapshot(task_id))


class UnverifiedDraftRequest(BaseModel):
    """Trigger-only body; never client-supplies facts or verification status."""

    model_config = ConfigDict(extra="forbid")


@router.post("/{task_id}/draft")
def create_unverified_draft(task_id: str, body: Optional[UnverifiedDraftRequest] = None):
    """Explicit unverified creative draft when Ground has no evidence.

    Does not write an EvidencePack, does not advance the workflow stage and
    does not run Gate A. The response is always labelled UNVERIFIED_DRAFT.
    """
    from api import unverified_draft

    return _call(lambda: unverified_draft.generate_unverified_draft(story_session_store.get(task_id)))


class CandidateChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: str = Field(min_length=1)


class PlanSettings(JointConfirmation):
    expected_plan_revision: int = Field(ge=0, strict=True)


class RevisionRequest(UserPlanFeedback):
    expected_plan_revision: int = Field(ge=1, strict=True)


def _version(task_id, expected):
    state = story_session_store.machine.get(task_id)
    if state.stage != "PLAN" or state.plan_revision != expected:
        raise WorkflowError("plan", "方案版本或阶段已变化，请刷新任务")
    return state


def _settings(body):
    fields = body.model_dump(exclude={"expected_plan_revision"})
    for key in ("audience", "language"):
        fields[key] = fields[key].strip()
    # 2026-12-29：受众选填（用户决策）；必填仅 genre / language，platform 由前端强制选择。
    if not fields["language"] or fields["genre"] not in GENRES:
        raise WorkflowError("plan", "请选择内容形式和目标语言")
    return fields


@router.post("/{task_id}/plan")
def receive_plan(task_id: str, body: CandidateChoice):
    # Accept only an opaque choice, never a client-supplied verdict or draft.
    def choose():
        with story_session_store.lock:
            if story_session_store.get(task_id).planning:
                raise WorkflowError("plan", "方案正在更新")
            story_session_store.select_reviewed(task_id, body.candidate_id)
            return story_session_store.snapshot(task_id)
    return _call(choose)


@router.post("/{task_id}/plan/generate")
def generate_plan(task_id: str, body: PlanSettings):
    return _call(lambda: _review_directions(task_id, body))


@router.post("/{task_id}/feedback")
def feedback(task_id: str, body: RevisionRequest):
    return _call(lambda: _review_directions(task_id, body))


def _review_directions(task_id, body):
    """Draft outside the lock. Commit only to the unchanged session."""
    store = story_session_store
    feedback = isinstance(body, RevisionRequest)
    with store.lock:
        session = store.get(task_id)
        state = _version(task_id, body.expected_plan_revision)
        if session.planning:
            raise WorkflowError("plan", "同一任务已有方案在审查中")
        if not session.ground or store.evidence_pack_store is None:
            raise WorkflowError("stage", "缺少 Ground 证据包")
        ground = session.ground.model_copy(deep=True)
        pack = store.evidence_pack_store.get(ground.evidence_pack_id)
        if not pack.items:
            raise WorkflowError(EVIDENCE_GATE, "没有可用证据")
        before = session.task.model_copy(deep=True)
        task = before.model_copy(deep=True)
        if feedback:
            if not session.plan or not body.instruction.strip():
                raise WorkflowError("plan", "修订需要现有方案和修改意见")
            prior = session.plan.model_copy(deep=True)
            store.check_review(task_id)
            store.feedback_text(task_id, body.instruction)
        else:
            task = task.model_copy(update=_settings(body))
        if not feedback and session.plan and task != before:
            # A changed brief invalidates both gates before doing any work.
            store.machine.mark_plan_updated(task_id)
            session.joint_confirmed = False
            session.plan_update_pending = True
            session.plan = None
            session.selected = None
        revision = state.plan_revision
        session.directions.clear()
        session.planning = True

    try:
        def _plans():
            if feedback:
                return [plan_service.revise_plan(task, prior, body.instruction, ground, pack)]
            return [c.plan for c in plan_service.generate_plan_candidates(task, ground, pack)]

        # 规划模型偶发输出不合法 JSON / 网络抖动：严格重试一次，仍失败则原样
        # fail-closed，绝不伪造方案。
        try:
            plans = _plans()
        except plan_service.PlanServiceError as exc:
            if getattr(exc, "code", "") not in ("MODEL_OUTPUT_INVALID", "MODEL_CALL_FAILED"):
                raise
            logger.warning("plan generation retry after %s", exc.code)
            plans = _plans()

        # 模型偶发输出自创 target / 幻觉 evidence_id 时严格重试一次；仍失败的
        # 候选按模型错误单独剔除，不再拖垮整批结果：只要有一个候选可用就照常
        # 返回；全部失败时才把模型错误抛给用户（绝不把模型故障伪装成"证据不足"）。
        model_errors = []

        def _assess(plan):
            try:
                return gate_b_service.assess_candidate(task, plan, pack)
            except gate_b_service.GateBServiceError as exc:
                if getattr(exc, "code", "") not in ("MODEL_OUTPUT_INVALID", "MODEL_CALL_FAILED"):
                    raise
                try:
                    return gate_b_service.assess_candidate(task, plan, pack)
                except gate_b_service.GateBServiceError as retry_exc:
                    if getattr(retry_exc, "code", "") not in ("MODEL_OUTPUT_INVALID", "MODEL_CALL_FAILED"):
                        raise
                    model_errors.append(retry_exc)
                    return ("MODEL_ERROR", str(retry_exc), [], [])

        # 多候选的证据评估按候选并行执行（每次评估独立构建模型客户端，
        # 互不共享状态）；结果与 plans 顺序一一对应，SUFFICIENT 判定逻辑不变。
        if len(plans) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(len(plans), 3)) as pool:
                results = list(pool.map(_assess, plans))
        else:
            results = [_assess(plans[0])]
        usable = {}
        rejected = []
        for plan, result in zip(plans, results):
            if result[0] == "SUFFICIENT":
                usable[str(uuid4())] = ReviewedDirection(
                    task, plan.model_copy(deep=True), pack, revision, result
                )
            else:
                rejected.append(result[0])
        if not usable and model_errors:
            # 全部候选都因模型故障失败：如实报模型错误（可重试），
            # 不伪装成"证据不足"。
            raise model_errors[0]

        with store.lock:
            _version(task_id, revision)
            if (store.get(task_id) is not session or before != session.task
                    or session.ground != ground or store.evidence_pack_store is None
                    or store.evidence_pack_store.get(ground.evidence_pack_id) != pack):
                raise WorkflowError(EVIDENCE_GATE, "检查期间任务或证据已变更，请重新生成")
            session.directions = usable
            # 2026-12-29：附带证据索引（事实原文 + 来源），前端用它把 ev_ 哈希
            # 渲染成可读条目。只读投影，不改变任何门禁语义。
            evidence_index = [
                {"evidence_id": it.evidence_id, "source_id": it.source_id,
                 "statement": it.statement}
                for it in pack.items
            ]
            if feedback:
                status = {"status": "FAILED", "code": "EVIDENCE_INSUFFICIENT",
                          "message": "修订缺少充分依据，请补充资料或重新规划"}
                if usable:
                    store.select_reviewed(task_id, next(iter(usable)))
                    status = {"status": "SUCCEEDED", "plan_version": session.plan.version,
                              "evidence_pack_id": pack.evidence_pack_id}
                return {"feedback_recorded": True, "planner_update_pending": session.plan_update_pending,
                        "plan_revision": status, "task": store.snapshot(task_id),
                        "evidence_index": evidence_index}
            return {
                "candidates": [
                    {"candidate_id": key, "angle": item.plan.selected_angles[0],
                     "plan": item.plan.model_dump(mode="json"),
                     "evidence_status": "SUFFICIENT", "fact_verification_status": "NOT_VERIFIED"}
                    for key, item in usable.items()
                ],
                "task": store.snapshot(task_id),
                "rejected_statuses": rejected,
                "evidence_pack_id": pack.evidence_pack_id,
                "evidence_index": evidence_index,
                "note": "只展示有据方向" if usable else "没有证据充分的方向，请补充资料或缩小范围",
            }
    finally:
        with store.lock:
            session.planning = False


@router.post("/{task_id}/confirm")
def confirm(task_id: str, body: PlanSettings):
    def commit():
        with story_session_store.lock:
            _version(task_id, body.expected_plan_revision)
            story_session_store.check_review(task_id)
            story_session_store.confirm(task_id, JointConfirmation(**_settings(body)))
            return story_session_store.snapshot(task_id)
    return _call(commit)


class EnterCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_plan_revision: int = Field(ge=1, strict=True)


@router.post("/{task_id}/enter-create")
def enter_create(task_id: str, body: Optional[EnterCreateRequest] = None):
    return _call(lambda: _enter_create(task_id, body))


def _enter_create(task_id: str, body):
    with story_session_store.lock:
        if story_session_store.get(task_id).planning:
            raise WorkflowError("plan", "请等待方案检查结束")
        story_session_store.check_review(task_id)
        # Preserve the existing missing-review error. Never infer the version
        # displayed in a particular tab from the latest server state.
        if body is None:
            raise WorkflowError("plan", "缺少当前页面的方案版本，请刷新后重试")
        _version(task_id, body.expected_plan_revision)
        story_session_store.enter_create(task_id)
        return story_session_store.snapshot(task_id)


@router.post("/{task_id}/gate-b/check", deprecated=True)
def gate_b_check(task_id: str, body: Optional[GateBCheckRequest] = None):
    """Legacy saved-plan evidence trigger. Its wire response keeps the v1 vocabulary."""
    try:
        return _check_saved_plan(task_id, legacy=True)
    except HTTPException as exc:
        if not isinstance(exc.detail, dict):
            raise
        detail = dict(exc.detail, gate="B")
        # Keep diagnostic text unambiguous for v1 consumers too.
        if isinstance(detail.get("reason"), str):
            detail["reason"] = (detail["reason"].replace("Gate A", "evidence check")
                                .replace("Gate B", "joint confirmation"))
        detail["code"] = {
            "GATE_B_REQUIRED": "GATE_A_REQUIRED",
            "GATE_A_LIVE_DISABLED": "GATE_B_LIVE_DISABLED",
            "GATE_A_WRITE_REJECTED": "GATE_B_WRITE_REJECTED",
        }.get(detail.get("code"), detail.get("code"))
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc


@router.post("/{task_id}/gate-a/check")
def check_plan_evidence(task_id: str, body: Optional[GateBCheckRequest] = None):
    return _check_saved_plan(task_id, legacy=False)


def _check_saved_plan(task_id: str, *, legacy: bool):
    """Trigger the trusted Gate A evaluation of the CURRENT Plan (P0-2).

    Trigger only: the client cannot supply a status, a decision, a model name,
    or a reason. The service refuses (409) on an invalid/stale context and
    (503) when the evaluator is unavailable; in both cases nothing is written.
    """
    try:
        data = gate_b_service.run_gate_b_check(
            task_id, session_store=story_session_store
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={"gate": EVIDENCE_GATE, "code": "TASK_NOT_FOUND",
                    "reason": "story task not found"},
        ) from exc
    except gate_b_service.GateBServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"gate": JOINT_GATE if exc.code == "GATE_B_REQUIRED" else EVIDENCE_GATE,
                    "code": exc.code, "reason": str(exc)},
        ) from exc
    # The existing Python service still returns its v1 field. Do not expose
    # an evidence boolean under the new human-confirmation letter.
    if not legacy:
        data = dict(data)
        data["gate_a_passed"] = data.pop("gate_b_passed")
        data["gate_schema_version"] = GATE_SCHEMA_VERSION
    return {"ok": True, "data": data}


def _formal_http_status(code: str) -> int:
    if code == "TASK_NOT_FOUND":
        return 404
    if code in {"MODEL_EXECUTION_FAILED", "MODEL_UNAVAILABLE"}:
        return 503
    if code.startswith("FORMAL_") and "WRITE_FAILED" in code:
        return 500
    if code.startswith("FORMAL_"):
        return 500
    return 409


@router.post("/{task_id}/create")
def create_formal_story(task_id: str, body: FormalCreateRequest = FormalCreateRequest()):
    """Trigger formal Create from server-side confirmed context only.

    The endpoint accepts no generation parameters. Client-provided Plan,
    EvidencePack, Gate state, drafts, version IDs or Claims are never read.
    """
    if (_content_version_store is None or _claim_store is None
            or _claim_extractor is None or _evidence_pack_store is None):
        raise HTTPException(
            status_code=503,
            detail={"gate": "create", "code": "FORMAL_CREATE_UNAVAILABLE",
                    "reason": "formal Create dependencies are not bound"},
        )
    from api.create_service import ContentMasterError, CreateContextError, create_formal_task

    try:
        data = create_formal_task(
            task_id,
            session_store=story_session_store,
            version_store=_content_version_store,
            claim_store=_claim_store,
            claim_extractor=_claim_extractor,
            audit_store=_generation_audit_store,
        )
        return {"ok": True, "data": data}
    except (ContentMasterError, CreateContextError) as exc:
        detail = {"gate": "create", "code": exc.code, "reason": exc.reason}
        if getattr(exc, "diagnostic_id", None):
            detail["diagnostic_id"] = exc.diagnostic_id
        raise HTTPException(
            status_code=_formal_http_status(exc.code),
            detail=detail,
        ) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={"gate": "create", "code": "TASK_NOT_FOUND", "reason": "story task not found"},
        ) from exc
