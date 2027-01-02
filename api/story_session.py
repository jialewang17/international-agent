"""Plan-centered session contracts, no model calls or invented evidence.

In-memory prototype. Existing EvidencePack/Claim/ContentVersion stores remain
canonical, and the existing /api/posts/approve is authoritative for Gate C.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
from typing import Dict, List, Optional, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from api.gate_contract import EVIDENCE_GATE, GATE_SCHEMA_VERSION, JOINT_GATE
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from api.schemas import GateDecision, Source, EvidencePack, EvidenceItem
from api.workflow import WorkflowError, WorkflowStateMachine, workflow_state_machine

GENRES = frozenset({"post", "news", "feature", "indepth", "script"})


class PlanGuardError(WorkflowError):
    """Version/concurrency guard rejected a Gate A write (nothing was written).

    Subclasses :class:`WorkflowError` so every existing ``except WorkflowError``
    keeps working; ``code`` is the machine-readable reason the Gate A service
    surfaces to the HTTP layer.
    """

    def __init__(self, code: str, reason: str):
        super().__init__(EVIDENCE_GATE, reason)
        self.code = code


class StoryTaskNotFound(KeyError):
    """Requested story task does not exist (e.g. session lost after a restart).

    A dedicated type instead of a bare ``KeyError`` so the HTTP layer can answer
    404 without logging it as an internal error — a stale task id is an expected
    client state, not a fault. Subclasses ``KeyError`` so every existing
    ``except KeyError`` handler keeps working unchanged.
    """

    def __init__(self, task_id: str):
        super().__init__("story task not found")
        self.task_id = task_id



class DraftTaskContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = ""
    topic: str = Field(min_length=1)
    user_materials: str = ""
    audience: Optional[str] = None
    audience_knowledge: Literal["none", "limited", "some", "expert", "unknown"] = "unknown"
    genre: Optional[str] = None
    language: Optional[str] = None
    platform: Optional[str] = None
    user_requirements: str = ""


class StorySuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    rationale: str = ""
    evidence_ids: List[str] = Field(default_factory=list)
    evidence_status: Literal["PRELIMINARY", "VERIFIED", "MISSING", "NOT_EVALUATED"] = "NOT_EVALUATED"


class GroundDigest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_pack_id: Optional[str] = None
    source_ids: List[str] = Field(default_factory=list)
    evidence_ids: List[str] = Field(default_factory=list)
    suggestions: List[StorySuggestion] = Field(default_factory=list)
    evidence_gaps: List[str] = Field(default_factory=list)
    retrieval_note: str = ""
    # P0-1: verbatim projection of the canonical EvidencePack sources so the
    # frontend can render real source cards. Never fabricated; spans stay [].
    sources: List[Source] = Field(default_factory=list)
    # 2026-12-29：只读证据投影（事实原文），供前端「故事证据」页把 ev_ 哈希
    # 渲染为可读条目；刷新页面后依然可用。spans 不投影（恒 []）。
    evidence_items: List[EvidenceItem] = Field(default_factory=list)


class StorySection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    purpose: str = ""
    evidence_ids: List[str] = Field(default_factory=list)
    fact_gaps: List[str] = Field(default_factory=list)


class NarrativePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = 0
    title: str = Field(min_length=1)
    central_message: str = ""
    selected_angles: List[str] = Field(default_factory=list)
    excluded_angles: List[str] = Field(default_factory=list)
    sections: List[StorySection] = Field(default_factory=list)
    evidence_gaps: List[str] = Field(default_factory=list)
    planning_status: Literal["DRAFT", "EVIDENCE_REFRESH_REQUIRED", "READY_FOR_REVIEW"] = "DRAFT"


class UserPlanFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(min_length=1)


class JointConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 2026-12-29：受众改为选填（用户决策）；必填仅 genre / language，platform 由前端强制选择。
    audience: str = ""
    genre: str = Field(min_length=1)
    language: str = Field(min_length=1)
    audience_knowledge: Literal["none", "limited", "some", "expert", "unknown"] = "unknown"
    platform: Optional[str] = None
    user_requirements: str = ""


@dataclass(frozen=True)
class ReviewedDirection:
    """Private server snapshot. Never deserialize this from a client."""
    task: DraftTaskContext
    plan: NarrativePlan
    pack: EvidencePack
    base_revision: int
    result: tuple


@dataclass
class StorySession:
    task: DraftTaskContext
    ground: Optional[GroundDigest] = None
    plan: Optional[NarrativePlan] = None
    feedback: List[str] = field(default_factory=list)
    joint_confirmed: bool = False
    plan_update_pending: bool = False
    # P0-1: truthful Ground failure info while ``ground`` is still None.
    # Only meaningful in the GROUND stage; never fakes a completed Ground.
    ground_gaps: List[str] = field(default_factory=list)
    ground_note: str = ""
    # Formal HTTP tasks use candidate review. Existing direct store adapters
    # retain their separate, saved-plan evaluation contract.
    review_required: bool = False
    directions: Dict[str, ReviewedDirection] = field(default_factory=dict)
    selected: Optional[ReviewedDirection] = None
    review_history: Dict[int, ReviewedDirection] = field(default_factory=dict)
    planning: bool = False

    def require_current_review(self, state, pack):
        checked = self.selected
        if (state.gate_schema_version != GATE_SCHEMA_VERSION
                or checked is None or checked.result[0] != "SUFFICIENT"
                or self.plan is None or self.plan_update_pending
                or checked.base_revision + 1 != state.plan_revision
                or checked.plan.model_copy(update={"version": state.plan_revision}) != self.plan
                or checked.task != self.task or checked.pack != pack
                or not self.ground or self.ground.evidence_pack_id != pack.evidence_pack_id
                or state.evidence_checked_revision != state.plan_revision
                or state.evidence_checked_pack_id != pack.evidence_pack_id
                or state.evidence_status != "SUFFICIENT"
                or EVIDENCE_GATE not in state.gates or state.gates[EVIDENCE_GATE].decided_by != "system"
                or state.gates[EVIDENCE_GATE].gate != EVIDENCE_GATE
                or state.gates[EVIDENCE_GATE].decision != "passed"):
            raise PlanGuardError("STALE_REVIEW", "方案、任务设置或证据已变更，请重新生成方向")



class StorySessionStore:
    def __init__(self, state_machine: Optional[WorkflowStateMachine] = None,
                 evidence_pack_store: Optional[EvidencePackStore] = None):
        self.machine = state_machine or workflow_state_machine
        self._sessions: Dict[str, StorySession] = {}
        self.evidence_pack_store = evidence_pack_store
        # P0-2: one re-entrant lock guards every Plan/Gate mutation so a
        # trusted evaluator can take a consistent snapshot and write back a
        # verdict that is provably about the same plan revision.
        self._lock = RLock()
        # P0-2 final patch: in-memory reservation set preventing two
        # concurrent Gate A evaluations of the same task from both reaching
        # the (billable) model. Never persisted; never blocks the lock.
        self._gate_b_inflight: set[str] = set()
        # S1-1B: one in-flight formal content-master generation per task.
        # The token proves ownership so a late release cannot free another run.
        self._generation_inflight: Dict[str, str] = {}

    @property
    def lock(self) -> RLock:
        """The store-wide mutation lock (hold briefly; never across a model call)."""
        return self._lock

    def reserve_generation(self, task_id: str) -> str:
        """Reserve one formal generation slot for a task; fail closed on overlap."""
        with self._lock:
            if task_id not in self._sessions or not self.machine.has(task_id):
                raise WorkflowError("task", "Story Task does not exist")
            if task_id in self._generation_inflight:
                raise WorkflowError("create", "a formal generation is already in flight")
            token = str(uuid4())
            self._generation_inflight[task_id] = token
            return token

    def release_generation(self, task_id: str, token: str) -> None:
        """Release only the caller's own reservation; never free another run."""
        with self._lock:
            if self._generation_inflight.get(task_id) == token:
                self._generation_inflight.pop(task_id, None)

    def assert_generation_reservation(self, task_id: str, token: str) -> None:
        """Verify this operation still owns the per-task generation slot."""
        with self._lock:
            if self._generation_inflight.get(task_id) != token:
                raise WorkflowError("create", "formal generation reservation is no longer held")


    def bind_evidence_pack_store(self, store: EvidencePackStore) -> None:
        """Bind the shared canonical EvidencePack store (P0-1).

        attach_ground refuses to trust any evidence_pack_id it cannot verify
        against this store; fail closed if no store is bound.
        """
        self.evidence_pack_store = store

    def exists(self, task_id: str) -> bool:
        return task_id in self._sessions

    def start(self, topic: str, user_materials: str = "", task_id: Optional[str] = None) -> StorySession:
        task_id = task_id or str(uuid4())
        if task_id in self._sessions:
            raise WorkflowError("task", "story session already exists")
        task = DraftTaskContext(task_id=task_id, topic=topic.strip(), user_materials=user_materials)
        self.machine.start(task_id)
        self.machine.get(task_id).formal = True
        self.machine.advance(task_id, "GROUND")
        session = StorySession(task=task)
        self._sessions[task_id] = session
        return session

    def get(self, task_id: str) -> StorySession:
        try:
            return self._sessions[task_id]
        except KeyError as exc:
            raise StoryTaskNotFound(task_id) from exc

    def attach_ground(self, task_id: str, digest: GroundDigest) -> StorySession:
        """Call from Ground integration only (not user-supplied evidence).

        P0-1: the digest must reference an EvidencePack that actually exists
        in the bound canonical store. A bare non-empty string is no longer
        accepted; a missing/unbound store fails closed.
        """
        session = self.get(task_id)
        state = self.machine.get(task_id)
        if state.stage != "GROUND":
            raise WorkflowError("stage", "Ground can only be attached in GROUND")
        if not digest.evidence_pack_id:
            raise WorkflowError(
                EVIDENCE_GATE, "Ground digest must reference a canonical EvidencePack"
            )
        if self.evidence_pack_store is None:
            raise WorkflowError(
                EVIDENCE_GATE, "evidence pack store not bound; cannot verify EvidencePack"
            )
        try:
            self.evidence_pack_store.get(digest.evidence_pack_id)
        except EvidenceStoreError as exc:
            raise WorkflowError(
                EVIDENCE_GATE,
                f"evidence_pack_id {digest.evidence_pack_id} does not exist "
                "in the canonical store; refusing to attach Ground",
            ) from exc
        session.ground = digest
        session.ground_gaps = []
        session.ground_note = ""
        self.machine.advance(task_id, "PLAN")
        return session

    def record_ground_failure(self, task_id: str, gaps: List[str],
                              note: str = "") -> StorySession:
        """Record a real, empty Ground outcome. Task stays in GROUND.

        This does NOT attach a digest, does NOT advance the stage, and does
        NOT create any evidence: it only stores the truthful gaps so the UI
        can show why Plan is blocked.
        """
        session = self.get(task_id)
        state = self.machine.get(task_id)
        if state.stage != "GROUND":
            raise WorkflowError("stage", "Ground failure can only be recorded in GROUND")
        session.ground_gaps = list(gaps or [])
        session.ground_note = note or ""
        return session

    def save_plan(self, task_id: str, plan: NarrativePlan) -> StorySession:
        """Store a planner result, without claiming its facts have been verified."""
        with self._lock:
            session = self.get(task_id)
            if session.ground is None:
                raise WorkflowError("stage", "Ground summary is required before Plan")
            state = self.machine.mark_plan_updated(task_id)
            session.directions.clear()
            session.selected = None
            session.plan = plan.model_copy(deep=True, update={"version": state.plan_revision})
            session.joint_confirmed = False
            session.plan_update_pending = False
            return session

    def feedback_text(self, task_id: str, instruction: str) -> StorySession:
        """Record a user instruction. A real planner must produce the revised Plan."""
        with self._lock:
            session = self.get(task_id)
            if self.machine.get(task_id).stage != "PLAN":
                raise WorkflowError("stage", "feedback is allowed only in PLAN")
            if not instruction.strip():
                raise ValueError("feedback must not be empty")
            session.directions.clear()
            session.selected = None
            session.feedback.append(instruction.strip())
            session.plan_update_pending = True
            session.joint_confirmed = False
            self.machine.mark_plan_updated(task_id)
            session.plan = None  # only a new planner result may resolve pending feedback
            return session

    def select_reviewed(self, task_id: str, key: str) -> StorySession:
        with self._lock:
            session = self.get(task_id)
            state = self.machine.get(task_id)
            item = session.directions.get(key)
            if (item is None or item.task.task_id != task_id or item.result[0] != "SUFFICIENT"
                    or item.base_revision != state.plan_revision or not session.ground
                    or session.task.topic != item.task.topic
                    or session.task.user_materials != item.task.user_materials
                    or session.ground.evidence_pack_id != item.pack.evidence_pack_id
                    or self.evidence_pack_store is None
                    or self.evidence_pack_store.get(item.pack.evidence_pack_id) != item.pack):
                raise PlanGuardError("STALE_CANDIDATE", "候选方向已过期，请重新生成")
            self.save_plan(task_id, item.plan)
            session.task = item.task.model_copy(deep=True)
            self.record_trusted_evidence_check(
                task_id, item.result[0], item.result[1],
                expected_plan_revision=state.plan_revision,
                expected_evidence_pack_id=item.pack.evidence_pack_id,
                require_not_evaluated=True,
            )
            session.selected = item
            session.review_history[state.plan_revision] = item
            session.review_required = True
            return session

    def check_review(self, task_id):
        session = self.get(task_id)
        if not session.ground or self.evidence_pack_store is None:
            raise PlanGuardError("GROUND_MISSING", "任务缺少证据包")
        pack = self.evidence_pack_store.get(session.ground.evidence_pack_id)
        session.require_current_review(self.machine.get(task_id), pack)

    def confirm(self, task_id: str, confirmation: JointConfirmation) -> StorySession:
        with self._lock:
            session = self.get(task_id)
            if session.plan is None or session.plan_update_pending:
                raise WorkflowError(JOINT_GATE, "new Narrative Plan required after feedback")
            if confirmation.genre not in GENRES:
                raise WorkflowError(JOINT_GATE, "unsupported genre; explicit choice required")
            if not confirmation.language.strip():
                raise WorkflowError(JOINT_GATE, "language is required")
            if session.joint_confirmed:
                raise WorkflowError(JOINT_GATE, "this Plan revision has already been confirmed")
            updated = session.task.model_copy(update={
                "audience": confirmation.audience.strip(),
                "genre": confirmation.genre,
                "language": confirmation.language.strip(),
                "platform": confirmation.platform,
                "audience_knowledge": confirmation.audience_knowledge,
                "user_requirements": confirmation.user_requirements,
            })
            if session.review_required:
                self.check_review(task_id)
                if session.planning or updated != session.task:
                    raise WorkflowError(JOINT_GATE, "任务设置已变化，请重新生成并选择方向")
            session.task = updated
            session.directions.clear()
            self.machine.allow_joint_confirmation(task_id)
            self.machine.decide_gate(task_id, GateDecision(
                gate=JOINT_GATE, decision="approved", reason="Task Context + Narrative Plan jointly confirmed",
                decided_by="user",
            ))
            session.joint_confirmed = True
            return session

    def record_trusted_evidence_check(
        self,
        task_id: str,
        status: str,
        reason: str = "",
        *,
        expected_plan_revision: Optional[int] = None,
        expected_evidence_pack_id: Optional[str] = None,
        require_not_evaluated: bool = False,
    ) -> StorySession:
        """Internal-only. Do not call on raw user-provided status or source count.

        Only a trusted Ground/semantic-evaluator can say SUFFICIENT for the
        *current* Narrative Plan. Semantic support must not be guessed.

        P0-2: the optional keyword guards make the write provably about the
        revision that was evaluated. All checks run inside the store lock, so
        a Plan edited during a model call can never inherit the old verdict.
        Existing positional calls keep working unchanged.
        """
        with self._lock:
            session = self.get(task_id)
            state = self.machine.get(task_id)
            if state.stage != "PLAN":
                raise PlanGuardError(
                    "STAGE_INVALID",
                    "evidence assessment write is only accepted in PLAN",
                )
            # Version guards run first: a plan replaced/edited during the
            # evaluation must report STALE_PLAN, not a generic "missing plan".
            if expected_plan_revision is not None:
                if state.plan_revision != expected_plan_revision:
                    raise PlanGuardError(
                        "STALE_PLAN",
                        "plan revision changed during evaluation: expected "
                        f"{expected_plan_revision}, found {state.plan_revision}",
                    )
                if session.plan is None or session.plan.version != state.plan_revision:
                    raise PlanGuardError(
                        "STALE_PLAN",
                        "session plan version no longer matches the workflow revision",
                    )
            if session.plan is None:
                raise PlanGuardError(
                    "PLAN_MISSING", "no saved Narrative Plan to assess"
                )
            if session.plan_update_pending:
                raise PlanGuardError(
                    "PLAN_UPDATE_PENDING",
                    "plan is being revised; refusing to write a stale verdict",
                )
            if expected_evidence_pack_id is not None:
                current_pack_id = (
                    session.ground.evidence_pack_id if session.ground else None
                )
                if current_pack_id != expected_evidence_pack_id:
                    raise PlanGuardError(
                        "STALE_EVIDENCE_PACK",
                        "attached EvidencePack changed during evaluation",
                    )
            if require_not_evaluated and (
                state.evidence_checked_revision == state.plan_revision
                and state.evidence_status != "NOT_EVALUATED"
            ):
                raise PlanGuardError(
                    "ALREADY_EVALUATED",
                    "this plan revision already has an evidence verdict: "
                    f"{state.evidence_status}",
                )
            if status == "SUFFICIENT" and (not session.ground or not session.ground.evidence_pack_id):
                raise WorkflowError(EVIDENCE_GATE, "a canonical EvidencePack is required")
            self.machine.set_evidence_status(task_id, status, reason)
            # P0-1A: bind the verdict to the exact canonical EvidencePack only
            # when a trusted caller explicitly supplied both guards. Legacy
            # positional/partial calls remain valid but produce no formal
            # Create binding.
            if (expected_plan_revision is not None
                    and expected_evidence_pack_id is not None):
                state.evidence_checked_pack_id = expected_evidence_pack_id
            return session

    def reserve_gate_b_evaluation(
        self,
        task_id: str,
        *,
        expected_plan_revision: int,
        expected_evidence_pack_id: str,
    ) -> None:
        """防止同一任务同时进行多次 Gate A 模型调用。"""
        with self._lock:
            session = self.get(task_id)
            state = self.machine.get(task_id)

            if state.stage != "PLAN":
                raise PlanGuardError(
                    "STAGE_INVALID",
                    "Gate A evaluation requires PLAN stage",
                )

            if (
                state.plan_revision != expected_plan_revision
                or session.plan is None
                or session.plan.version != expected_plan_revision
                or session.plan_update_pending
            ):
                raise PlanGuardError(
                    "STALE_PLAN",
                    "Plan changed before evaluation reservation",
                )

            if (
                not session.joint_confirmed
                or state.confirmed_plan_revision != expected_plan_revision
            ):
                raise PlanGuardError(
                    "GATE_B_REQUIRED",
                    "Current Plan is not jointly confirmed",
                )

            current_pack_id = (
                session.ground.evidence_pack_id
                if session.ground else None
            )
            if current_pack_id != expected_evidence_pack_id:
                raise PlanGuardError(
                    "STALE_EVIDENCE_PACK",
                    "EvidencePack changed before evaluation",
                )

            if (
                state.evidence_checked_revision == state.plan_revision
                and state.evidence_status != "NOT_EVALUATED"
            ):
                raise PlanGuardError(
                    "ALREADY_EVALUATED",
                    "Current Plan already has a Gate A verdict",
                )

            if task_id in self._gate_b_inflight:
                raise PlanGuardError(
                    "EVALUATION_IN_PROGRESS",
                    "Gate A evaluation is already running",
                )

            self._gate_b_inflight.add(task_id)

    def release_gate_b_evaluation(
        self,
        task_id: str,
    ) -> None:
        """无论模型成功失败，都允许释放评估预约。"""
        with self._lock:
            self._gate_b_inflight.discard(task_id)

    def enter_create(self, task_id: str) -> StorySession:
        """Move PLAN -> CREATE, delegating the gate checks to the workflow.

        The session-level ``joint_confirmed`` flag is only a fast, readable
        precondition. The authoritative checks live in
        :meth:`WorkflowStateMachine.advance`, which calls ``_require_ready``:
        Gate B must be PASS *and* bound to the current plan revision, and
        Gate A must be PASS with ``evidence_status == SUFFICIENT`` *and* bound
        to the same revision. Keeping the checks in one place means a client
        cannot bypass Gate A here, and there is no second, drifting copy of
        the gate semantics.
        """
        with self._lock:
            session = self.get(task_id)
            if not session.joint_confirmed:
                raise WorkflowError(JOINT_GATE, "joint confirmation missing")
            if session.review_required:
                self.check_review(task_id)
            self.machine.advance(task_id, "CREATE")
            return session

    def snapshot(self, task_id: str) -> dict:
        with self._lock:
            return self._snapshot_locked(task_id)

    def _snapshot_locked(self, task_id: str) -> dict:
        session = self.get(task_id)
        state = self.machine.get(task_id)
        return {
            "task": session.task.model_dump(),
            "ground": session.ground.model_dump() if session.ground else None,
            "ground_gaps": list(session.ground_gaps),
            "ground_note": session.ground_note,
            "plan": session.plan.model_dump() if session.plan else None,
            "feedback": list(session.feedback),
            "joint_confirmed": session.joint_confirmed,
            "plan_update_pending": session.plan_update_pending,
            "workflow": {
                "gate_schema_version": state.gate_schema_version,
                "task_id": state.task_id,
                "stage": state.stage,
                "status": state.status,
                "reason": state.reason,
                "plan_revision": state.plan_revision,
                "confirmed_plan_revision": state.confirmed_plan_revision,
                "evidence_status": state.evidence_status,
                # Version binding for Gate A: lets the client verify that a
                # verdict still belongs to the current Plan revision (read-only
                # projection of the state machine field; never client-writable).
                "evidence_checked_revision": state.evidence_checked_revision,
                "evidence_checked_pack_id": state.evidence_checked_pack_id,
                "formal": state.formal,
                "formal_master_version_id": state.formal_master_version_id,
                "formal_target_version_id": state.formal_target_version_id,
                "formal_plan_revision": state.formal_plan_revision,
                "formal_evidence_pack_id": state.formal_evidence_pack_id,
                "gates": {key: value.model_dump(mode="json") for key, value in state.gates.items()},
            },
        }


story_session_store = StorySessionStore()
