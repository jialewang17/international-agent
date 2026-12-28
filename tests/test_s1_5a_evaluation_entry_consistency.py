"""S1-5A: explicit evaluation entry consistency (isolated copy only).

Covers the two behaviours fixed in this round:

1. A formal revision child version that already owns its bound formal
   evaluation must not be re-evaluated through ``POST /api/evaluations/run``:
   the endpoint answers 409 ``REVISION_EVALUATION_BOUND`` before any judge
   provider call and without writing a second result/audit.
2. First drafts, masters, new revision versions and ``GET`` reads keep working.

All judges/generators are TEST DOUBLEs; no model, Neo4j or network call.
"""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.fact_lock import FactLockStore
from api.revision_plan import compile_revision_plan

import test_formal_revision as t
from test_formal_evaluation_skill import MockContentJudge, MockSemanticJudge

BOUND_CODE = "REVISION_EVALUATION_BOUND"
INCOMPLETE_CODE = "REVISION_SOURCE_INCOMPLETE"


def _bind(monkeypatch, env, generator=None, judge_provider=None):
    for attr, key in (
        ("content_version_store", "versions"),
        ("claim_store", "claims"),
        ("evidence_pack_store", "packs"),
        ("evaluation_result_store", "results"),
        ("evaluation_audit_store", "audits"),
        ("story_session_store", "sessions"),
        ("revision_record_store", "revisions"),
        ("fact_lock_store", "fact_locks"),
    ):
        monkeypatch.setattr(api_main, attr, env[key])
    if generator is not None:
        monkeypatch.setattr(api_main, "revision_generator_provider", lambda: generator)
    if judge_provider is not None:
        monkeypatch.setattr(api_main, "evaluation_judge_provider", judge_provider)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _judge_pair():
    return MockSemanticJudge(), MockContentJudge()


def _post_eval(client, env, version_id, sha=None):
    body = {"content_version_id": version_id, "task_id": env["task_id"]}
    if sha is not None:
        body["expected_content_sha256"] = sha
    return client.post("/api/evaluations/run", json=body)


# ---------------------------------------------------------------------------
# first draft / master must keep the ordinary path
# ---------------------------------------------------------------------------
def test_first_draft_target_is_evaluated_normally(monkeypatch):
    env = t.build_replay_env()
    # S1-5B-FIX1 v2: a version that already owns a lock answers from its stored
    # evaluation. This case is about the ordinary first evaluation, so the
    # pre-seeded lock of the fixture is removed.
    env["fact_locks"] = FactLockStore()
    _bind(monkeypatch, env, judge_provider=_judge_pair)
    target = env["target"]
    before_results, before_audits = len(env["results"]), len(env["audits"])
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, target.content_version_id,
                          _sha(target.content))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["data"]["content_version_id"] == target.content_version_id
    assert len(env["results"]) == before_results + 1
    assert len(env["audits"]) == before_audits + 1
    # The first draft carries master_ref but no revision provenance.
    assert target.master_ref and target.parent_version_id is None
    assert target.revision_metadata is None


def test_master_version_is_evaluated_normally(monkeypatch):
    env = t.build_replay_env()
    _bind(monkeypatch, env, judge_provider=_judge_pair)
    master = env["master"]
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, master.content_version_id, _sha(master.content))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["content_version_id"] == master.content_version_id


# ---------------------------------------------------------------------------
# a bound revision child must not be re-evaluated
# ---------------------------------------------------------------------------
def _revision_run(monkeypatch, env, *, content_judge, payloads, max_iterations=1):
    judge = MockSemanticJudge(callback=_all_supported)
    generator = t.SequenceGenerator(payloads)
    _bind(
        monkeypatch,
        env,
        generator=generator,
        judge_provider=lambda: (judge, content_judge),
    )
    base = env["target"]
    with TestClient(api_main.app) as client:
        resp = client.post(
            "/api/revisions/run",
            json={
                "content_version_id": base.content_version_id,
                "task_id": env["task_id"],
                "evaluation_id": env["evaluation_id"],
                "expected_content_sha256": _sha(base.content),
                "max_iterations": max_iterations,
            },
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"], judge, content_judge


def _revision_child(monkeypatch, env, *, block_preservation=False):
    callback = _blocking_judge if block_preservation else _all_supported
    judge = MockSemanticJudge(callback=callback)
    content_judge = MockContentJudge()
    generator = t.SequenceGenerator([
        t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP),
    ])
    _bind(
        monkeypatch,
        env,
        generator=generator,
        judge_provider=lambda: (judge, content_judge),
    )
    base = env["target"]
    with TestClient(api_main.app) as client:
        resp = client.post(
            "/api/revisions/run",
            json={
                "content_version_id": base.content_version_id,
                "task_id": env["task_id"],
                "evaluation_id": env["evaluation_id"],
                "expected_content_sha256": _sha(base.content),
            },
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"], judge, content_judge


def _all_supported(**kwargs):
    verdicts = [
        dict(
            claim_id=claim["claim_id"],
            claim_class="FACTUAL_CLAIM",
            verdict="SUPPORTED",
            evidence_ids=list(claim["candidate_evidence_ids"]),
        )
        for claim in kwargs["claims"]
    ]
    checks = MockSemanticJudge._default_preservation_checks(
        kwargs["claims"], kwargs.get("protected_fact_claims")
    )
    return {"verdicts": verdicts, "protected_fact_checks": checks}


def _blocking_judge(**kwargs):
    payload = _all_supported(**kwargs)
    if payload["protected_fact_checks"]:
        payload["protected_fact_checks"][0].update(
            preservation_status="PARTIALLY_OMITTED",
            rationale="TEST DOUBLE synthetic preservation failure",
        )
    return payload


def test_bound_revision_child_returns_409_and_writes_nothing(monkeypatch):
    env = t.build_replay_env()
    data, judge, content_judge = _revision_child(monkeypatch, env)
    child = env["versions"].get_version(data["new_version_id"]).model_copy(deep=True)
    bound_evaluation_id = data["new_evaluation_id"]

    results_before = len(env["results"])
    audits_before = len(env["audits"])
    judge_calls_before = judge.calls
    content_calls_before = content_judge.calls

    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, child.content_version_id, _sha(child.content))

    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == BOUND_CODE
    assert detail["evaluation_id"] == bound_evaluation_id
    assert detail["revision_id"] == child.revision_metadata["revision_id"]
    # No write, no judge call.
    assert len(env["results"]) == results_before
    assert len(env["audits"]) == audits_before
    assert judge.calls == judge_calls_before
    assert content_judge.calls == content_calls_before
    # The version itself is untouched.
    assert env["versions"].get_version(child.content_version_id) == child
    # The bound record still reads as the revision produced it.
    stored = env["results"].get(bound_evaluation_id)
    assert stored.content_version_id == child.content_version_id
    assert env["audits"].get(bound_evaluation_id)["part1"]["protected_fact_status"] == (
        "FULLY_PRESERVED"
    )


def test_bound_revision_child_get_returns_original_conclusion(monkeypatch):
    env = t.build_replay_env()
    data, judge, content_judge = _revision_child(monkeypatch, env)
    bound_evaluation_id = data["new_evaluation_id"]
    before = env["audits"].get(bound_evaluation_id)["part1"]

    judge_calls_before = judge.calls
    with TestClient(api_main.app) as client:
        read = client.get(
            f"/api/evaluations/{bound_evaluation_id}",
            params={"task_id": env["task_id"]},
        )
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["part1"]["protected_fact_status"] == before["protected_fact_status"]
    assert body["part1"]["status"] == before["status"]
    assert judge.calls == judge_calls_before


def test_blocked_revision_child_cannot_be_flipped_by_explicit_run(monkeypatch):
    env = t.build_replay_env()
    data, judge, content_judge = _revision_child(
        monkeypatch, env, block_preservation=True
    )
    assert data["status"] == "REVISION_PART1_BLOCKED"
    child = env["versions"].get_version(data["new_version_id"]).model_copy(deep=True)
    assert content_judge.calls == 0  # Part 3 never ran for a blocked revision

    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, child.content_version_id, _sha(child.content))
        read = client.get(
            f"/api/evaluations/{data['new_evaluation_id']}",
            params={"task_id": env["task_id"]},
        )

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == BOUND_CODE
    assert read.status_code == 200
    assert read.json()["part1"]["status"] == "BLOCKED"
    assert read.json()["part1"]["protected_fact_status"] == "PARTIALLY_OMITTED"


def test_revision_round_evaluates_its_new_version(monkeypatch):
    """The revision path still evaluates the version it produces."""
    env = t.build_replay_env()
    data, _judge, _content = _revision_child(monkeypatch, env)
    record = env["revisions"].get(data["revision_id"])
    assert len(record["iterations"]) == 1
    iteration = record["iterations"][0]
    child = env["versions"].get_version(iteration["new_version_id"])
    assert child.revision_metadata["new_evaluation_id"] == iteration["new_evaluation_id"]
    assert env["results"].get(iteration["new_evaluation_id"]) is not None
    assert env["audits"].get(iteration["new_evaluation_id"]) is not None


# ---------------------------------------------------------------------------
# provenance must not be downgraded to a first draft
# ---------------------------------------------------------------------------
def _bound_helper():
    return api_main.bound_revision_evaluation_id


def test_provenance_helper_ignores_first_draft(monkeypatch):
    env = t.build_replay_env()
    monkeypatch.setattr(api_main, "evaluation_result_store", env["results"])
    assert _bound_helper()(env["target"]) is None
    assert _bound_helper()(env["master"]) is None


def test_incomplete_provenance_fails_closed(monkeypatch):
    env = t.build_replay_env()
    monkeypatch.setattr(api_main, "evaluation_result_store", env["results"])
    helper = _bound_helper()

    partial = env["target"].model_copy(deep=True)
    partial.content_version_id = "v-partial"
    partial.parent_version_id = env["target"].content_version_id
    partial.revision_of_evaluation_id = env["evaluation_id"]
    partial.revision_metadata = {"revision_id": "rev-only"}  # no new_evaluation_id
    with pytest.raises(api_main.RevisionEvaluationBindingError) as exc1:
        helper(partial)
    assert exc1.value.code == INCOMPLETE_CODE

    no_parent = partial.model_copy(deep=True)
    no_parent.revision_metadata = {
        "revision_id": "rev-x",
        "new_evaluation_id": env["evaluation_id"],
    }
    no_parent.parent_version_id = None
    with pytest.raises(api_main.RevisionEvaluationBindingError) as exc2:
        helper(no_parent)
    assert exc2.value.code == INCOMPLETE_CODE

    missing_eval = partial.model_copy(deep=True)
    missing_eval.revision_metadata = {
        "revision_id": "rev-x",
        "new_evaluation_id": "does-not-exist",
    }
    with pytest.raises(api_main.RevisionEvaluationBindingError) as exc3:
        helper(missing_eval)
    assert exc3.value.code == INCOMPLETE_CODE

    foreign = partial.model_copy(deep=True)
    foreign.revision_metadata = {
        "revision_id": "rev-x",
        "new_evaluation_id": env["evaluation_id"],
    }
    with pytest.raises(api_main.RevisionEvaluationBindingError) as exc4:
        helper(foreign)  # bound evaluation belongs to the target, not this version
    assert exc4.value.code == INCOMPLETE_CODE


def test_incomplete_provenance_returns_409_without_calls(monkeypatch):
    env = t.build_replay_env()
    _bind(monkeypatch, env, judge_provider=_judge_pair)
    target = env["target"]
    # A stored target version carrying contradictory provenance.
    broken = target.model_copy(deep=True)
    broken.content_version_id = "v-broken-provenance"
    broken.parent_version_id = target.content_version_id
    broken.revision_of_evaluation_id = env["evaluation_id"]
    broken.revision_metadata = {"revision_id": "rev-only"}
    env["versions"]._versions[broken.content_version_id] = broken
    before = len(env["results"])
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, broken.content_version_id, _sha(broken.content))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == INCOMPLETE_CODE
    assert len(env["results"]) == before


def test_first_and_last_iteration_children_are_both_bound(monkeypatch):
    """Two-iteration revision: both the first and the last child stay bound."""
    env = t.build_replay_env()
    data, _judge, content_judge = _revision_run(
        monkeypatch,
        env,
        content_judge=t._recommended_content_judge(),
        payloads=[
            t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP),
            t._payload(t.VALID_REVISED_CONTENT_2, t.VALID_REVISED_EVIDENCE_MAP_2),
        ],
        max_iterations=2,
    )
    assert data["status"] == "REVISION_MAX_ITERATIONS_REACHED"
    record = env["revisions"].get(data["revision_id"])
    assert len(record["iterations"]) == 2
    assert content_judge.calls == 2

    children = [
        env["versions"].get_version(item["new_version_id"])
        for item in record["iterations"]
    ]
    assert children[0].revision_metadata["iteration"] == 1
    assert children[1].revision_metadata["iteration"] == 2

    with TestClient(api_main.app) as client:
        responses = [_post_eval(client, env, child.content_version_id) for child in children]
        reads = [
            client.get(
                f"/api/evaluations/{item['new_evaluation_id']}",
                params={"task_id": env["task_id"]},
            )
            for item in record["iterations"]
        ]

    for item, child, resp, read in zip(record["iterations"], children, responses, reads):
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == BOUND_CODE
        assert detail["evaluation_id"] == item["new_evaluation_id"]
        assert detail["revision_id"] == child.revision_metadata["revision_id"]
        # The original record is still readable through GET.
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["data"]["evaluation_id"] == item["new_evaluation_id"]
        assert body["data"]["content_version_id"] == child.content_version_id
        assert body["part1"]["status"] == item["part1_status"]
    # Two iterations -> exactly two revision-produced evaluations, no extras.
    assert len(record["iterations"]) == 2
    for item in record["iterations"]:
        assert env["results"].get(item["new_evaluation_id"]) is not None
        assert env["audits"].get(item["new_evaluation_id"]) is not None


def test_protected_plan_reconstruction_is_unchanged(monkeypatch):
    """The bound record keeps the plan-derived protection the revision used."""
    env = t.build_replay_env()
    data, _judge, _content = _revision_child(monkeypatch, env)
    child = env["versions"].get_version(data["new_version_id"])
    rebuilt = compile_revision_plan(
        t._input_from_env(
            env,
            base_version_id=child.parent_version_id,
            evaluation_id=child.revision_of_evaluation_id,
        )
    )
    record = env["revisions"].get(data["revision_id"])
    iteration = [
        item for item in record["iterations"]
        if item["new_version_id"] == child.content_version_id
    ]
    assert len(iteration) == 1
    assert iteration[0]["revision_plan"]["protected_fact_claims"] == list(
        rebuilt.protected_fact_claims
    )
    assert len(rebuilt.protected_fact_claims) == 3
