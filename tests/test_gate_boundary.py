"""S0-2C — Gate boundary: PLAN -> CREATE cannot bypass Gate A/B.

``StorySessionStore.enter_create`` performs a cheap ``joint_confirmed`` check
and then delegates to ``WorkflowStateMachine.advance``, whose ``_require_ready``
is the single authoritative gate check (Gate B joint confirmation for the current
plan revision, Gate A evidence SUFFICIENT for the current plan revision).

These tests pin that delegation so a future refactor cannot:

* stop checking Gate A evidence on the Create edge;
* accept a Gate A evidence verdict that belongs to an older plan revision;
* leave the workflow at CREATE after a refused transition.

No model calls and no network: the trusted evidence write is the same
first-party method Gate B uses, with an explicit verdict string.
"""
import pytest

from api.evidence_adapter import build_evidence_pack
from api.evidence_store import EvidencePackStore
from api.story_session import (
    GroundDigest,
    JointConfirmation,
    NarrativePlan,
    StorySection,
    StorySessionStore,
)
from api.workflow import WorkflowError


def _store() -> tuple[StorySessionStore, EvidencePackStore]:
    store = StorySessionStore()
    packs = EvidencePackStore()
    store.bind_evidence_pack_store(packs)
    return store, packs


def _confirmed_plan(store: StorySessionStore, packs: EvidencePackStore) -> tuple[str, str]:
    """Session at PLAN with a saved plan and Gate B (joint) confirmed, no Gate A evidence yet."""
    session = store.start("苏绣")
    task_id = session.task.task_id
    pack = build_evidence_pack([
        {"category": "工艺", "statement": "苏绣为中国四大名绣之一，以精细雅洁著称",
         "source": "https://www.ihchina.cn/project_details/13978/", "source_type": "本地库"},
    ])
    packs.put(pack)
    store.attach_ground(
        task_id,
        GroundDigest(
            evidence_pack_id=pack.evidence_pack_id,
            source_ids=[s.source_id for s in pack.sources],
            evidence_ids=[i.evidence_id for i in pack.items],
        ),
    )
    store.save_plan(
        task_id,
        NarrativePlan(
            title="方案",
            central_message="中心信息",
            sections=[StorySection(title="s1", evidence_ids=[pack.items[0].evidence_id])],
        ),
    )
    store.confirm(
        task_id,
        JointConfirmation(audience="青年", genre="post", language="English"),
    )
    return task_id, pack.evidence_pack_id


def test_enter_create_requires_gate_a_evidence_even_after_gate_b():
    store, packs = _store()
    task_id, _pack_id = _confirmed_plan(store, packs)

    with pytest.raises(WorkflowError) as exc:
        store.enter_create(task_id)

    assert exc.value.gate == "A"
    # A refused transition leaves the workflow untouched.
    assert store.machine.get(task_id).stage == "PLAN"
    assert store.get(task_id).joint_confirmed is True


def test_state_machine_refuses_direct_create_without_gate_a():
    """Bypassing ``enter_create`` must not bypass the gate either."""
    store, packs = _store()
    task_id, _pack_id = _confirmed_plan(store, packs)

    with pytest.raises(WorkflowError) as exc:
        store.machine.advance(task_id, "CREATE")

    assert exc.value.gate == "A"
    assert store.machine.get(task_id).stage == "PLAN"


def test_gate_a_verdict_for_older_revision_does_not_unlock_create():
    store, packs = _store()
    task_id, pack_id = _confirmed_plan(store, packs)
    state = store.machine.get(task_id)
    first_revision = state.plan_revision

    store.record_trusted_evidence_check(
        task_id,
        "SUFFICIENT",
        "第 1 版方案证据充分",
        expected_plan_revision=first_revision,
        expected_evidence_pack_id=pack_id,
    )

    # A new plan revision invalidates the old evidence verdict (Gate A).
    pack = packs.get(pack_id)
    store.save_plan(
        task_id,
        NarrativePlan(
            title="方案 v2",
            central_message="新的中心信息",
            sections=[StorySection(title="s2", evidence_ids=[pack.items[0].evidence_id])],
        ),
    )
    assert store.machine.get(task_id).plan_revision == first_revision + 1

    # Gate B (joint) is re-confirmed for the new revision, Gate A (evidence) is still stale.
    store.confirm(
        task_id,
        JointConfirmation(audience="青年", genre="post", language="English"),
    )

    with pytest.raises(WorkflowError) as exc:
        store.enter_create(task_id)

    assert exc.value.gate == "A"
    assert store.machine.get(task_id).stage == "PLAN"


def test_enter_create_succeeds_when_gate_a_evidence_is_current():
    store, packs = _store()
    task_id, pack_id = _confirmed_plan(store, packs)
    revision = store.machine.get(task_id).plan_revision

    store.record_trusted_evidence_check(
        task_id,
        "SUFFICIENT",
        "当前方案证据充分",
        expected_plan_revision=revision,
        expected_evidence_pack_id=pack_id,
    )

    store.enter_create(task_id)

    state = store.machine.get(task_id)
    assert state.stage == "CREATE"
    assert state.evidence_status == "SUFFICIENT"
    assert state.evidence_checked_revision == state.plan_revision
