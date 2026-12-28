"""S1-1D — Formal Create persistence, HTTP and safety tests (offline only)."""
from __future__ import annotations

import threading
import time
from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.create_service as create_service
import api.main as api_main
import api.story_router as story_router
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.create_service import (
    ContentMasterError,
    CreateContextError,
    DEFAULT_GENERATION_AUDIT_STORE,
    create_formal_task,
    prepare_create_context,
)
from api.evidence_store import EvidencePackStore
from api.versioning import ContentVersionStore
from api.workflow import WorkflowError
from utils.step_audit import check_audit
from test_content_master_generation import (
    FakeMasterModel,
    _gate_b_judge,
    _payload,
    _prepare,
    _ready,
)
from test_transcreation_generation import _target_payload
import api.gate_b_service as gate_b
from tools import kb_local, story_post_gen, user_materials


def _deps():
    return ContentVersionStore(), ClaimStore(), DeterministicClaimExtractor()


def _run(store, tid, *, target_updates=None, mgen=None, tgen=None, deps=None):
    versions, claims, extractor = deps or _deps()
    ctx = prepare_create_context(tid, session_store=store)
    mgen = mgen or FakeMasterModel(_payload(ctx))
    payload = _target_payload(ctx)
    if target_updates:
        payload.update(target_updates)
    tgen = tgen or FakeMasterModel(payload)
    result = create_formal_task(
        tid, session_store=store, version_store=versions, claim_store=claims,
        claim_extractor=extractor, master_generator=mgen, target_generator=tgen)
    return result, versions, claims, mgen, tgen, ctx


def _http_app():
    app = FastAPI()
    app.include_router(story_router.router)
    return TestClient(app)


def _bind_router(monkeypatch, store, versions, claims, extractor, models):
    monkeypatch.setattr(story_router, "story_session_store", store)
    story_router.bind_evidence_pack_store(store.evidence_pack_store)
    story_router.bind_formal_create_dependencies(versions, claims, extractor)
    it = iter(models)

    def factory():
        return next(it)

    monkeypatch.setattr(create_service, "get_text_generation_model", factory)


# --------------------------------------------------------------------------- #
# normal success and provenance
# --------------------------------------------------------------------------- #

def test_01_formal_create_saves_two_bound_versions_and_advances():
    store, pack, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    result, versions, claims, _, _, _ = _run(store, tid)

    master_id = result["master_content_version_id"]
    target_id = result["content_version_id"]
    assert master_id != target_id
    assert result["master_ref"] == master_id
    assert result["workflow"]["stage"] == "REVISE_AUDIT"
    assert result["workflow"]["formal_master_version_id"] == master_id
    assert result["workflow"]["formal_target_version_id"] == target_id

    master = versions.get_version(master_id)
    target = versions.get_version(target_id)
    assert master.content_role == "master" and target.content_role == "target"
    assert master.parent_version_id is None and master.master_ref is None
    assert target.parent_version_id is None and target.master_ref == master_id
    assert master.language == "zh-CN" and target.language == "English"
    assert master.plan_revision == target.plan_revision == ctx.plan_revision
    assert master.evidence_pack_id == target.evidence_pack_id == pack.evidence_pack_id
    assert master.status == target.status == "Draft"
    assert master.content.startswith("针线之间的苏绣")
    assert "苏绣以精细雅洁著称" in master.content
    assert master.evidence_map and target.evidence_map
    assert all(r["support_status"] == "NOT_EVALUATED" for r in target.evidence_map)
    assert result["master_step_audit"]["verdict"] == "COMPLETE"
    assert result["target_step_audit"]["verdict"] == "COMPLETE"
    assert "C06" in result["master_step_audit"]["completed"]
    assert "C06" in result["target_step_audit"]["completed"]
    assert check_audit(result["master_step_audit"]) == []
    assert check_audit(result["target_step_audit"]) == []
    saved_master = DEFAULT_GENERATION_AUDIT_STORE.get(master_id)
    saved_target = DEFAULT_GENERATION_AUDIT_STORE.get(target_id)
    assert saved_master["completed"][-1] == "C06" and saved_target["completed"][-1] == "C06"
    c06 = next(x for x in saved_target["steps"] if x["step_id"] == "C06")
    assert c06["detail"]["human_review"] == "PENDING"
    assert c06["detail"]["publishable"] is False and c06["detail"]["published"] is False
    checks = c06["detail"]["self_check"]
    assert checks["unique_genre_card"] == "PASS"
    assert checks["every_fact_citable"].startswith("NOT_VERIFIED")
    assert checks["no_fabricated_quote_or_link"].startswith("PENDING_HUMAN")
    assert checks["master_target_consistent"].startswith("NOT_VERIFIED")
    assert "PASS" not in checks["every_fact_citable"]


@pytest.mark.parametrize("genre", ["post", "news", "feature", "indepth", "script", "faq"])
def test_02_six_genres_save_body_and_companion_fields(genre):
    store, _, tid = _ready(genre=genre)
    ctx = prepare_create_context(tid, session_store=store)
    key = __import__("tools.transcreation_gen", fromlist=["OUTPUT_KEY_BY_GENRE"]).OUTPUT_KEY_BY_GENRE[genre]
    updates = {}
    if genre == "post":
        updates = {"five_w": {"who": "绣娘"}, "hashtags": [], "title_or_hook": "A stitch"}
    elif genre == "news":
        updates = {"headline": "Suzhou embroidery legacy", "dateline": "SUZHOU —",
                   "wire_plan": {"angle": "craft"}, "quotes_used": ["Fine stitching"]}
    else:
        updates = {"title_or_hook": "A stitch", "hashtags": []}
    result, versions, claims, _, _, _ = _run(store, tid, target_updates=updates)
    if genre != "news":
        assert result["target"]["genre_output"]["hashtags"] == []
    target = versions.get_version(result["content_version_id"])
    assert key in _target_payload(ctx)
    assert target.genre == genre
    assert target.content.strip()
    if genre == "news":
        assert target.content.startswith("Suzhou embroidery legacy")
        assert "SUZHOU —" in target.content
        assert target.genre_output["headline"] == "Suzhou embroidery legacy"
        assert target.genre_output["wire_plan"] == {"angle": "craft"}
    elif genre == "post":
        assert target.genre_output["five_w"] == {"who": "绣娘"}
        assert target.genre_output["hashtags"] == []
        assert target.content.startswith("A stitch")
        # One canonical claim per assertion, including the displayed title/hook.
        assert all(cid.startswith("clm_") for cid in target.claim_ids)
    else:
        assert target.genre_output["title_or_hook"] == "A stitch"
        assert target.content.startswith("A stitch")
    assert target.claim_ids


def test_03_claim_snapshots_are_canonical_and_candidates_stay_local():
    store, pack, tid = _ready()
    result, versions, claims, _, _, _ = _run(store, tid)
    target = versions.get_version(result["content_version_id"])
    master = versions.get_version(result["master_content_version_id"])
    assert all(cid.startswith("clm_") for cid in target.claim_ids)
    assert all(cid.startswith("clm_") for cid in master.claim_ids)
    assert len(claims.get_many(pack.evidence_pack_id, target.claim_ids)) == len(target.claim_ids)
    assert master.evidence_map[0]["claim_id"] == "C1"
    assert target.evidence_map[0]["claim_id"] == "C1"
    assert "C1" not in target.claim_ids
    assert master.claim_ids != target.claim_ids


def test_04_multiple_tasks_share_pack_without_claim_pollution():
    store, pack, tid = _ready()
    deps = _deps()
    first, versions, claims, _, _, _ = _run(store, tid, deps=deps)
    first_master = versions.get_version(first["master_content_version_id"])
    first_target = versions.get_version(first["content_version_id"])
    before_claims = len(claims)

    tid2 = _prepare(store, pack)
    gate_b.run_gate_b_check(tid2, judge=_gate_b_judge(store, tid2, pack), session_store=store)
    store.enter_create(tid2)
    second, _, _, _, _, _ = _run(store, tid2, deps=deps)
    assert first_master.content_version_id != second["master_content_version_id"]
    assert first_target.content_version_id != second["content_version_id"]
    assert versions.get_history(tid) == [first_master, first_target]
    assert versions.get_history(tid2)[0].master_ref is None
    assert versions.get_history(tid2)[1].master_ref == second["master_content_version_id"]
    assert len(claims) >= before_claims
    # Shared pack claims are immutable snapshots; no cross-version overwrite.
    assert claims.get(pack.evidence_pack_id, first_target.claim_ids[0]) is not None


def test_05_formal_create_does_not_call_retrieval_or_legacy(monkeypatch):
    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)

    def forbidden(*args, **kwargs):
        raise AssertionError("retrieval/legacy must not be called")

    monkeypatch.setattr(kb_local, "retrieve_statements", forbidden)
    monkeypatch.setattr(user_materials, "normalize_user_materials", forbidden)
    monkeypatch.setattr(user_materials, "merge_evidence", forbidden)
    monkeypatch.setattr(story_post_gen, "run_story_post_generation", forbidden)
    result, versions, _, _, _, _ = _run(store, tid)
    assert versions.get_version(result["content_version_id"]).content


def test_06_unknown_task_and_gate_failure_have_no_model_or_write():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    m = FakeMasterModel(raw="{}")
    with pytest.raises((ContentMasterError, CreateContextError)) as exc:
        create_formal_task(
            "missing-task", session_store=store, version_store=versions,
            claim_store=claims, claim_extractor=extractor,
            master_generator=m, target_generator=m)
    assert exc.value.code == "TASK_NOT_FOUND"
    assert m.calls == 0 and len(versions._versions) == 0 and len(claims) == 0

    store.machine.get(tid).gates.pop("B", None)
    ctx = None
    with pytest.raises((ContentMasterError, CreateContextError)) as exc2:
        _run(store, tid, mgen=m, tgen=m)
    assert exc2.value.code == "GATE_B_MISSING"
    assert m.calls == 0 and len(versions._versions) == 0 and len(claims) == 0


# --------------------------------------------------------------------------- #
# HTTP endpoints and adapter
# --------------------------------------------------------------------------- #

def test_07_formal_http_endpoint_uses_server_context_only(monkeypatch):
    store, pack, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    _bind_router(monkeypatch, store, versions, claims, extractor,
                 [FakeMasterModel(_payload(ctx)), FakeMasterModel(_target_payload(ctx))])
    client = _http_app()
    forged = {"plan": {"title": "CLIENT FORGED PLAN"}, "evidence_pack": {"evidence_pack_id": "forged"},
              "gate": "SUFFICIENT", "master": "forged target"}
    bad = client.post(f"/api/story-tasks/{tid}/create", json=forged)
    assert bad.status_code == 422
    assert len(versions._versions) == 0 and len(claims) == 0
    resp = client.post(f"/api/story-tasks/{tid}/create", json={})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["task_id"] == tid and data["master_ref"] == data["master_content_version_id"]
    assert data["language"] == "English" and data["genre"] == "post"
    assert data["candidate_claim_ids"] and data["candidate_evidence_map"]["target"]
    assert data["master_step_audit"]["verdict"] == "COMPLETE"
    assert data["target_step_audit"]["verdict"] == "COMPLETE"
    assert versions.get_version(data["content_version_id"]).content != "forged target"
    assert "CLIENT FORGED PLAN" not in versions.get_version(data["content_version_id"]).content


def test_08_posts_generate_adapter_routes_formal_without_legacy(monkeypatch):
    store, pack, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    it = iter([FakeMasterModel(_payload(ctx)), FakeMasterModel(_target_payload(ctx))])
    monkeypatch.setattr(create_service, "get_text_generation_model", lambda: next(it))
    monkeypatch.setattr(api_main, "story_session_store", store)
    monkeypatch.setattr(api_main, "workflow_state_machine", store.machine)
    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "claim_extractor", extractor)
    monkeypatch.setattr(story_post_gen, "run_story_post_generation",
                        lambda **kw: (_ for _ in ()).throw(AssertionError("legacy called")))
    client = TestClient(api_main.app)
    # At the valid CREATE stage, a conflicting parameter is rejected before model/write.
    resp2 = client.post("/api/posts/generate", json={
        "task_id": tid, "theme": "苏绣", "genre": "news",
        "language": "English", "platform": "Instagram"})
    assert resp2.status_code == 409
    assert resp2.json()["detail"]["gate"] == "B"
    assert "genre conflicts" in resp2.json()["detail"]["reason"]
    assert len(versions.get_history(tid)) == 0 and len(claims) == 0
    resp = client.post("/api/posts/generate", json={
        "task_id": tid, "theme": "苏绣", "genre": "post",
        "language": "English", "platform": "Instagram"})
    assert resp.status_code == 200
    assert len(versions.get_history(tid)) == 2


def test_09_http_errors_unknown_task_gate_and_model_unavailable(monkeypatch):
    store, pack, tid = _ready()
    versions, claims, extractor = _deps()
    _bind_router(monkeypatch, store, versions, claims, extractor, [])
    client = _http_app()
    assert client.post("/api/story-tasks/missing/create").status_code == 404
    store.machine.get(tid).gates.pop("B", None)
    assert client.post(f"/api/story-tasks/{tid}/create").status_code == 409
    assert len(versions._versions) == 0 and len(claims) == 0


# --------------------------------------------------------------------------- #
# save failures and compensation
# --------------------------------------------------------------------------- #

def test_10a_master_version_write_failure_rolls_back_and_retry_succeeds():
    store, pack, tid = _ready()
    versions, claims, extractor = _deps()
    original = versions.create_initial_version
    calls = {"n": 0}

    def fail_first(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("master version write failed")
        return original(*args, **kwargs)

    # pre-existing claim must survive compensation
    from api.schemas import Claim
    existing = Claim(claim_id="clm_preexisting", text="既有快照", evidence_ids=[])
    claims.put(pack.evidence_pack_id, existing)
    versions.create_initial_version = fail_first
    try:
        with pytest.raises(ContentMasterError) as exc:
            _run(store, tid, deps=(versions, claims, extractor))
        assert exc.value.code == "FORMAL_SAVE_FAILED"
    finally:
        versions.create_initial_version = original
    assert len(versions._versions) == 0
    assert claims.get(pack.evidence_pack_id, "clm_preexisting") == existing
    assert store.machine.get(tid).stage == "CREATE"

    # retry succeeds and keeps the pre-existing claim untouched
    _run(store, tid, deps=(versions, claims, extractor))
    assert len(versions._versions) == 2
    assert claims.get(pack.evidence_pack_id, "clm_preexisting") == existing


def test_10_version_write_failure_rolls_back_and_retry_succeeds():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    original = versions.create_initial_version
    calls = {"n": 0}

    def fail_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("target version write failed")
        return original(*args, **kwargs)

    versions.create_initial_version = fail_second
    try:
        with pytest.raises(ContentMasterError) as exc:
            _run(store, tid, deps=(versions, claims, extractor))
        assert exc.value.code == "FORMAL_SAVE_FAILED"
    finally:
        versions.create_initial_version = original
    assert len(versions._versions) == 0 and len(claims) == 0
    assert store.machine.get(tid).stage == "CREATE"
    _run(store, tid, deps=(versions, claims, extractor))
    assert len(versions._versions) == 2


def test_11_claim_write_failure_rolls_back_versions_and_retry_succeeds():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    original = claims.put_many_tracked
    calls = {"n": 0}

    def fail_second(pack_id, batch):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("claim write failed")
        return original(pack_id, batch)

    claims.put_many_tracked = fail_second
    try:
        with pytest.raises(ContentMasterError) as exc:
            _run(store, tid, deps=(versions, claims, extractor))
        assert exc.value.code == "FORMAL_SAVE_FAILED"
    finally:
        claims.put_many_tracked = original
    assert len(versions._versions) == 0 and len(claims) == 0
    assert store.machine.get(tid).stage == "CREATE"
    _run(store, tid, deps=(versions, claims, extractor))
    assert len(versions._versions) == 2


def test_12_workflow_advance_failure_restores_create_and_retry_succeeds():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    original = store.machine.advance

    def fail(task_id, target):
        if target == "REVISE_AUDIT":
            raise RuntimeError("workflow advance failed")
        return original(task_id, target)

    store.machine.advance = fail
    try:
        with pytest.raises(ContentMasterError) as exc:
            _run(store, tid, deps=(versions, claims, extractor))
        assert exc.value.code == "FORMAL_SAVE_FAILED"
    finally:
        store.machine.advance = original
    state = store.machine.get(tid)
    assert state.stage == "CREATE"
    assert state.formal_master_version_id is None and state.formal_target_version_id is None
    assert len(versions._versions) == 0 and len(claims) == 0
    _run(store, tid, deps=(versions, claims, extractor))
    assert store.machine.get(tid).stage == "REVISE_AUDIT"


def test_13_direct_workflow_advance_cannot_bypass_formal_versions(monkeypatch):
    store, _, tid = _ready()
    monkeypatch.setattr(api_main, "workflow_state_machine", store.machine)
    with pytest.raises(WorkflowError) as exc:
        store.machine.advance(tid, "REVISE_AUDIT")
    assert exc.value.gate == "create"
    resp = TestClient(api_main.app).post(f"/api/workflow/{tid}/advance/REVISE_AUDIT")
    assert resp.status_code == 409
    assert store.machine.get(tid).stage == "CREATE"


# --------------------------------------------------------------------------- #
# duplicate / concurrency / approval / downstream consumers
# --------------------------------------------------------------------------- #

def test_14_repeat_request_after_success_does_not_create_duplicates():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    _run(store, tid, deps=(versions, claims, extractor))
    with pytest.raises((ContentMasterError, CreateContextError)) as exc:
        _run(store, tid, deps=(versions, claims, extractor))
    assert exc.value.code == "STAGE_INVALID"
    assert len(versions._versions) == 2 and len(versions.get_history(tid)) == 2


def test_15_real_thread_concurrency_rejects_second_generation():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    entered = threading.Event()
    release = threading.Event()
    result = {}

    def on_master_invoke():
        entered.set()
        release.wait(5)

    master = FakeMasterModel(_payload(ctx), on_invoke=on_master_invoke)
    target = FakeMasterModel(_target_payload(ctx))

    def worker():
        try:
            result["ok"] = create_formal_task(
                tid, session_store=store, version_store=versions,
                claim_store=claims, claim_extractor=extractor,
                master_generator=master, target_generator=target)
        except Exception as exc:
            result["err"] = exc

    t = threading.Thread(target=worker)
    t.start()
    assert entered.wait(5)
    with pytest.raises(ContentMasterError) as exc:
        create_formal_task(
            tid, session_store=store, version_store=versions,
            claim_store=claims, claim_extractor=extractor,
            master_generator=FakeMasterModel(_payload(ctx)),
            target_generator=FakeMasterModel(_target_payload(ctx)))
    assert exc.value.code == "GENERATION_IN_FLIGHT"
    release.set()
    t.join(10)
    assert "ok" in result and "err" not in result
    assert len(versions._versions) == 2


def test_15b_direct_advance_blocks_during_formal_commit_and_then_rejects():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    original = store.machine.advance
    observed = {}

    def hooked(task_id, target):
        if target == "REVISE_AUDIT" and not observed.get("hooked"):
            observed["hooked"] = True
            def direct():
                try:
                    store.machine.advance(task_id, "REVISE_AUDIT")
                    observed["direct"] = "unexpected_success"
                except WorkflowError as exc:
                    observed["direct"] = exc.gate
            t = threading.Thread(target=direct)
            t.start()
            time.sleep(0.05)
            observed["blocked"] = t.is_alive()
            out = original(task_id, target)
            observed["thread"] = t
            return out
        return original(task_id, target)

    store.machine.advance = hooked
    try:
        _run(store, tid, deps=(versions, claims, extractor))
    finally:
        store.machine.advance = original
    assert observed["blocked"] is True
    observed["thread"].join(5)
    assert not observed["thread"].is_alive()
    assert observed["direct"] == "stage"
    assert store.machine.get(tid).stage == "REVISE_AUDIT"


def test_16_evaluation_and_coverage_paths_consume_saved_versions(monkeypatch):
    store, pack, tid = _ready()
    result, versions, claims, _, _, _ = _run(store, tid)
    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "evidence_pack_store", store.evidence_pack_store)
    monkeypatch.setattr(api_main, "claim_extractor", DeterministicClaimExtractor())
    client = TestClient(api_main.app)
    resp = client.post("/api/coverage/inspect", json={"content_version_id": result["content_version_id"]})
    assert resp.status_code == 200
    resp2 = client.post("/api/evaluations/run", json={"content_version_id": result["content_version_id"],
                                                       "task_id": tid})
    assert resp2.status_code == 200
    assert resp2.json()["ok"] is True


def test_17_master_version_cannot_be_approved_as_target(monkeypatch):
    store, _, tid = _ready()
    result, versions, claims, _, _, _ = _run(store, tid)
    monkeypatch.setattr(api_main, "content_version_store", versions)
    resp = TestClient(api_main.app).post("/api/posts/approve", json={
        "post": "",
        "approved": True,
        "content_version_id": result["master_content_version_id"],
        "evaluation_id": "fake-eval",
    })
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "MASTER_NOT_APPROVABLE"


def test_18_legacy_generation_still_works(monkeypatch):
    versions = ContentVersionStore()
    packs = EvidencePackStore()
    claims = ClaimStore()
    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "evidence_pack_store", packs)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "claim_extractor", DeterministicClaimExtractor())
    monkeypatch.setattr(story_post_gen, "run_story_post_generation", lambda **kw: {
        "post": "Suzhou embroidery is a living craft.",
        "_evidence_pack": {
            "evidence_pack_id": "ep_s11d_legacy",
            "items": [{"evidence_id": "ev_s11d", "source_id": "src_s11d",
                       "statement": "苏绣是中国传统手工艺。", "category": "culture", "spans": []}],
            "sources": [{"source_id": "src_s11d", "uri": "https://example.org/f",
                         "title": "Test", "source_type": "test"}],
            "status": "ready",
        }, "hashtags": ["#Suzhou"]})
    resp = TestClient(api_main.app).post("/api/posts/generate", json={"theme": "苏绣", "genre": "post"})
    assert resp.status_code == 200
    assert len(versions.get_history(resp.json()["data"]["task_id"])) == 1


def test_19_commit_compares_original_source_context(monkeypatch):
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    source = {}
    original_gen = create_service._generate_pair_core_with_source

    def wrap_gen(*args, **kwargs):
        result, ctx = original_gen(*args, **kwargs)
        source["ctx"] = ctx
        return result, ctx

    seen = []
    original_assert = create_service._assert_same_context

    def wrap_assert(before, after):
        seen.append(before)
        return original_assert(before, after)

    monkeypatch.setattr(create_service, "_generate_pair_core_with_source", wrap_gen)
    monkeypatch.setattr(create_service, "_assert_same_context", wrap_assert)
    _run(store, tid, deps=(versions, claims, extractor))
    # The last pre-commit comparison uses the original generation context object.
    assert seen[-1] is source["ctx"]
    assert source["ctx"].plan_revision == store.machine.get(tid).formal_plan_revision


def test_20_audit_store_failure_rolls_back_everything_and_retries():
    from api.generation_audit_store import GenerationAuditStore
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    audits = GenerationAuditStore()
    original_put = audits.put
    calls = {"n": 0}

    def fail_second(version_id, audit):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("audit store write failed")
        return original_put(version_id, audit)

    audits.put = fail_second
    try:
        with pytest.raises(ContentMasterError) as exc:
            create_formal_task(
                tid, session_store=store, version_store=versions,
                claim_store=claims, claim_extractor=extractor,
                audit_store=audits,
                master_generator=FakeMasterModel(_payload(prepare_create_context(tid, session_store=store))),
                target_generator=FakeMasterModel(_target_payload(prepare_create_context(tid, session_store=store))))
        assert exc.value.code == "FORMAL_SAVE_FAILED"
    finally:
        audits.put = original_put
    assert len(audits) == 0
    assert len(versions._versions) == 0 and len(claims) == 0
    assert store.machine.get(tid).stage == "CREATE"
    assert store.machine.get(tid).formal_target_version_id is None
    _run(store, tid, deps=(versions, claims, extractor))
    assert len(versions._versions) == 2
