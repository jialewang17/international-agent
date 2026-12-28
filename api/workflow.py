"""Six-stage state machine for Plan-centered, single task confirmation.

This remains in memory, compatible with the existing GateDecision model.
The /api/posts/approve endpoint and its persisted HumanReviewStore are the
*authoritative* Gate C approval; the workflow's C flag is only a stage marker.
"""
from dataclasses import dataclass, field
from threading import RLock
from typing import Dict, Optional

from api.gate_contract import APPROVAL_GATE, EVIDENCE_GATE, GATE_SCHEMA_VERSION, JOINT_GATE
from api.schemas import GateDecision

STAGES = ("DEFINE", "GROUND", "PLAN", "CREATE", "REVISE_AUDIT", "APPROVE")
GATE_STAGE = {EVIDENCE_GATE: "PLAN", JOINT_GATE: "PLAN", APPROVAL_GATE: "REVISE_AUDIT"}
PASS_DECISIONS = frozenset({"approved", "passed", "clear", "ok"})
BLOCK_DECISIONS = frozenset({"blocked", "rejected", "deny", "denied"})
FORMAL_COMMIT_LOCK = RLock()

EVIDENCE_STATUSES = frozenset({
    "NOT_EVALUATED", "SUFFICIENT", "PARTIAL", "MISSING_CRITICAL", "CONFLICT",
    "RETRIEVAL_EXHAUSTED",
})


@dataclass
class WorkflowState:
    task_id: str
    stage: str = "DEFINE"
    gates: Dict[str, GateDecision] = field(default_factory=dict)
    status: str = "active"
    reason: str = ""
    plan_revision: int = 0
    confirmed_plan_revision: int = -1
    evidence_checked_revision: int = -1
    evidence_checked_pack_id: Optional[str] = None
    evidence_status: str = "NOT_EVALUATED"
    # S1-1D formal Story Task state. Legacy workflow tasks keep formal=False.
    formal: bool = False
    formal_master_version_id: Optional[str] = None
    formal_target_version_id: Optional[str] = None
    formal_plan_revision: Optional[int] = None
    formal_evidence_pack_id: Optional[str] = None
    confirmation_ready: bool = False
    gate_schema_version: int = field(default=GATE_SCHEMA_VERSION, init=False)


class WorkflowError(ValueError):
    def __init__(self, gate: str, reason: str):
        self.gate, self.reason = gate, reason
        super().__init__(reason)


class GateActorError(WorkflowError):
    """A gate record has an actor from the wrong role or schema."""


class WorkflowStateMachine:
    def __init__(self):
        self._states: Dict[str, WorkflowState] = {}

    def start(self, task_id: str) -> WorkflowState:
        if not task_id.strip():
            raise WorkflowError("task", "task_id is required")
        if task_id in self._states:
            raise WorkflowError("task", "task already exists; cannot reset decisions")
        state = WorkflowState(task_id=task_id)
        self._states[task_id] = state
        return state

    def get(self, task_id: str) -> WorkflowState:
        if task_id not in self._states:
            raise KeyError(task_id)
        return self._states[task_id]

    def has(self, task_id: str) -> bool:
        return task_id in self._states

    def mark_plan_updated(self, task_id: str) -> WorkflowState:
        state = self.get(task_id)
        if state.stage != "PLAN":
            raise WorkflowError("stage", "plan can only be edited at PLAN")
        state.plan_revision += 1
        state.confirmed_plan_revision = -1
        state.confirmation_ready = False
        state.gates.pop(JOINT_GATE, None)
        state.gates.pop(EVIDENCE_GATE, None)
        state.evidence_checked_revision = -1
        state.evidence_checked_pack_id = None
        state.evidence_status = "NOT_EVALUATED"
        state.formal_master_version_id = None
        state.formal_target_version_id = None
        state.formal_plan_revision = None
        state.formal_evidence_pack_id = None
        state.status, state.reason = "active", ""
        return state

    def set_evidence_status(self, task_id: str, status: str, reason: str = "") -> WorkflowState:
        """Trusted Ground/evaluator integration only; do not expose as public write API.

        SUFFICIENT must be the result of a real content/evidence assessment,
        not just a count of retrieved sources. A Plan revision invalidates it.
        """
        state = self.get(task_id)
        if state.stage not in {"GROUND", "PLAN"}:
            raise WorkflowError(EVIDENCE_GATE, "evidence assessment is only accepted in GROUND or PLAN")
        if status not in EVIDENCE_STATUSES:
            raise WorkflowError(EVIDENCE_GATE, f"unknown evidence status: {status}")
        state.evidence_status = status
        # Any new verdict invalidates the previous verdict's pack binding;
        # only a trusted caller that supplies both revision and pack may
        # re-bind it after this call returns.
        state.evidence_checked_pack_id = None
        state.evidence_checked_revision = state.plan_revision if state.stage == "PLAN" else -1
        state.gates.pop(EVIDENCE_GATE, None)
        if status == "SUFFICIENT" and state.stage == "PLAN" and state.plan_revision > 0:
            state.gates[EVIDENCE_GATE] = GateDecision(
                gate=EVIDENCE_GATE, decision="passed", reason=reason or "scope-specific evidence checked",
                decided_by="system",
            )
        state.status = "active"
        state.reason = reason
        return state

    def allow_joint_confirmation(self, task_id: str) -> None:
        state = self.get(task_id)
        if state.stage != "PLAN" or state.plan_revision == 0:
            raise WorkflowError(JOINT_GATE, "joint confirmation requires a saved Plan")
        state.confirmation_ready = True

    def decide_gate(self, task_id: str, decision: GateDecision) -> WorkflowState:
        state = self.get(task_id)
        gate = decision.gate.upper().strip()
        if gate not in GATE_STAGE:
            raise WorkflowError(gate, "unknown gate")
        expected = GATE_STAGE[gate]
        if state.stage != expected:
            raise WorkflowError(gate, f"Gate {gate} can only be decided at {expected}")
        value = decision.decision.lower().strip()
        if value not in PASS_DECISIONS and value not in BLOCK_DECISIONS:
            raise WorkflowError(gate, f"unknown decision: {decision.decision}")
        if gate == JOINT_GATE:
            if not state.confirmation_ready:
                raise WorkflowError(JOINT_GATE, "task and plan must be validated before confirmation")
            if decision.decided_by.lower() not in {"human", "user"}:
                raise WorkflowError(JOINT_GATE, "joint confirmation must be explicit user action")
            if value in PASS_DECISIONS:
                state.confirmed_plan_revision = state.plan_revision
        elif gate == EVIDENCE_GATE:
            # A publicly supplied GateDecision is never an evidence evaluator.
            raise WorkflowError(EVIDENCE_GATE, "Gate A is calculated by trusted evidence assessment")
        elif gate == "C":
            if decision.decided_by.lower() not in {"human", "user"}:
                raise WorkflowError("C", "final approval requires human review")
        state.gates[gate] = decision.model_copy(update={"gate": gate})
        state.status, state.reason = (
            ("blocked", decision.reason or f"Gate {gate} blocked")
            if value in BLOCK_DECISIONS else ("active", "")
        )
        return state

    def assert_create_ready(self, task_id: str) -> None:
        state = self.get(task_id)
        if state.stage != "CREATE":
            raise WorkflowError("stage", "workflow is not at CREATE")
        self._require_ready(state)

    def _require_ready(self, state: WorkflowState) -> None:
        if state.gate_schema_version != GATE_SCHEMA_VERSION:
            raise WorkflowError("schema", "unknown gate schema; reload the current task")
        joint = state.gates.get(JOINT_GATE)
        evidence = state.gates.get(EVIDENCE_GATE)
        if joint and joint.decided_by.lower() not in {"human", "user"}:
            raise GateActorError(JOINT_GATE, "Gate B requires a human confirmation")
        if evidence and evidence.decided_by != "system":
            raise GateActorError(EVIDENCE_GATE, "Gate A requires a trusted evidence verdict")
        if (not joint or joint.gate != JOINT_GATE
                or joint.decision.lower().strip() not in PASS_DECISIONS
                or state.confirmed_plan_revision != state.plan_revision):
            raise WorkflowError(JOINT_GATE, "joint Task Context + Plan confirmation missing or stale")
        if (not evidence or evidence.gate != EVIDENCE_GATE
                or evidence.decision.lower().strip() not in PASS_DECISIONS
                or state.evidence_status != "SUFFICIENT"
                or state.evidence_checked_revision != state.plan_revision):
            raise WorkflowError(EVIDENCE_GATE, "plan-specific evidence is missing, insufficient or stale")

    def bind_formal_content(
        self,
        task_id: str,
        *,
        master_version_id: str,
        target_version_id: str,
        plan_revision: int,
        evidence_pack_id: str,
    ) -> WorkflowState:
        """Bind a validated formal master/target version pair at CREATE."""
        state = self.get(task_id)
        if state.stage != "CREATE":
            raise WorkflowError("stage", "formal content can only bind at CREATE")
        self._require_ready(state)
        if not (master_version_id and target_version_id
                and plan_revision == state.plan_revision
                and evidence_pack_id
                and evidence_pack_id == state.evidence_checked_pack_id):
            raise WorkflowError("create", "formal version binding is incomplete or stale")
        state.formal = True
        state.formal_master_version_id = master_version_id
        state.formal_target_version_id = target_version_id
        state.formal_plan_revision = plan_revision
        state.formal_evidence_pack_id = evidence_pack_id
        return state

    def clear_formal_binding(self, task_id: str, *, restore_stage: Optional[str] = None) -> WorkflowState:
        state = self.get(task_id)
        state.formal_master_version_id = None
        state.formal_target_version_id = None
        state.formal_plan_revision = None
        state.formal_evidence_pack_id = None
        if restore_stage is not None:
            state.stage = restore_stage
        return state

    def advance(self, task_id: str, target: str) -> WorkflowState:
        state = self.get(task_id)
        target = target.upper()
        if target == "REVISE_AUDIT" and state.formal:
            with FORMAL_COMMIT_LOCK:
                return self._advance_locked(task_id, target)
        return self._advance_locked(task_id, target)

    def _advance_locked(self, task_id: str, target: str) -> WorkflowState:
        state = self.get(task_id)
        if target not in STAGES:
            raise WorkflowError("stage", f"unknown stage: {target}")
        if STAGES.index(target) != STAGES.index(state.stage) + 1:
            raise WorkflowError("stage", f"illegal transition: {state.stage} -> {target}")
        if target == "CREATE":
            self._require_ready(state)
        if target == "REVISE_AUDIT" and state.formal:
            if (not state.formal_master_version_id
                    or not state.formal_target_version_id
                    or state.formal_plan_revision != state.plan_revision
                    or not state.formal_evidence_pack_id):
                raise WorkflowError(
                    "create", "formal REVISE_AUDIT requires saved master/target versions")
        if target == "APPROVE":
            c = state.gates.get("C")
            if not c or c.decision.lower().strip() not in PASS_DECISIONS:
                raise WorkflowError("C", "Gate C not satisfied (canonical human review still required)")
        state.stage, state.status, state.reason = target, "active", ""
        return state


workflow_state_machine = WorkflowStateMachine()
