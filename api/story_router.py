"""HTTP surface for the Plan-centred Story Task flow.

Endpoints cover the stages that are actually implemented: task creation with
the deterministic Ground chain, Plan generation/revision, Gate A confirmation,
``enter-create`` (which delegates Gate A/B enforcement to the workflow state
machine) and the trusted Gate B check.

Create itself is **not** implemented here: the legacy composer does not consume
the confirmed plan or the Ground pack, so ``POST /api/posts/generate`` refuses a
real Story Task with 409 instead of binding content to the wrong evidence.

Ground (P0-1) runs ``api/ground_service.py`` after the session is created.
Success attaches a real EvidencePack stored in the shared canonical store and
advances to PLAN; an empty result keeps the task in GROUND with truthful gaps.
It never writes ``evidence_status``, never touches Gate B, and never fakes
completion.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ConfigDict

from api import gate_b_service
from api import ground_service
from api import plan_service
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from api.http_errors import log_exception
from api.story_session import (
    JointConfirmation, NarrativePlan, UserPlanFeedback, story_session_store,
)
from api.workflow import WorkflowError

logger = logging.getLogger("chinastory.story_router")

router = APIRouter(prefix="/api/story-tasks", tags=["story-workflow"])

#: Bound by api/main.py to the *shared* canonical EvidencePackStore so packs
#: built here are visible to Coverage/Binding/Claim paths. Not bound in
#: standalone test apps, where tests must bind their own store explicitly.
_evidence_pack_store: Optional[EvidencePackStore] = None


def bind_evidence_pack_store(store: EvidencePackStore) -> None:
    global _evidence_pack_store
    _evidence_pack_store = store


class StoryStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1)
    user_materials: str = ""


class GateBCheckRequest(BaseModel):
    """Trigger-only body: Gate B status is never client-supplied.

    ``extra="forbid"`` makes ``{"status": "SUFFICIENT"}`` a 422 instead of
    silently ignoring the field and still spending a model call.
    """

    model_config = ConfigDict(extra="forbid")


def _call(action):
    try:
        return {"ok": True, "data": action()}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="story task not found") from exc
    except (ValueError, WorkflowError) as exc:
        raise HTTPException(status_code=409, detail={"gate": getattr(exc, "gate", "input"), "reason": str(exc)}) from exc


@router.post("")
def start_story(body: StoryStartRequest):
    return _call(lambda: _start(body))


def _start(body: StoryStartRequest):
    session = story_session_store.start(body.topic, body.user_materials)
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
            _evidence_pack_store.put(outcome.pack)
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


@router.post("/{task_id}/plan")
def receive_plan(task_id: str, body: NarrativePlan):
    # A draft Plan is not a factual claim, and does not mark evidence sufficient.
    return _call(lambda: _save_plan(task_id, body))


def _save_plan(task_id: str, body: NarrativePlan):
    story_session_store.save_plan(task_id, body)
    return story_session_store.snapshot(task_id)


@router.post("/{task_id}/plan/generate")
def generate_plan(task_id: str):
    """P0-2: real model plan generation from task + attached Ground pack.

    Returns 2–3 distinct DRAFT candidates (never stored as the plan). Model
    unavailable / bad output -> explicit 503 with a machine-readable code;
    this endpoint never fabricates a plan.
    """
    try:
        return _call(lambda: _generate_plan(task_id))
    except HTTPException:
        raise
    except plan_service.PlanServiceError as exc:
        raise HTTPException(
            status_code=503,
            detail={"gate": "plan", "code": exc.code, "reason": str(exc)},
        )


def _generate_plan(task_id: str):
    session = story_session_store.get(task_id)
    state = story_session_store.machine.get(task_id)
    if state.stage != "PLAN":
        raise WorkflowError(
            "stage", "Plan generation requires the PLAN stage (complete Ground first)"
        )
    if not session.ground or not session.ground.evidence_pack_id:
        raise WorkflowError(
            "stage", "Plan generation requires an attached Ground EvidencePack"
        )
    if _evidence_pack_store is None:
        raise WorkflowError("stage", "evidence pack store not bound")
    try:
        pack = _evidence_pack_store.get(session.ground.evidence_pack_id)
    except EvidenceStoreError as exc:
        raise WorkflowError(
            "stage", f"attached EvidencePack no longer exists: {exc}"
        ) from exc
    candidates = plan_service.generate_plan_candidates(session.task, session.ground, pack)
    return {
        "candidates": [c.model_dump(mode="json") for c in candidates],
        "evidence_pack_id": pack.evidence_pack_id,
        "note": "候选方向为草稿提案；只有保存（POST /plan）后才有真实版本号。",
    }


@router.post("/{task_id}/feedback")
def feedback(task_id: str, body: UserPlanFeedback):
    return _call(lambda: _feedback(task_id, body.instruction))


def _feedback(task_id: str, instruction: str):
    session = story_session_store.get(task_id)
    prior_plan = session.plan  # captured before feedback_text invalidates it
    story_session_store.feedback_text(task_id, instruction)

    # P0-2: attempt a REAL model revision. Recording the feedback is NOT the
    # same as revising the plan: the response distinguishes the two, and on
    # failure the plan stays invalidated (planner_update_pending=True).
    revision: dict = {"status": "SKIPPED", "reason": "no prior plan to revise"}
    if prior_plan is not None:
        if session.ground and session.ground.evidence_pack_id and _evidence_pack_store is not None:
            try:
                pack = _evidence_pack_store.get(session.ground.evidence_pack_id)
                revised = plan_service.revise_plan(
                    session.task, prior_plan, instruction, session.ground, pack
                )
                story_session_store.save_plan(task_id, revised)
                state = story_session_store.machine.get(task_id)
                revision = {
                    "status": "SUCCEEDED",
                    "plan_version": state.plan_revision,
                    "evidence_pack_id": pack.evidence_pack_id,
                }
            except EvidenceStoreError as exc:
                revision = {"status": "FAILED", "code": "NO_EVIDENCE_PACK",
                            "message": str(exc)}
            except plan_service.PlanServiceError as exc:
                logger.warning(
                    "plan revision failed for task %s (%s, %s)",
                    task_id, exc.code, type(exc).__name__,
                )
                revision = {"status": "FAILED", "code": exc.code, "message": str(exc)}
        else:
            revision = {"status": "FAILED", "code": "NO_GROUND",
                        "message": "任务缺少已回填的 Ground EvidencePack，无法修订"}

    snapshot = story_session_store.snapshot(task_id)
    # Do not pretend feedback text was interpreted into a new Plan by an LLM
    # unless the real revision actually succeeded.
    return {"feedback_recorded": True,
            "planner_update_pending": snapshot["plan_update_pending"],
            "plan_revision": revision,
            "task": snapshot}


@router.post("/{task_id}/confirm")
def confirm(task_id: str, body: JointConfirmation):
    return _call(lambda: _confirm(task_id, body))


def _confirm(task_id: str, body: JointConfirmation):
    story_session_store.confirm(task_id, body)
    return story_session_store.snapshot(task_id)


@router.post("/{task_id}/enter-create")
def enter_create(task_id: str):
    return _call(lambda: _enter_create(task_id))


def _enter_create(task_id: str):
    story_session_store.enter_create(task_id)
    return story_session_store.snapshot(task_id)


@router.post("/{task_id}/gate-b/check")
def gate_b_check(task_id: str, body: Optional[GateBCheckRequest] = None):
    """Trigger the trusted Gate B evaluation of the CURRENT Plan (P0-2).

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
            detail={"gate": "B", "code": "TASK_NOT_FOUND",
                    "reason": "story task not found"},
        ) from exc
    except gate_b_service.GateBServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"gate": "B", "code": exc.code, "reason": str(exc)},
        ) from exc
    return {"ok": True, "data": data}
