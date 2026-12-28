"""S1-1C — Transcreation target generation (offline TEST DOUBLE only)."""
from __future__ import annotations

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

import api.create_service as create_service
import api.main as api_main
import utils.skill_registry as skill_registry
from api.claim_store import ClaimStore
from api.create_service import ContentMasterError, generate_formal_pair
from api.evidence_store import EvidencePackStore
from api.versioning import ContentVersionStore
from tools import generation_support, story_post_gen
from tools.transcreation_gen import OUTPUT_KEY_BY_GENRE
from utils.skill_registry import SkillLoadError
from test_content_master_generation import (
    FakeMasterModel,
    _payload,
    _ready,
)


def _target_payload(ctx, **updates):
    key = OUTPUT_KEY_BY_GENRE[ctx.task_context.genre]
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    base = {
        "language": "German",  # deliberately fake system field
        "task_id": "fake-target-task",
        "evidence_pack_id": "fake-target-pack",
        key: "Suzhou embroidery is prized for its fine stitching. Zhenhu is home to many embroiderers.",
        "evidence_map": [
            {"claim_id": "C1", "claim_text": "Suzhou embroidery is prized for its fine stitching",
             "claim_type": "fact", "evidence_ids": [ids[0]]},
            {"claim_id": "C2", "claim_text": "Zhenhu is home to many embroiderers",
             "claim_type": "fact", "evidence_ids": [ids[1]]},
        ],
        "research_gaps": [],
    }
    base.update(updates)
    return base


def _pair(store, tid, master_model=None, target_model=None, ctx=None):
    if ctx is None:
        ctx = create_service.prepare_create_context(tid, session_store=store)
    master_model = master_model or FakeMasterModel(_payload(ctx))
    target_model = target_model or FakeMasterModel(_target_payload(ctx))
    result = generate_formal_pair(
        tid, session_store=store,
        master_generator=master_model, target_generator=target_model)
    return result, master_model, target_model


def _expect(code, store, tid, master_model=None, target_model=None):
    with pytest.raises(ContentMasterError) as exc:
        _pair(store, tid, master_model=master_model, target_model=target_model)
    assert exc.value.code == code
    return exc.value


# --------------------------------------------------------------------------- #
# normal pair / six genres / non-English target
# --------------------------------------------------------------------------- #

def test_01_pair_success_and_two_audits():
    store, _, tid = _ready()
    result, master, target = _pair(store, tid)
    assert result.master.title and result.target.content
    assert master.calls == 1 and target.calls == 1
    assert result.master_audit["verdict"] == "INCOMPLETE"
    assert result.target_audit["verdict"] == "INCOMPLETE"
    assert "C06" in result.master_audit["not_run"]
    assert "C06" in result.target_audit["not_run"]


def test_02_both_prompts_share_trusted_context():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result, master, target = _pair(store, tid, ctx=ctx)
    assert "一线千针：苏绣的精细与传承" in master.messages[1].content
    assert result.master.text in target.messages[1].content
    assert "一线千针：苏绣的精细与传承" in target.messages[1].content
    assert "苏绣为中国四大名绣之一" in master.messages[1].content
    assert "苏绣为中国四大名绣之一" in target.messages[1].content
    assert result.master.plan_revision == ctx.plan_revision
    assert result.target.plan_revision == ctx.plan_revision


def test_03_target_prompt_contains_actual_transcreation_method():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    _, _, target = _pair(store, tid, ctx=ctx)
    prompt = target.messages[1].content
    assert "实际加载的 Transcreation 方法正文" in prompt
    assert "三段结构" in prompt  # actual transcreation.md body, not just filename
    assert "TeamSkill::china_story_transcreation" in prompt
    assert "中文的铺垫式开头" in prompt
    assert "只输出 JSON" in prompt


def test_03b_prompt_states_existing_genre_fields_without_new_requirements():
    store, _, tid = _ready(genre="news")
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    payload["headline"] = "Suzhou embroidery"
    payload["dateline"] = "SUZHOU —"
    _, _, target = _pair(store, tid, target_model=FakeMasterModel(payload), ctx=ctx)
    prompt = target.messages[1].content
    assert "必需字段：article" in prompt
    assert "headline" in prompt and "dateline" in prompt and "wire_plan" in prompt
    assert "quotes_used" in prompt and "不得编造标题、日期、引语" in prompt


def test_04_raw_user_materials_not_sent_to_either_stage():
    store, _, tid = _ready()
    store.get(tid).task.user_materials = "SECRET_USER_MATERIAL_MUST_NOT_LEAK"
    ctx = create_service.prepare_create_context(tid, session_store=store)
    _, master, target = _pair(store, tid, ctx=ctx)
    assert "SECRET_USER_MATERIAL_MUST_NOT_LEAK" not in master.messages[1].content
    assert "SECRET_USER_MATERIAL_MUST_NOT_LEAK" not in target.messages[1].content
    assert "不含用户原始资料正文" in target.messages[1].content


@pytest.mark.parametrize("genre", sorted(OUTPUT_KEY_BY_GENRE))
def test_05_six_genres_use_their_own_output_key(genre):
    store, _, tid = _ready(genre=genre)
    ctx = create_service.prepare_create_context(tid, session_store=store)
    target_payload = _target_payload(ctx)
    result, _, _ = _pair(store, tid, target_model=FakeMasterModel(target_payload), ctx=ctx)
    assert result.target.genre == genre
    assert result.target.content == target_payload[OUTPUT_KEY_BY_GENRE[genre]]
    assert result.target.language == "English"
    assert result.target.evidence_map


def test_06_non_english_target_language():
    store, _, tid = _ready()
    store.get(tid).task.language = "French"
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    key = OUTPUT_KEY_BY_GENRE[ctx.task_context.genre]
    payload[key] = "La broderie de Suzhou est réputée pour sa finesse. Zhenhu réunit de nombreuses brodeuses."
    payload["evidence_map"][0]["claim_text"] = "La broderie de Suzhou est réputée pour sa finesse"
    payload["evidence_map"][1]["claim_text"] = "Zhenhu réunit de nombreuses brodeuses"
    result, _, _ = _pair(store, tid, target_model=FakeMasterModel(payload), ctx=ctx)
    assert result.target.language == "French"
    assert result.target.content.startswith("La broderie")


def test_06b_chinese_dominant_body_with_stray_english_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    payload["post"] = "苏绣是中国传统手工艺，Suzhou embroidery Instagram 的绣娘以精细针法著称，这是一段中文主体正文，内容明显超过十五个汉字。"
    payload["evidence_map"][0]["claim_text"] = "苏绣是中国传统手工艺"
    with pytest.raises(ContentMasterError) as exc:
        _pair(store, tid, target_model=FakeMasterModel(payload), ctx=ctx)
    assert exc.value.code == "OUTPUT_LANGUAGE_MISMATCH"


def test_07_target_system_fields_cannot_be_forged():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    result, _, _ = _pair(store, tid, target_model=FakeMasterModel(payload), ctx=ctx)
    assert result.target.task_id == tid
    assert result.target.plan_revision == ctx.plan_revision
    assert result.target.evidence_pack_id == ctx.evidence_pack_id
    assert result.target.language == "English"


# --------------------------------------------------------------------------- #
# strict target output
# --------------------------------------------------------------------------- #

def test_08_invalid_json_rejected():
    store, _, tid = _ready()
    _expect("OUTPUT_INVALID", store, tid, target_model=FakeMasterModel(raw="{broken"))


def test_09_empty_or_non_string_body_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    key = OUTPUT_KEY_BY_GENRE[ctx.task_context.genre]
    for value in ("   ", ["not", "a", "string"], {"body": "x"}):
        payload = _target_payload(ctx, **{key: value})
        _expect("OUTPUT_INVALID", store, tid, target_model=FakeMasterModel(payload))


def test_10_wrong_genre_body_key_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    payload["article"] = payload.pop("post")  # post task must not accept article
    _expect("OUTPUT_GENRE_KEY_MISMATCH", store, tid, target_model=FakeMasterModel(payload))


def test_11_unknown_evidence_id_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    payload["evidence_map"][0]["evidence_ids"] = ["unknown"]
    _expect("EVIDENCE_ID_MISSING", store, tid, target_model=FakeMasterModel(payload))


def test_12_target_claim_must_locate_in_target_text():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    payload["evidence_map"][0]["claim_text"] = "这句话不在目标稿正文中"
    _expect("CLAIM_TEXT_UNLOCATED", store, tid, target_model=FakeMasterModel(payload))


def test_13_target_candidate_status_is_not_evaluated():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    result, _, _ = _pair(store, tid, ctx=ctx)
    assert all(row["support_status"] == "NOT_EVALUATED" for row in result.target.evidence_map)
    assert all(row["action"] == "needs_human" for row in result.target.evidence_map)


def test_14_multi_evidence_claim_id_stays_stable():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    payload = _target_payload(ctx)
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    payload["evidence_map"] = [{
        "claim_id": "C1", "claim_text": "Suzhou embroidery is prized for its fine stitching",
        "claim_type": "fact", "evidence_ids": ids,
    }]
    result, _, _ = _pair(store, tid, target_model=FakeMasterModel(payload), ctx=ctx)
    row = result.target.evidence_map[0]
    assert row["claim_id"] == "C1"
    assert row["evidence_ids"] == ids
    assert len(row["evidence_links"]) == 2
    assert all(link["source_id"] for link in row["evidence_links"])
    # Re-consume the candidate contract with the same stable claim_id.
    from tools.generation_support import validate_evidence_map
    again = validate_evidence_map(result.target.evidence_map, text=result.target.content,
                                  evidence_pack=ctx.evidence_pack)
    assert len(again) == 1 and again[0]["claim_id"] == "C1"


# --------------------------------------------------------------------------- #
# Skill loading boundaries
# --------------------------------------------------------------------------- #

def test_15_missing_transcreation_registration_blocks():
    cfg = __import__("yaml").safe_load(open("config/skills.yaml", encoding="utf-8"))
    # direct loader-level test with a config that lacks transcreation
    import yaml
    cfg["skills"].pop("china_story_transcreation")
    path = __import__("pathlib").Path("config/skills.yaml")
    original = path.read_text(encoding="utf-8")
    try:
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        skill_registry.clear_skill_registry_cache()
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_transcreation_skills("post")
        assert exc.value.code == "SKILL_LOAD_FAILED"
    finally:
        path.write_text(original, encoding="utf-8")
        skill_registry.clear_skill_registry_cache()


def test_16_transcreation_budget_conflict(monkeypatch):
    monkeypatch.setattr(generation_support, "MAX_INJECTED_SKILL_CHARS", 1000)
    with pytest.raises(generation_support.GenerationSupportError) as exc:
        generation_support.load_transcreation_skills("post")
    assert exc.value.code == "SKILL_BUDGET_CONFLICT"


def test_17_wrong_existing_method_card_rejected():
    # A real existing card from another genre must not satisfy the post contract.
    import yaml
    from pathlib import Path
    cfg = yaml.safe_load(Path("config/skills.yaml").read_text(encoding="utf-8"))
    cfg["skills"]["china_story_post"]["file"] = "skills/china-story-generation/references/genres/news.md"
    path = Path("config/skills.yaml"); original = path.read_text(encoding="utf-8")
    try:
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        skill_registry.clear_skill_registry_cache()
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_transcreation_skills("post")
        assert exc.value.code == "METHOD_CARD_PATH_MISMATCH"
    finally:
        path.write_text(original, encoding="utf-8")
        skill_registry.clear_skill_registry_cache()


# --------------------------------------------------------------------------- #
# failure, reservation, context isolation, no writes
# --------------------------------------------------------------------------- #

def test_18_master_failure_does_not_call_target():
    store, _, tid = _ready()
    target = FakeMasterModel(raw="{}")
    _expect("MODEL_EXECUTION_FAILED", store, tid,
            master_model=FakeMasterModel(error=RuntimeError("offline")),
            target_model=target)
    assert target.calls == 0


def test_19_context_change_after_master_stops_target():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    target = FakeMasterModel(_target_payload(ctx))

    def mutate():
        store.get(tid).plan.title = "母稿阶段被改坏"

    _expect("STALE_CREATE_CONTEXT", store, tid,
            master_model=FakeMasterModel(_payload(ctx), on_invoke=mutate),
            target_model=target)
    assert target.calls == 0


def test_20_context_change_during_target_rejects_result():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)

    def mutate():
        store.get(tid).plan.title = "目标稿阶段被改坏"

    _expect("STALE_CREATE_CONTEXT", store, tid,
            target_model=FakeMasterModel(_target_payload(ctx), on_invoke=mutate))


def test_21_target_failure_releases_reservation_and_retry_works():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    _expect("MODEL_EXECUTION_FAILED", store, tid,
            target_model=FakeMasterModel(error=RuntimeError("offline")))
    result, _, _ = _pair(store, tid, ctx=ctx)
    assert result.target.content


def test_22_same_task_concurrent_pair_rejected():
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    seen = {}

    def on_invoke():
        try:
            generate_formal_pair(tid, session_store=store,
                                 master_generator=FakeMasterModel(_payload(ctx)),
                                 target_generator=FakeMasterModel(_target_payload(ctx)))
        except ContentMasterError as exc:
            seen["code"] = exc.code

    result, _, _ = _pair(
        store, tid,
        master_model=FakeMasterModel(_payload(ctx), on_invoke=on_invoke),
        target_model=FakeMasterModel(_target_payload(ctx)), ctx=ctx)
    assert seen["code"] == "GENERATION_IN_FLIGHT"
    assert result.target.content


def test_23_no_version_claim_or_stage_writes(monkeypatch):
    store, _, tid = _ready()
    ctx = create_service.prepare_create_context(tid, session_store=store)
    versions, claims = ContentVersionStore(), ClaimStore()
    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "claim_store", claims)
    before = store.snapshot(tid)["workflow"]
    _pair(store, tid, ctx=ctx)
    assert len(versions._versions) == 0
    assert len(claims._claims) == 0
    assert store.snapshot(tid)["workflow"] == before


def test_24_formal_endpoint_still_not_wired(monkeypatch):
    store, _, tid = _ready()
    monkeypatch.setattr(api_main, "story_session_store", store)
    monkeypatch.setattr(api_main, "workflow_state_machine", store.machine)
    monkeypatch.setattr(story_post_gen, "run_story_post_generation",
                        lambda **kw: (_ for _ in ()).throw(AssertionError("must not call")))
    resp = TestClient(api_main.app).post("/api/posts/generate", json={
        "task_id": tid, "theme": "苏绣", "genre": "post",
        "language": "English", "platform": "Instagram"})
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "MODEL_UNAVAILABLE"


def test_25_legacy_behavior_unchanged(monkeypatch):
    versions, packs, claims = ContentVersionStore(), EvidencePackStore(), ClaimStore()
    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return {"post": "Suzhou embroidery is a living craft.",
                "_evidence_pack": deepcopy({
                    "evidence_pack_id": "ep_s11c_legacy",
                    "items": [{"evidence_id": "ev_s11c", "source_id": "src_s11c",
                               "statement": "苏绣是中国传统手工艺。", "category": "culture", "spans": []}],
                    "sources": [{"source_id": "src_s11c", "uri": "https://example.org/f",
                                 "title": "Test", "source_type": "test"}],
                    "status": "ready"}),
                "hashtags": ["#Suzhou"]}

    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "evidence_pack_store", packs)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "claim_extractor", __import__("api.claim_extraction", fromlist=["DeterministicClaimExtractor"]).DeterministicClaimExtractor())
    monkeypatch.setattr(story_post_gen, "run_story_post_generation", fake_generate)
    resp = TestClient(api_main.app).post("/api/posts/generate", json={"theme": "苏绣", "genre": "post"})
    assert resp.status_code == 200
    assert len(calls) == 1
    assert len(versions._versions) == 1


def test_26_empty_transcreation_reference_blocks(tmp_path):
    import yaml
    from pathlib import Path
    empty = tmp_path / "empty_transcreation.md"
    empty.write_text("   \n", encoding="utf-8")
    cfg = yaml.safe_load(Path("config/skills.yaml").read_text(encoding="utf-8"))
    cfg["skills"]["china_story_transcreation"]["file"] = str(empty)
    path = Path("config/skills.yaml"); original = path.read_text(encoding="utf-8")
    try:
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        skill_registry.clear_skill_registry_cache()
        with pytest.raises(generation_support.GenerationSupportError) as exc:
            generation_support.load_transcreation_skills("post")
        assert exc.value.code == "SKILL_LOAD_FAILED"
    finally:
        path.write_text(original, encoding="utf-8")
        skill_registry.clear_skill_registry_cache()
