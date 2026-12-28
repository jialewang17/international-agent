"""P0-2 batch 1: Gate B trusted evaluator — OFFLINE tests.

Every model call in this file uses an explicitly labelled **TEST DOUBLE**
(``FakeGateBJudge``) or a fake injected at ``ModelFactory.create``. There is
no network access, no credential use and no cost. The live switch
``GATE_B_ENABLE_LIVE`` is only set inside tests that also replace the model
factory, so no real provider client is ever constructed.

Coverage map (A–E):
A. normal path / Gate B decision provenance / revision binding / Create gate
B. deterministic insufficiency, bad references, semantic PARTIAL/CONFLICT
C. fail-closed model failures (never write a status)
D. version safety (stale plan, invalidation, duplicate, concurrent overwrite)
E. endpoint safety (client cannot supply a status; live switch off by default)
"""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.gate_b_service as gate_b
import api.story_router as sr
import model.factory as model_factory
from api.evidence_adapter import build_evidence_pack
from api.evidence_store import EvidencePackStore
from api.story_session import (
    GroundDigest,
    JointConfirmation,
    NarrativePlan,
    PlanGuardError,
    StorySection,
    StorySessionStore,
)
from api.workflow import WorkflowError, WorkflowStateMachine

SUZHOU = "苏绣"


# --------------------------------------------------------------------------- #
# fixtures / helpers
# --------------------------------------------------------------------------- #

def _pack():
    """Su-xiu style evidence pack (real adapter, no KB retrieval)."""
    return build_evidence_pack([
        {"category": "工艺", "statement": "苏绣为中国四大名绣之一，以精细雅洁著称",
         "source": "https://www.ihchina.cn/project_details/13978/", "source_type": "本地库"},
        {"category": "传承", "statement": "镇湖聚集大量绣娘，形成苏绣产业聚集地",
         "source": "https://dfzb.suzhou.gov.cn/dfzb/szdq/", "source_type": "本地库"},
        {"category": "历史", "statement": "苏绣技艺历史悠久，可追溯至两千多年前",
         "source": "https://dfzb.suzhou.gov.cn/dfzb/szdq/", "source_type": "本地库"},
    ])


def _store():
    store = StorySessionStore(
        state_machine=WorkflowStateMachine(),
        evidence_pack_store=EvidencePackStore(),
    )
    pack = _pack()
    store.evidence_pack_store.put(pack)
    stored = store.evidence_pack_store.get(pack.evidence_pack_id)
    return store, stored


def _default_sections(pack):
    ids = [item.evidence_id for item in pack.items]
    return [
        StorySection(title="一根丝线剖成几十分之一", purpose="建立惊叹",
                     evidence_ids=[ids[0]], fact_gaps=["劈丝的具体数据"]),
        StorySection(title="绣娘的一天", purpose="落到人",
                     evidence_ids=[ids[1]], fact_gaps=[]),
    ]


def _prepare(store, pack, *, sections=None, planning_status="DRAFT",
             evidence_gaps=None):
    """Create a task that satisfies the Gate A preconditions and the Gate B joint confirmation."""
    tid = store.start(SUZHOU, "已提交资料").task.task_id
    store.attach_ground(tid, GroundDigest(
        evidence_pack_id=pack.evidence_pack_id,
        source_ids=[source.source_id for source in pack.sources],
        evidence_ids=[item.evidence_id for item in pack.items],
        evidence_gaps=["缺少青年传承人的具体案例"],
    ))
    plan = NarrativePlan(
        title="一线千针：把「精细」讲成看得见的画面",
        central_message="一针一线的极限控制力是中国工匠精神的当代注脚",
        selected_angles=["工艺技法"],
        sections=sections if sections is not None else _default_sections(pack),
        evidence_gaps=(
            ["缺少青年传承人的具体案例"] if evidence_gaps is None else evidence_gaps
        ),
        planning_status=planning_status,
    )
    store.save_plan(tid, plan)
    store.confirm(tid, JointConfirmation(
        audience="海外青年", genre="post", language="English"))
    return tid


def _gap_paths(plan):
    paths = [f"plan.evidence_gaps[{i}]" for i in range(len(plan.evidence_gaps))]
    for index, section in enumerate(plan.sections):
        paths.extend(
            f"plan.sections[{index}].fact_gaps[{i}]"
            for i in range(len(section.fact_gaps))
        )
    return paths


def _verdict(target, spec, by_id):
    evidence_ids = list(spec.get("evidence_ids", []))
    excerpts = spec.get("excerpts")
    if excerpts is None:
        excerpts = [by_id[eid].statement for eid in evidence_ids]
    return {
        "target": target,
        "support_type": spec.get("support_type", "DIRECT_SUPPORT"),
        "evidence_ids": evidence_ids,
        "excerpts": excerpts,
        "critical_gap": spec.get("critical_gap", False),
        "reason": spec.get("reason", "证据陈述直接支持该表述"),
    }


def _payload(plan, pack, *, central=None, sections=None, gaps=None):
    """Build a fully valid judge payload; ``sections`` maps index -> spec."""
    by_id = {item.evidence_id: item for item in pack.items}
    all_ids = [eid for section in plan.sections for eid in section.evidence_ids]
    central_spec = central if central is not None else {
        "evidence_ids": all_ids[:1], "critical_gap": False,
    }
    verdicts = [_verdict("central_message", central_spec, by_id)]
    for index, section in enumerate(plan.sections):
        spec = (sections or {}).get(index)
        if spec is None:
            spec = {"evidence_ids": section.evidence_ids[:1], "critical_gap": False}
        verdicts.append(_verdict(f"section:{index}", spec, by_id))
    if gaps is None:
        gaps = [
            {"id": path, "blocks_create": False,
             "reason": "属于后续可扩展内容，不影响本次范围"}
            for path in _gap_paths(plan)
        ]
    return {"verdicts": verdicts, "gaps": gaps}


class FakeGateBJudge:
    """TEST DOUBLE (offline): returns a pre-built payload; never touches a network."""

    is_test_double = True

    def __init__(self, payload, *, on_invoke=None, error=None):
        self.payload = payload
        self.on_invoke = on_invoke
        self.error = error
        self.calls = 0
        self.calls_messages = []

    def invoke(self, messages):
        self.calls += 1
        self.calls_messages.append(messages)
        if self.on_invoke is not None:
            self.on_invoke()
        if self.error is not None:
            raise self.error
        text = self.payload if isinstance(self.payload, str) else json.dumps(
            self.payload, ensure_ascii=False)
        return SimpleNamespace(content=text)


def _judge_for(store, tid, pack, *, central=None, sections=None, gaps=None, **kw):
    plan = store.get(tid).plan
    payload = _payload(plan, pack, central=central, sections=sections, gaps=gaps)
    return FakeGateBJudge(payload, **kw)


def _client(monkeypatch, store):
    monkeypatch.setattr(sr, "story_session_store", store)
    app = FastAPI()
    app.include_router(sr.router)
    return TestClient(app)


def _state(store, tid):
    return store.machine.get(tid)


# --------------------------------------------------------------------------- #
# A. normal path
# --------------------------------------------------------------------------- #

def test_a1_supported_plan_passes_gate_b():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack)

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert judge.calls == 1
    assert out["evidence_status"] == "SUFFICIENT"
    assert out["gate_b_passed"] is True
    assert out["fact_verification_status"] == "NOT_VERIFIED"
    assert out["evidence_pack_id"] == pack.evidence_pack_id
    assert out["central_message"]["target"] == "central_message"
    assert out["central_message"]["support_type"] == "DIRECT_SUPPORT"
    assert [s["title"] for s in out["sections"]] == [
        "一根丝线剖成几十分之一", "绣娘的一天"]
    assert all("title" in s and "support_type" in s for s in out["sections"])
    assert _state(store, tid).evidence_status == "SUFFICIENT"


def test_a2_gate_a_is_decided_by_the_system_not_the_model():
    store, pack = _store()
    tid = _prepare(store, pack)
    out = gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)

    gate = _state(store, tid).gates["A"]
    assert gate.decided_by == "system"
    assert gate.decision == "passed"
    assert out["gate_b_passed"] is True
    # the "reason" carries the support wording, never a fact-verified claim
    assert "不代表原始网页事实已核验" in gate.reason


def test_a3_evidence_checked_revision_is_the_evaluated_revision():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)

    state = _state(store, tid)
    assert state.plan_revision == 1
    assert state.evidence_checked_revision == state.plan_revision

    store.save_plan(tid, NarrativePlan(title="新版方案", central_message="新中心"))
    assert _state(store, tid).evidence_checked_revision == -1  # invalidated


def test_a4_create_allowed_only_after_gate_a_and_gate_b():
    store, pack = _store()
    tid = _prepare(store, pack)
    with pytest.raises(WorkflowError) as exc:
        store.enter_create(tid)
    assert exc.value.gate == "A"  # Gate B (joint) is in place, Gate A (evidence) is missing

    gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)
    store.enter_create(tid)
    assert _state(store, tid).stage == "CREATE"
    store.machine.assert_create_ready(tid)


def test_a5_draft_planning_status_alone_does_not_block():
    store, pack = _store()
    tid = _prepare(store, pack)
    assert store.get(tid).plan.planning_status == "DRAFT"  # planner default

    out = gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)
    assert out["evidence_status"] == "SUFFICIENT"


# --------------------------------------------------------------------------- #
# B. insufficient evidence
# --------------------------------------------------------------------------- #

def test_b6_section_without_evidence_is_missing_critical_without_model_call():
    store, pack = _store()
    ids = [item.evidence_id for item in pack.items]
    tid = _prepare(store, pack, sections=[
        StorySection(title="有证据的段落", evidence_ids=[ids[0]]),
        StorySection(title="没有证据的段落", purpose="待补资料", evidence_ids=[]),
    ])
    judge = _judge_for(store, tid, pack)

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert judge.calls == 0  # deterministic stage short-circuits the model
    assert out["evidence_status"] == "MISSING_CRITICAL"
    assert out["gate_b_passed"] is False
    assert out["gaps"] == []  # nothing was semantically evaluated
    assert "未调用模型" in out["sections"][1]["reason"]
    state = _state(store, tid)
    assert state.evidence_status == "MISSING_CRITICAL"
    assert "A" not in state.gates


def test_b7_unknown_evidence_id_is_rejected_before_the_model():
    store, pack = _store()
    tid = _prepare(store, pack, sections=[
        StorySection(title="伪造引用", evidence_ids=["ev_from_another_task"]),
    ])
    # deterministic rejection must happen before any model work
    judge = FakeGateBJudge({"verdicts": [], "gaps": []})

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "PLAN_CONTEXT_INVALID"
    assert exc.value.status_code == 409
    assert judge.calls == 0
    state = _state(store, tid)
    assert state.evidence_status == "NOT_EVALUATED"
    assert "A" not in state.gates


def test_b8_unsupported_central_message_is_partial():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, central={
        "support_type": "UNSUPPORTED", "evidence_ids": [], "critical_gap": False,
        "reason": "证据只谈到工艺特征，未涉及工匠精神",
    })

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert out["evidence_status"] == "PARTIAL"
    assert out["gate_b_passed"] is False
    assert "A" not in _state(store, tid).gates


def test_b9_contradicted_section_is_conflict():
    store, pack = _store()
    ids = [item.evidence_id for item in pack.items]
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, sections={
        1: {"support_type": "CONTRADICTED", "evidence_ids": [ids[1]],
            "critical_gap": False, "reason": "证据表明产业聚集但未证实所述规模"},
    })

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert out["evidence_status"] == "CONFLICT"
    assert out["sections"][1]["support_type"] == "CONTRADICTED"
    assert "A" not in _state(store, tid).gates


def test_b10_critical_gap_blocks_create():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, central={
        "evidence_ids": [pack.items[0].evidence_id], "critical_gap": True,
        "reason": "中心信息所需的关键数据缺失",
    })

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert out["evidence_status"] == "MISSING_CRITICAL"
    assert out["central_message"]["critical_gap"] is True
    assert "A" not in _state(store, tid).gates


def test_b11_non_blocking_extension_gap_does_not_block_alone():
    store, pack = _store()
    tid = _prepare(
        store, pack,
        evidence_gaps=["缺少青年传承人的具体案例（属后续扩展，不影响本次范围）"],
    )
    judge = _judge_for(store, tid, pack, gaps=[
        {"id": "plan.evidence_gaps[0]", "blocks_create": False,
         "reason": "本方案只讲工艺精度，不涉及年轻传承人"},
        {"id": "plan.sections[0].fact_gaps[0]", "blocks_create": False,
         "reason": "劈丝股数是增强细节，不影响当前内容成立"},
    ])

    out = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert out["evidence_status"] == "SUFFICIENT"
    assert [g["blocks_create"] for g in out["gaps"]] == [False, False]


# --------------------------------------------------------------------------- #
# C. fail-closed model failures
# --------------------------------------------------------------------------- #

def test_c12_model_unavailable_does_not_write_a_status(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    monkeypatch.setenv(gate_b.GATE_B_LIVE_ENV, "1")

    def _no_client(**kwargs):
        raise ValueError("缺少 ZHIPU_APIKEY，请在 .env 中配置")

    # The factory is replaced so no real client (and no credential) is touched.
    monkeypatch.setattr(model_factory.ModelFactory, "create", _no_client)

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, session_store=store)

    assert exc.value.code == "MODEL_UNAVAILABLE"
    assert exc.value.status_code == 503
    assert "APIKEY" not in str(exc.value)  # no env/credential detail echoed
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"
    assert "A" not in _state(store, tid).gates


def test_c13_model_call_failure_does_not_write_a_status():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, error=TimeoutError("timed out after 90s"))

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_CALL_FAILED"
    assert exc.value.status_code == 503
    assert "timed out after 90s" not in str(exc.value)  # no raw SDK text
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_c14_invalid_json_is_model_output_invalid():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = FakeGateBJudge("抱歉，我无法输出 JSON。")

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert exc.value.status_code == 503
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_c15_unknown_evidence_id_from_the_model_is_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, central={
        "evidence_ids": ["ev_invented_by_model"],
        "excerpts": ["苏绣是中国四大名绣之一"],  # text exists, the ID does not
        "critical_gap": False,
    })

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_c16_excerpt_must_be_a_verbatim_statement_substring():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, central={
        "evidence_ids": [pack.items[0].evidence_id],
        "excerpts": ["苏绣是中国最古老的刺绣流派，已有五千年历史"],  # invented
        "critical_gap": False,
    })

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_c17_missing_section_or_central_verdict_is_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)

    payload = _payload(store.get(tid).plan, pack)
    payload["verdicts"] = [v for v in payload["verdicts"]
                           if v["target"] != "central_message"]
    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(
            tid, judge=FakeGateBJudge(payload), session_store=store)
    assert exc.value.code == "MODEL_OUTPUT_INVALID"

    payload = _payload(store.get(tid).plan, pack)
    payload["verdicts"] = [v for v in payload["verdicts"] if v["target"] != "section:1"]
    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(
            tid, judge=FakeGateBJudge(payload), session_store=store)
    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_c18_missing_gap_verdict_is_rejected():
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, gaps=[])

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert "gaps" in str(exc.value)
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


# --------------------------------------------------------------------------- #
# D. version safety
# --------------------------------------------------------------------------- #

def test_d19_plan_replaced_during_evaluation_is_stale_plan():
    store, pack = _store()
    tid = _prepare(store, pack)

    def _replace_plan():
        store.save_plan(tid, NarrativePlan(
            title="评估期间被替换的方案", central_message="完全不同的中心信息",
            sections=[StorySection(title="新段落",
                                   evidence_ids=[pack.items[2].evidence_id])]))

    stale_judge = _judge_for(store, tid, pack, on_invoke=_replace_plan)

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=stale_judge, session_store=store)

    assert stale_judge.calls == 1  # the call happened, the write was refused
    assert exc.value.code == "STALE_PLAN"
    assert exc.value.status_code == 409
    state = _state(store, tid)
    assert state.plan_revision == 2
    assert state.evidence_status == "NOT_EVALUATED"  # old verdict never landed
    assert "A" not in state.gates


def test_d20_passed_gate_a_is_invalidated_by_a_plan_change():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)
    assert _state(store, tid).evidence_status == "SUFFICIENT"

    store.save_plan(tid, NarrativePlan(
        title="修订方案", central_message="新的中心信息",
        sections=[StorySection(title="新段落",
                               evidence_ids=[pack.items[0].evidence_id])]))

    state = _state(store, tid)
    assert state.evidence_status == "NOT_EVALUATED"
    assert state.evidence_checked_revision == -1
    assert "A" not in state.gates
    with pytest.raises(WorkflowError) as exc:
        store.enter_create(tid)
    # a new Plan invalidates Gate A too, so the create gate reports whichever
    # prerequisite is checked first; reaching CREATE is impossible either way
    assert exc.value.gate in {"A", "B"}
    assert _state(store, tid).stage == "PLAN"


def test_d21_duplicate_check_on_an_evaluated_revision_costs_no_model_call():
    store, pack = _store()
    tid = _prepare(store, pack)
    first = _judge_for(store, tid, pack)
    gate_b.run_gate_b_check(tid, judge=first, session_store=store)

    second = _judge_for(store, tid, pack)
    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=second, session_store=store)

    assert exc.value.code == "ALREADY_EVALUATED"
    assert exc.value.status_code == 409
    assert first.calls == 1 and second.calls == 0  # no repeated paid call
    assert _state(store, tid).evidence_status == "SUFFICIENT"


def test_d22_a_concurrent_stale_result_cannot_overwrite():
    store, pack = _store()
    tid = _prepare(store, pack)
    gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)
    revision = _state(store, tid).plan_revision

    # a second evaluation of the same revision finishing later must be refused
    with pytest.raises(PlanGuardError) as exc:
        store.record_trusted_evidence_check(
            tid, "MISSING_CRITICAL", "late duplicate verdict",
            expected_plan_revision=revision,
            expected_evidence_pack_id=pack.evidence_pack_id,
            require_not_evaluated=True,
        )
    assert exc.value.code == "ALREADY_EVALUATED"
    assert _state(store, tid).evidence_status == "SUFFICIENT"

    # and a verdict about an older revision can never land on a newer one
    store.save_plan(tid, NarrativePlan(title="第二版", central_message="新中心"))
    with pytest.raises(PlanGuardError) as exc:
        store.record_trusted_evidence_check(
            tid, "SUFFICIENT", "verdict for a stale revision",
            expected_plan_revision=revision,
            expected_evidence_pack_id=pack.evidence_pack_id,
            require_not_evaluated=True,
        )
    assert exc.value.code == "STALE_PLAN"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


# --------------------------------------------------------------------------- #
# E. endpoint safety
# --------------------------------------------------------------------------- #

def test_e23_route_triggers_the_service(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    client = _client(monkeypatch, store)
    judge = _judge_for(store, tid, pack)

    monkeypatch.setenv(gate_b.GATE_B_LIVE_ENV, "1")
    # TEST DOUBLE injected at the factory boundary: no real client, no network.
    monkeypatch.setattr(model_factory.ModelFactory, "create", lambda **kw: judge)

    r = client.post(f"/api/story-tasks/{tid}/gate-b/check")

    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["task_id"] == tid
    assert data["evidence_status"] == "SUFFICIENT"
    assert data["gate_b_passed"] is True
    assert data["evidence_pack_id"] == pack.evidence_pack_id
    assert data["plan_revision"] == 1
    assert data["fact_verification_status"] == "NOT_VERIFIED"
    assert data["sections"][0]["title"] == "一根丝线剖成几十分之一"
    assert judge.calls == 1


def test_e24_client_supplied_status_is_a_422(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    client = _client(monkeypatch, store)
    judge = _judge_for(store, tid, pack)
    monkeypatch.setenv(gate_b.GATE_B_LIVE_ENV, "1")
    monkeypatch.setattr(model_factory.ModelFactory, "create", lambda **kw: judge)

    r = client.post(f"/api/story-tasks/{tid}/gate-b/check",
                    json={"status": "SUFFICIENT"})

    assert r.status_code == 422
    assert judge.calls == 0  # rejected before any model work
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_e25_live_switch_off_by_default_never_builds_a_model(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    client = _client(monkeypatch, store)
    monkeypatch.delenv(gate_b.GATE_B_LIVE_ENV, raising=False)

    def _must_not_build(**kwargs):
        raise AssertionError("ModelFactory.create must not run when live is off")

    monkeypatch.setattr(model_factory.ModelFactory, "create", _must_not_build)

    r = client.post(f"/api/story-tasks/{tid}/gate-b/check")

    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "GATE_B_LIVE_DISABLED"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"


def test_e26_no_public_gate_write_surface(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    client = _client(monkeypatch, store)

    r = client.post(f"/api/workflow/{tid}/gate",
                    json={"gate": "B", "decision": "passed",
                          "reason": "forged", "decided_by": "system"})
    assert r.status_code == 404  # the story router exposes no gate-write route
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"

    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "frontend/js/workbench" /
          "story-api.js").read_text(encoding="utf-8")
    assert "evidence_status" not in js and "/api/workflow" not in js
    assert '"/gate"' not in js  # no gate-write surface; the trigger-only path is /gate-a/check
    assert js.count('"/gate-a/check"') == 1
    assert '"/gate-b/check"' not in js  # the v1 evidence trigger must not survive in the v2 client


def test_e27_enter_create_stays_blocked_without_current_gate_a(monkeypatch):
    store, pack = _store()
    tid = _prepare(store, pack)
    client = _client(monkeypatch, store)

    r = client.post(f"/api/story-tasks/{tid}/enter-create")
    assert r.status_code == 409
    # Gate B (joint confirmation) is in place; Gate A (evidence) is what blocks here
    assert r.json()["detail"]["gate"] == "A"

    gate_b.run_gate_b_check(
        tid, judge=_judge_for(store, tid, pack), session_store=store)
    store.save_plan(tid, NarrativePlan(
        title="过期方案", central_message="新中心",
        sections=[StorySection(title="新段落",
                               evidence_ids=[pack.items[0].evidence_id])]))
    r = client.post(f"/api/story-tasks/{tid}/enter-create")
    assert r.status_code == 409
    # a Plan change invalidates both the Gate A verdict and the Gate B
    # confirmation; the 409 must persist whichever prerequisite is reported
    assert r.json()["detail"]["gate"] in {"A", "B"}
    assert _state(store, tid).stage == "PLAN"


# --------------------------------------------------------------------------- #
# F. final-review patch: non-string support_type + concurrency reservation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("bad_support_type", [
    ["DIRECT_SUPPORT"],          # list
    {"value": "DIRECT_SUPPORT"},  # dict
    123,                          # number
    None,                         # null
])
def test_f28_non_string_support_type_is_model_output_invalid(bad_support_type):
    """Arrays/objects/numbers/null must yield 503, never an uncaught TypeError."""
    store, pack = _store()
    tid = _prepare(store, pack)
    judge = _judge_for(store, tid, pack, central={
        "support_type": bad_support_type,
    })

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=judge, session_store=store)

    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert exc.value.status_code == 503
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"
    assert "A" not in _state(store, tid).gates  # no passed verdict leaked


def test_f29_second_concurrent_request_is_rejected_before_the_model():
    """A second Gate A evidence request while one is in flight must cost zero model calls."""
    import threading

    store, pack = _store()
    tid = _prepare(store, pack)

    entered = threading.Event()
    release = threading.Event()

    def _pause_inside_invoke():
        entered.set()
        release.wait(timeout=10)

    first = _judge_for(store, tid, pack, on_invoke=_pause_inside_invoke)
    result = {}

    def _run_first():
        try:
            result["response"] = gate_b.run_gate_b_check(
                tid, judge=first, session_store=store)
        except BaseException as exc:  # surfaced by assertions below
            result["error"] = exc

    worker = threading.Thread(target=_run_first, daemon=True)
    worker.start()
    try:
        # 1) the first request is confirmed to be inside invoke()
        assert entered.wait(timeout=10), "first evaluation never reached invoke"

        # 2) the second request must fail closed before any model work
        second = _judge_for(store, tid, pack)
        with pytest.raises(gate_b.GateBServiceError) as exc:
            gate_b.run_gate_b_check(tid, judge=second, session_store=store)
        assert exc.value.code == "EVALUATION_IN_PROGRESS"
        assert exc.value.status_code == 409
        assert second.calls == 0
    finally:
        release.set()
        worker.join(timeout=10)

    assert not worker.is_alive(), "first evaluation thread hung"
    assert "error" not in result, f"first evaluation failed: {result.get('error')!r}"
    assert result["response"]["evidence_status"] == "SUFFICIENT"
    assert _state(store, tid).evidence_status == "SUFFICIENT"
    # 3) exactly one model call happened in total
    assert first.calls == 1 and second.calls == 0


def test_f30_model_failure_releases_the_reservation():
    """A MODEL_CALL_FAILED run must not leave EVALUATION_IN_PROGRESS behind."""
    store, pack = _store()
    tid = _prepare(store, pack)

    failing = _judge_for(store, tid, pack, error=TimeoutError("timed out"))
    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=failing, session_store=store)
    assert exc.value.code == "MODEL_CALL_FAILED"
    assert exc.value.status_code == 503
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"

    ok = _judge_for(store, tid, pack)
    response = gate_b.run_gate_b_check(tid, judge=ok, session_store=store)
    assert response["evidence_status"] == "SUFFICIENT"
    assert ok.calls == 1


def test_f31_invalid_json_also_releases_the_reservation():
    """A MODEL_OUTPUT_INVALID run must release the reservation the same way."""
    store, pack = _store()
    tid = _prepare(store, pack)

    broken = FakeGateBJudge("抱歉，我无法输出 JSON。")
    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, judge=broken, session_store=store)
    assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"

    ok = _judge_for(store, tid, pack)
    response = gate_b.run_gate_b_check(tid, judge=ok, session_store=store)
    assert response["evidence_status"] == "SUFFICIENT"
    assert ok.calls == 1


def test_f32_live_disabled_failure_does_not_leave_a_reservation(monkeypatch):
    """GATE_A_LIVE_DISABLED (v2 vocabulary) must release the reservation; a judge still works.

    The legacy HTTP route /gate-b/check maps this code back to GATE_B_LIVE_DISABLED
    for v1 consumers; the service layer itself speaks v2.
    """
    monkeypatch.delenv(gate_b.GATE_B_LIVE_ENV, raising=False)  # live stays OFF
    store, pack = _store()
    tid = _prepare(store, pack)

    with pytest.raises(gate_b.GateBServiceError) as exc:
        gate_b.run_gate_b_check(tid, session_store=store)  # no judge injected
    assert exc.value.code == "GATE_A_LIVE_DISABLED"
    assert exc.value.status_code == 503
    assert _state(store, tid).evidence_status == "NOT_EVALUATED"

    judge = _judge_for(store, tid, pack)  # TEST DOUBLE, not a real model
    response = gate_b.run_gate_b_check(tid, judge=judge, session_store=store)
    assert response["evidence_status"] == "SUFFICIENT"
    assert judge.calls == 1
