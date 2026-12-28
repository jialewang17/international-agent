"""S1-1A — Formal Create trusted context (offline tests only).

Every Gate B model call uses an explicit TEST DOUBLE. No real model or database
connection is used; formal generation remains GENERATION_NOT_WIRED.
"""
from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api.gate_b_service as gate_b
import api.main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.create_service import CreateContextError, prepare_create_context
from api.evidence_adapter import build_evidence_pack
from api.evidence_store import EvidencePackStore
from api.schemas import GateDecision
from api.story_session import (
    GroundDigest,
    JointConfirmation,
    NarrativePlan,
    StorySection,
    StorySessionStore,
)
from api.versioning import ContentVersionStore
from api.workflow import WorkflowStateMachine
from tools import story_post_gen

SUZHOU = "苏绣"
LEGACY_PACK = {
    "evidence_pack_id": "ep_s11a_legacy",
    "items": [{"evidence_id": "ev_s11a_legacy", "source_id": "src_s11a_legacy",
               "statement": "苏绣是中国传统手工艺。", "category": "culture", "spans": []}],
    "sources": [{"source_id": "src_s11a_legacy", "uri": "https://example.org/fixture",
                 "title": "Test source", "source_type": "test"}],
    "status": "ready",
}


class FakeGateBJudge:
    is_test_double = True

    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        text = self.payload if isinstance(self.payload, str) else json.dumps(
            self.payload, ensure_ascii=False)
        return SimpleNamespace(content=text)


def _pack():
    return build_evidence_pack([
        {"category": "工艺", "statement": "苏绣为中国四大名绣之一，以精细雅洁著称",
         "source": "https://www.ihchina.cn/project_details/13978/", "source_type": "本地库"},
        {"category": "传承", "statement": "镇湖聚集大量绣娘，形成苏绣产业聚集地",
         "source": "https://dfzb.suzhou.gov.cn/dfzb/szdq/", "source_type": "本地库"},
        {"category": "历史", "statement": "苏绣技艺历史悠久，可追溯至两千多年前",
         "source": "https://dfzb.suzhou.gov.cn/dfzb/szdq/", "source_type": "本地库"},
    ])


def _store():
    store = StorySessionStore(state_machine=WorkflowStateMachine(),
                              evidence_pack_store=EvidencePackStore())
    pack = store.evidence_pack_store.put(_pack())
    return store, pack


def _sections(pack):
    ids = [item.evidence_id for item in pack.items]
    return [
        StorySection(title="工艺", purpose="建立惊叹", evidence_ids=[ids[0]]),
        StorySection(title="传承", purpose="落到人", evidence_ids=[ids[1]]),
    ]


def _prepare(store, pack):
    tid = store.start(SUZHOU, "已提交资料").task.task_id
    store.attach_ground(tid, GroundDigest(
        evidence_pack_id=pack.evidence_pack_id,
        source_ids=[s.source_id for s in pack.sources],
        evidence_ids=[i.evidence_id for i in pack.items],
    ))
    plan = NarrativePlan(
        title="一线千针",
        central_message="一针一线体现工艺控制力",
        selected_angles=["工艺技法"],
        sections=_sections(pack),
        evidence_gaps=["缺少青年传承人的具体案例"],
    )
    store.save_plan(tid, plan)
    store.confirm(tid, JointConfirmation(
        audience="海外青年", genre="post", language="English"))
    return tid


def _judge(store, tid, pack):
    plan = store.get(tid).plan
    by_id = {item.evidence_id: item for item in pack.items}
    all_ids = [eid for section in plan.sections for eid in section.evidence_ids]

    def verdict(target, evidence_ids):
        return {"target": target, "support_type": "DIRECT_SUPPORT",
                "evidence_ids": evidence_ids,
                "excerpts": [by_id[eid].statement for eid in evidence_ids],
                "critical_gap": False, "reason": "offline test double"}

    payload = {"verdicts": [verdict("central_message", all_ids[:1])] + [
        verdict(f"section:{i}", section.evidence_ids[:1])
        for i, section in enumerate(plan.sections)
    ], "gaps": [{"id": "plan.evidence_gaps[0]", "blocks_create": False,
                 "reason": "offline test double"}]}
    return FakeGateBJudge(payload)


def _ready():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(tid, judge=_judge(store, tid, pack), session_store=store)
    store.enter_create(tid)
    return store, pack, tid


def _expect_code(code, store, tid):
    with pytest.raises(CreateContextError) as exc:
        prepare_create_context(tid, session_store=store)
    assert exc.value.code == code


# --------------------------------------------------------------------------- #
# 22 required scenarios
# --------------------------------------------------------------------------- #

def test_01_valid_context():
    store, pack, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    assert ctx.task_id == tid
    assert ctx.task_context.task_id == tid
    assert ctx.narrative_plan.version == ctx.plan_revision > 0
    assert ctx.evidence_pack_id == pack.evidence_pack_id
    assert ctx.evidence_pack.evidence_pack_id == pack.evidence_pack_id


def test_02_unknown_task_rejected():
    store, _, _ = _ready()
    _expect_code("TASK_NOT_FOUND", store, "missing-task")


def test_03_still_in_plan_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)
    _expect_code("STAGE_INVALID", store, tid)


def test_04_gate_b_unconfirmed_rejected():
    store, _, tid = _ready()
    session = store.get(tid)
    session.joint_confirmed = False
    store.machine.get(tid).gates.pop("B", None)
    _expect_code("GATE_B_MISSING", store, tid)


def test_05_gate_b_not_human_rejected():
    store, _, tid = _ready()
    state = store.machine.get(tid)
    state.gates["B"] = GateDecision(gate="B", decision="approved", decided_by="system")
    _expect_code("GATE_B_NOT_HUMAN", store, tid)


def test_06_gate_a_not_evaluated_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)
    store.machine.get(tid).stage = "CREATE"
    _expect_code("GATE_A_MISSING", store, tid)


def test_07_gate_a_not_trusted_rejected():
    store, _, tid = _ready()
    store.machine.get(tid).gates["A"].decided_by = "user"
    _expect_code("GATE_A_NOT_TRUSTED", store, tid)


def test_08_stale_plan_version_rejected():
    store, _, tid = _ready()
    state = store.machine.get(tid)
    state.plan_revision += 1
    state.confirmed_plan_revision = state.plan_revision
    state.evidence_checked_revision = state.plan_revision
    _expect_code("STALE_PLAN", store, tid)


def test_09_joint_confirmation_version_mismatch_rejected():
    store, _, tid = _ready()
    store.machine.get(tid).confirmed_plan_revision = 0
    _expect_code("GATE_B_MISSING", store, tid)


def test_10_missing_pack_binding_rejected():
    store, _, tid = _ready()
    store.machine.get(tid).evidence_checked_pack_id = None
    _expect_code("EVIDENCE_PACK_BINDING_MISSING", store, tid)


def test_11_wrong_pack_binding_rejected():
    store, _, tid = _ready()
    store.machine.get(tid).evidence_checked_pack_id = "other-pack"
    _expect_code("STALE_EVIDENCE_PACK", store, tid)


def test_12_canonical_pack_missing_rejected():
    store, _, tid = _ready()
    store.evidence_pack_store._packs.clear()
    _expect_code("EVIDENCE_PACK_MISSING", store, tid)


def test_13_unknown_evidence_id_rejected():
    store, _, tid = _ready()
    store.get(tid).plan.sections[0].evidence_ids[0] = "unknown-evidence"
    _expect_code("EVIDENCE_ID_MISSING", store, tid)


def test_14_missing_source_rejected():
    store, pack, tid = _ready()
    store.evidence_pack_store._packs[pack.evidence_pack_id].sources = []
    _expect_code("SOURCE_MISSING", store, tid)


def test_15_evidence_refresh_required_rejected():
    store, _, tid = _ready()
    store.get(tid).plan.planning_status = "EVIDENCE_REFRESH_REQUIRED"
    _expect_code("EVIDENCE_REFRESH_REQUIRED", store, tid)


def test_16_task_identity_mismatch_rejected():
    store, _, tid = _ready()
    store.get(tid).task.task_id = "different-task"
    _expect_code("TASK_IDENTITY_MISMATCH", store, tid)


def test_17_returned_snapshot_is_isolated():
    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    original = store.get(tid)
    ctx.task_context.topic = "污染后的主题"
    ctx.narrative_plan.title = "污染后的标题"
    ctx.evidence_pack.items[0].statement = "污染后的证据"
    assert original.task.topic == SUZHOU
    assert original.plan.title == "一线千针"
    assert store.evidence_pack_store.get(ctx.evidence_pack_id).items[0].statement != "污染后的证据"


def test_18_plan_update_clears_pack_binding():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(tid, judge=_judge(store, tid, pack), session_store=store)
    state = store.machine.get(tid)
    assert state.evidence_checked_pack_id == pack.evidence_pack_id
    store.save_plan(tid, NarrativePlan(title="修订版", sections=_sections(pack)))
    assert state.evidence_checked_pack_id is None
    assert state.evidence_status == "NOT_EVALUATED"


def test_19_new_verdict_clears_old_binding():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(tid, judge=_judge(store, tid, pack), session_store=store)
    state = store.machine.get(tid)
    assert state.evidence_checked_pack_id == pack.evidence_pack_id
    store.record_trusted_evidence_check(
        tid, "PARTIAL", "offline reset", expected_plan_revision=state.plan_revision)
    assert state.evidence_checked_pack_id is None


def test_20_stores_and_workflow_unchanged():
    store, pack, tid = _ready()
    before_sessions = len(store._sessions)
    before_packs = len(store.evidence_pack_store)
    before = store.snapshot(tid)["workflow"]
    prepare_create_context(tid, session_store=store)
    with pytest.raises(CreateContextError):
        prepare_create_context("missing-task", session_store=store)
    assert len(store._sessions) == before_sessions
    assert len(store.evidence_pack_store) == before_packs
    assert store.snapshot(tid)["workflow"] == before


def test_21_formal_generation_still_not_wired(monkeypatch):
    store, _, tid = _ready()
    monkeypatch.setattr(api_main, "story_session_store", store)
    monkeypatch.setattr(api_main, "workflow_state_machine", store.machine)

    def forbidden(**kwargs):
        raise AssertionError("formal Create must not call the composer in S1-1A")

    monkeypatch.setattr(story_post_gen, "run_story_post_generation", forbidden)
    client = TestClient(api_main.app)
    resp = client.post("/api/posts/generate", json={
        "task_id": tid, "theme": SUZHOU, "genre": "post", "language": "English"})
    # S1-1D: formal route must not fall back to Legacy; absent model fails closed.
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert detail["code"] == "MODEL_UNAVAILABLE"
    assert detail["gate"] == "create"


def test_22_legacy_generation_unchanged(monkeypatch):
    versions = ContentVersionStore()
    packs = EvidencePackStore()
    claims = ClaimStore()
    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return {"post": "Suzhou embroidery is a living craft.",
                "_evidence_pack": deepcopy(LEGACY_PACK), "hashtags": ["#Suzhou"]}

    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "evidence_pack_store", packs)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "claim_extractor", DeterministicClaimExtractor())
    monkeypatch.setattr(story_post_gen, "run_story_post_generation", fake_generate)

    client = TestClient(api_main.app)
    resp = client.post("/api/posts/generate", json={"theme": SUZHOU, "genre": "post"})
    assert resp.status_code == 200
    assert len(calls) == 1
    assert len(versions._versions) == 1


# --------------------------------------------------------------------------- #
# S1-1B supplementary S1-1A boundary cases
# --------------------------------------------------------------------------- #

def test_23_empty_evidence_section_rejected():
    store, _, tid = _ready()
    store.get(tid).plan.sections[0].evidence_ids = []
    _expect_code("EVIDENCE_ID_MISSING", store, tid)


def test_24_empty_evidence_statement_rejected():
    store, pack, tid = _ready()
    store.evidence_pack_store._packs[pack.evidence_pack_id].items[0].statement = ""
    _expect_code("EVIDENCE_STATEMENT_EMPTY", store, tid)


def test_25_plan_update_pending_rejected():
    store, _, tid = _ready()
    store.get(tid).plan_update_pending = True
    _expect_code("PLAN_UPDATE_PENDING", store, tid)


def test_26_gate_a_revision_independently_stale_rejected():
    store, _, tid = _ready()
    store.machine.get(tid).evidence_checked_revision = 0
    _expect_code("GATE_A_MISSING", store, tid)


def test_27_historical_sufficient_without_pack_binding_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(tid, judge=_judge(store, tid, pack), session_store=store)
    state = store.machine.get(tid)
    assert state.evidence_status == "SUFFICIENT"
    state.evidence_checked_pack_id = None  # historical internal/partial verdict
    store.enter_create(tid)
    _expect_code("EVIDENCE_PACK_BINDING_MISSING", store, tid)
