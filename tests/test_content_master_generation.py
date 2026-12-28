"""S1-1B — Chinese Content Master generation (offline TEST DOUBLE only)."""
from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
import yaml

import api.create_service as create_service
import api.gate_b_service as gate_b
import api.main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.create_service import ContentMasterError, generate_content_master
from api.evidence_adapter import build_evidence_pack
from api.evidence_store import EvidencePackStore
from api.story_session import (
    GroundDigest,
    JointConfirmation,
    NarrativePlan,
    StorySection,
    StorySessionStore,
)
from api.versioning import ContentVersionStore
from api.workflow import WorkflowStateMachine
from tools import generation_support, kb_local, story_post_gen, user_materials
from tools.genre_router import skill_ids_for_genre
from utils.genre_contracts import GENRE_CONTRACTS, contract_for
from utils.step_audit import check_audit
import utils.skill_registry as skill_registry

SUZHOU = "苏绣"
LEGACY_PACK = {
    "evidence_pack_id": "ep_s11b_legacy",
    "items": [{"evidence_id": "ev_s11b_legacy", "source_id": "src_s11b_legacy",
               "statement": "苏绣是中国传统手工艺。", "category": "culture", "spans": []}],
    "sources": [{"source_id": "src_s11b_legacy", "uri": "https://example.org/fixture",
                 "title": "Test source", "source_type": "test"}],
    "status": "ready",
}


class FakeMasterModel:
    """TEST DOUBLE: records messages and returns deterministic JSON."""

    def __init__(self, payload=None, *, on_invoke=None, error=None, raw=None):
        self.payload = payload
        self.on_invoke = on_invoke
        self.error = error
        self.raw = raw
        self.messages = None
        self.calls = 0

    def invoke(self, messages):
        self.messages = messages
        self.calls += 1
        if self.on_invoke is not None:
            self.on_invoke()
        if self.error is not None:
            raise self.error
        content = self.raw if self.raw is not None else json.dumps(
            self.payload, ensure_ascii=False)
        return SimpleNamespace(content=content)


class FakeGateBJudge:
    is_test_double = True

    def __init__(self, payload):
        self.payload = payload

    def invoke(self, messages):
        return SimpleNamespace(content=json.dumps(self.payload, ensure_ascii=False))


def _pack():
    return build_evidence_pack([
        {"category": "工艺", "statement": "苏绣为中国四大名绣之一，以精细雅洁著称",
         "source": "https://www.ihchina.cn/project_details/13978/", "source_type": "本地库"},
        {"category": "传承", "statement": "镇湖聚集大量绣娘，形成苏绣产业聚集地",
         "source": "https://dfzb.suzhou.gov.cn/dfzb/szdq/", "source_type": "本地库"},
    ])


def _store():
    store = StorySessionStore(state_machine=WorkflowStateMachine(),
                              evidence_pack_store=EvidencePackStore())
    store.evidence_pack_store.put(_pack())
    return store


def _prepare(store, pack, *, genre="post", platform="Instagram"):
    tid = store.start(SUZHOU, "已提交资料").task.task_id
    store.attach_ground(tid, GroundDigest(
        evidence_pack_id=pack.evidence_pack_id,
        source_ids=[s.source_id for s in pack.sources],
        evidence_ids=[i.evidence_id for i in pack.items],
    ))
    ids = [item.evidence_id for item in pack.items]
    plan = NarrativePlan(
        title="一线千针：苏绣的精细与传承",
        central_message="针线之间可见工艺控制力与在地传承",
        sections=[
            StorySection(title="工艺", evidence_ids=[ids[0]]),
            StorySection(title="传承", evidence_ids=[ids[1]]),
        ],
    )
    store.save_plan(tid, plan)
    store.confirm(tid, JointConfirmation(
        audience="海外青年", genre=genre, language="English", platform=platform))
    return tid


def _gate_b_judge(store, tid, pack):
    plan = store.get(tid).plan
    by_id = {item.evidence_id: item for item in pack.items}
    all_ids = [eid for section in plan.sections for eid in section.evidence_ids]

    def verdict(target, evidence_ids):
        return {"target": target, "support_type": "DIRECT_SUPPORT",
                "evidence_ids": evidence_ids,
                "excerpts": [by_id[eid].statement for eid in evidence_ids],
                "critical_gap": False, "reason": "offline test double"}

    return FakeGateBJudge({"verdicts": [verdict("central_message", all_ids[:1])] + [
        verdict(f"section:{i}", section.evidence_ids[:1])
        for i, section in enumerate(plan.sections)
    ], "gaps": []})


def _ready(*, genre="post", platform="Instagram"):
    store = _store()
    pack = store.evidence_pack_store.get(next(iter(store.evidence_pack_store._packs)))
    tid = _prepare(store, pack, genre=genre, platform=platform)
    gate_b.run_gate_b_check(tid, judge=_gate_b_judge(store, tid, pack), session_store=store)
    store.enter_create(tid)
    return store, pack, tid


def _payload(ctx, **updates):
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    text = "苏绣以精细雅洁著称。镇湖聚集大量绣娘，形成苏绣产业聚集地。"
    base = {
        "task_id": "model-faked-task",
        "plan_revision": -99,
        "evidence_pack_id": "model-faked-pack",
        "language": "German",
        "human_review": "APPROVED",
        "title": "针线之间的苏绣",
        "text": text,
        "evidence_map": [
            {"claim_id": "C1", "claim_text": "苏绣以精细雅洁著称",
             "claim_type": "fact", "evidence_ids": [ids[0]]},
            {"claim_id": "C2", "claim_text": "镇湖聚集大量绣娘",
             "claim_type": "fact", "evidence_ids": [ids[1]]},
        ],
        "research_gaps": [],
    }
    base.update(updates)
    return base


def _generate(store, tid, model):
    return generate_content_master(tid, session_store=store, generator=model)


# --------------------------------------------------------------------------- #
# required scenarios
# --------------------------------------------------------------------------- #

def test_01_valid_master_candidate():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    model = FakeMasterModel(_payload(ctx))
    result = _generate(store, tid, model)
    assert model.calls == 1
    assert result.draft.title == "针线之间的苏绣"
    assert result.draft.text.startswith("苏绣")
    assert len(result.draft.evidence_map) == 2
    assert result.step_audit["verdict"] == "INCOMPLETE"  # Transcreation not run


def test_02_target_language_audience_genre_platform_preserved():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result = _generate(store, tid, FakeMasterModel(_payload(ctx)))
    draft = result.draft
    assert "language" not in draft.__dataclass_fields__
    assert draft.master_language == "zh-CN"
    assert ctx.task_context.language == "English"
    assert ctx.task_context.audience == "海外青年"
    assert ctx.task_context.genre == "post"
    assert ctx.task_context.platform == "Instagram"


def test_03_prompt_contains_context_plan_evidence_methods_and_limits():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    model = FakeMasterModel(_payload(ctx))
    _generate(store, tid, model)
    prompt = model.messages[1].content
    system_message = model.messages[0].content
    assert "Use only facts from the canonical EvidencePack" in system_message
    assert "Do not claim support, verification or Fact Lock" in system_message
    assert "已确认 TaskContext 参数投影" in prompt
    assert "用户原始资料正文" in prompt
    assert "一线千针：苏绣的精细与传承" in prompt
    assert "苏绣为中国四大名绣之一" in prompt
    assert "TeamSkill::china_story_generation" in prompt
    assert "TeamSkill::china_story_post" in prompt
    assert "TeamSkill::intl_comm" in prompt
    assert "TeamSkill::evidence_user_materials" in prompt
    assert "中文母稿" in prompt
    assert "已提交资料" not in prompt
    assert "statement 是证据摘要" in prompt
    assert "original_span_available" in prompt


@pytest.mark.parametrize("genre", sorted(GENRE_CONTRACTS))
def test_04_six_genres_load_their_own_method_card(genre):
    store, _, tid = _ready(genre=genre)
    ctx = create_service.prepare_create_context(tid, session_store=store)
    model = FakeMasterModel(_payload(ctx))
    result = _generate(store, tid, model)
    contract = contract_for(genre)
    assert contract.skill_id in skill_ids_for_genre(genre)
    assert f"TeamSkill::{contract.skill_id}" in model.messages[1].content
    c02 = next(s for s in result.step_audit["steps"] if s["step_id"] == "C02")
    assert c02["detail"]["method_skill_id"] == contract.skill_id


def test_05a_always_on_missing_blocks_model(monkeypatch):
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)

    def fail(_genre):
        raise generation_support.GenerationSupportError(
            "ALWAYS_ON_MISSING", "required always_on skills unavailable")

    monkeypatch.setattr(create_service, "load_generation_skills", fail)
    model = FakeMasterModel(_payload(ctx))
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, model)
    assert exc.value.code == "ALWAYS_ON_MISSING"
    assert model.calls == 0


def test_05b_wrong_method_card_blocks_model(monkeypatch):
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)

    def fail(_genre):
        raise generation_support.GenerationSupportError(
            "GENRE_CARD_MISSING", "method card not injected")

    monkeypatch.setattr(create_service, "load_generation_skills", fail)
    model = FakeMasterModel(_payload(ctx))
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, model)
    assert exc.value.code == "GENRE_CARD_MISSING"
    assert model.calls == 0


def test_06_no_retrieval_or_evidence_pack_creation(monkeypatch):
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)

    def forbidden(*args, **kwargs):
        raise AssertionError("retrieval/build_evidence_pack/Legacy must not be called")

    monkeypatch.setattr(kb_local, "retrieve_statements", forbidden)
    monkeypatch.setattr(user_materials, "normalize_user_materials", forbidden)
    monkeypatch.setattr(user_materials, "merge_evidence", forbidden)
    monkeypatch.setattr(generation_support, "build_evidence_pack", forbidden, raising=False)
    monkeypatch.setattr(story_post_gen, "run_story_post_generation", forbidden)
    assert _generate(store, tid, FakeMasterModel(_payload(ctx))).draft.title


def test_07a_invalid_json_rejected():
    store, _, tid = _ready()
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(raw="{invalid"))
    assert exc.value.code == "OUTPUT_INVALID"


def test_07b_empty_text_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, text="   ")
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "OUTPUT_INVALID"


def test_07c_missing_evidence_map_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx)
    del payload["evidence_map"]
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "EVIDENCE_MAP_MISSING"


def test_08a_unknown_evidence_id_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx)
    payload["evidence_map"][0]["evidence_ids"] = ["unknown-evidence"]
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "EVIDENCE_ID_MISSING"


def test_08b_unlocated_claim_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx)
    payload["evidence_map"][0]["claim_text"] = "正文里没有这句话"
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "CLAIM_TEXT_UNLOCATED"


def test_09_model_cannot_forge_system_fields():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result = _generate(store, tid, FakeMasterModel(_payload(ctx)))
    assert result.draft.task_id == tid
    assert result.draft.plan_revision == ctx.plan_revision
    assert result.draft.evidence_pack_id == ctx.evidence_pack_id
    assert "language" not in result.draft.__dataclass_fields__
    assert ctx.task_context.language == "English"
    assert "human_review" not in result.draft.__dataclass_fields__


def test_10_concurrent_same_task_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    seen = {}

    def on_invoke():
        try:
            generate_content_master(tid, session_store=store, generator=FakeMasterModel(_payload(ctx)))
        except ContentMasterError as exc:
            seen["code"] = exc.code

    model = FakeMasterModel(_payload(ctx), on_invoke=on_invoke)
    result = _generate(store, tid, model)
    assert seen["code"] == "GENERATION_IN_FLIGHT"
    assert model.calls == 1
    assert result.draft.title


def test_11_state_change_during_model_rejects_stale_result():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)

    def on_invoke():
        store.get(tid).plan.title = "生成期间被改坏的标题"

    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(_payload(ctx), on_invoke=on_invoke))
    assert exc.value.code == "STALE_CREATE_CONTEXT"


def test_12_model_failure_releases_reservation():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    bad = FakeMasterModel(error=RuntimeError("offline model failure"))
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, bad)
    assert exc.value.code == "MODEL_EXECUTION_FAILED"
    assert _generate(store, tid, FakeMasterModel(_payload(ctx))).draft.title


def test_13_no_content_version_or_claim_writes(monkeypatch):
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    versions = ContentVersionStore()
    claims = ClaimStore()
    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "claim_store", claims)
    _generate(store, tid, FakeMasterModel(_payload(ctx)))
    assert len(versions._versions) == 0
    assert len(claims._claims) == 0


def test_14_workflow_stage_not_advanced():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    before = store.snapshot(tid)["workflow"]
    _generate(store, tid, FakeMasterModel(_payload(ctx)))
    after = store.snapshot(tid)["workflow"]
    assert before == after
    assert after["stage"] == "CREATE"


def test_15_formal_endpoint_still_not_wired(monkeypatch):
    store, _, tid = _ready()
    monkeypatch.setattr(api_main, "story_session_store", store)
    monkeypatch.setattr(api_main, "workflow_state_machine", store.machine)

    def forbidden(**kwargs):
        raise AssertionError("formal Create must not call composer")

    monkeypatch.setattr(story_post_gen, "run_story_post_generation", forbidden)
    resp = TestClient(api_main.app).post("/api/posts/generate", json={
        "task_id": tid, "theme": SUZHOU, "genre": "post", "language": "English",
        "platform": "Instagram"})
    # S1-1D: formal Story Task is routed to the formal service; without a
    # configured model it fails closed with 503, never falls back to Legacy.
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "MODEL_UNAVAILABLE"
    assert resp.json()["detail"]["gate"] == "create"


def test_16_legacy_generation_unchanged(monkeypatch):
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
    resp = TestClient(api_main.app).post("/api/posts/generate", json={
        "theme": SUZHOU, "genre": "post"})
    assert resp.status_code == 200
    assert len(calls) == 1
    assert len(versions._versions) == 1


def test_17_audit_reports_unexecuted_transcreation():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result = _generate(store, tid, FakeMasterModel(_payload(ctx)))
    audit = result.step_audit
    assert check_audit(audit) == []
    assert audit["verdict"] == "INCOMPLETE"
    assert "C06" in audit["not_run"]


# --------------------------------------------------------------------------- #
# S1-1B-FIX: candidate contract, prompt boundary, strict output, Skill config
# --------------------------------------------------------------------------- #

def test_18_candidate_references_are_never_supported():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result = _generate(store, tid, FakeMasterModel(_payload(ctx)))
    assert result.draft.evidence_map
    for row in result.draft.evidence_map:
        assert row["support_status"] == "NOT_EVALUATED"
        assert "Part 1 pending" in row["notes"]
        assert row["action"] == "needs_human"


def test_19_unrelated_year_candidate_is_only_pending():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    payload = _payload(ctx, text="苏绣在1999年出现于一份名录。", evidence_map=[
        {"claim_id": "C1", "claim_text": "苏绣在1999年出现于一份名录",
         "claim_type": "number", "evidence_ids": [ids[0]]},
    ])
    result = _generate(store, tid, FakeMasterModel(payload))
    row = result.draft.evidence_map[0]
    assert row["support_status"] == "NOT_EVALUATED"
    assert "1999" in row["claim_text"]


def test_20_task_material_not_sent_to_model():
    store, pack, tid = _ready()
    store.get(tid).task.user_materials = "SECRET_RAW_MATERIAL_SHOULD_NOT_LEAK"
    ctx = create_service.prepare_create_context(tid, session_store=store)
    model = FakeMasterModel(_payload(ctx))
    _generate(store, tid, model)
    prompt = model.messages[1].content
    assert "SECRET_RAW_MATERIAL_SHOULD_NOT_LEAK" not in prompt
    assert "不含用户原始资料正文" in prompt
    assert ctx.evidence_pack.items[0].statement in prompt


def test_21a_title_must_be_string():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, title=["假标题"])
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "OUTPUT_INVALID"


def test_21b_text_must_be_string():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, text={"text": "假正文"})
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "OUTPUT_INVALID"


def test_21c_research_gaps_elements_must_be_strings():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, research_gaps=[123])
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "OUTPUT_INVALID"


def test_21d_invalid_claim_id_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx)
    payload["evidence_map"][0]["claim_id"] = "c1"
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "EVIDENCE_MAP_INVALID"


def test_21e_duplicate_claim_id_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx)
    payload["evidence_map"][1]["claim_id"] = "C1"
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "DUPLICATE_CLAIM_ID"


def test_21f_english_master_rejected_without_ratio_threshold():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, text="Suzhou embroidery is a living craft.", evidence_map=[])
    with pytest.raises(ContentMasterError) as exc:
        _generate(store, tid, FakeMasterModel(payload))
    assert exc.value.code == "OUTPUT_NOT_CHINESE"


def test_22_missing_span_and_unknown_source_type_are_honest():
    store, pack, tid = _ready()
    canonical = store.evidence_pack_store._packs[pack.evidence_pack_id]
    canonical.sources[0].source_type = ""
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result = _generate(store, tid, FakeMasterModel(_payload(ctx)))
    row = result.draft.evidence_map[0]
    link = row["evidence_links"][0]
    assert row["quote_original"] == ""
    assert "ORIGINAL_SPAN_MISSING" in link["notes"]
    assert row["source_type"] == ""
    assert "SOURCE_TYPE_UNKNOWN" in link["notes"]


def test_23_multi_evidence_rows_keep_source_mapping_separate():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    payload = _payload(ctx)
    payload["evidence_map"][0]["evidence_ids"] = ids
    result = _generate(store, tid, FakeMasterModel(payload))
    rows = result.draft.evidence_map
    assert len(rows) == 2
    multi = rows[0]
    assert multi["claim_id"] == "C1"
    assert multi["evidence_ids"] == ids
    assert len(multi["evidence_links"]) == 2
    assert multi["source_type"] == "" and multi["locator"] == ""
    assert "MULTI_EVIDENCE_USE" in multi["notes"]
    assert len({row["claim_id"] for row in rows}) == len(rows)


def test_24_real_registry_injects_required_rules_and_method_card():
    bundle = generation_support.load_generation_skills("post")
    assert "intl_comm" in bundle.skill_ids
    assert "evidence_user_materials" in bundle.skill_ids
    assert "TeamSkill::intl_comm" in bundle.loaded.text
    assert "TeamSkill::evidence_user_materials" in bundle.loaded.text
    assert contract_for("post").method_path in bundle.loaded.files


def _patched_registry(monkeypatch, tmp_path, mutate):
    cfg = yaml.safe_load(Path("config/skills.yaml").read_text(encoding="utf-8"))
    mutate(cfg)
    path = tmp_path / "skills.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(skill_registry, "get_config_path", lambda name: path)
    skill_registry.clear_skill_registry_cache()


def test_25a_missing_always_on_config_blocks(monkeypatch, tmp_path):
    def mutate(cfg):
        cfg["manual_activation"]["always_on"].remove("evidence_user_materials")

    _patched_registry(monkeypatch, tmp_path, mutate)
    try:
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_generation_skills("post")
        assert exc.value.code == "ALWAYS_ON_MISSING"
    finally:
        skill_registry.clear_skill_registry_cache()


def test_25b_disabled_always_on_config_blocks(monkeypatch, tmp_path):
    def mutate(cfg):
        cfg["skills"]["intl_comm"]["enabled"] = False

    _patched_registry(monkeypatch, tmp_path, mutate)
    try:
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_generation_skills("post")
        assert exc.value.code == "ALWAYS_ON_MISSING"
    finally:
        skill_registry.clear_skill_registry_cache()


def test_25c_wrong_method_card_path_blocks(monkeypatch, tmp_path):
    def mutate(cfg):
        cfg["skills"]["china_story_post"]["file"] = "skills/no-such-method-card.md"

    _patched_registry(monkeypatch, tmp_path, mutate)
    try:
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_generation_skills("post")
        assert exc.value.code == "SKILL_LOAD_FAILED"
    finally:
        skill_registry.clear_skill_registry_cache()


def test_26_unknown_task_is_not_generation_in_flight():
    store, _, tid = _ready()
    model = FakeMasterModel(raw="{}")
    with pytest.raises(ContentMasterError) as exc:
        generate_content_master("unknown-task", session_store=store, generator=model)
    assert exc.value.code == "TASK_NOT_FOUND"
    assert model.calls == 0
    # Existing task remains reservable after the failed unknown-task call.
    ctx = create_service.prepare_create_context(tid, session_store=store)
    assert _generate(store, tid, FakeMasterModel(_payload(ctx))).draft.title


def test_27_title_claim_is_locatable_and_candidate():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _payload(ctx, title="苏绣以精细著称", text="镇湖聚集大量绣娘，形成苏绣产业聚集地。")
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    payload["evidence_map"] = [{
        "claim_id": "C1", "claim_text": "苏绣以精细著称",
        "claim_type": "fact", "evidence_ids": [ids[0]],
    }]
    result = _generate(store, tid, FakeMasterModel(payload))
    assert result.draft.title == "苏绣以精细著称"
    assert result.draft.evidence_map[0]["claim_text"] == "苏绣以精细著称"
    assert result.draft.evidence_map[0]["support_status"] == "NOT_EVALUATED"
