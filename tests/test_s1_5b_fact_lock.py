"""S1-5B integration tests: initial lock, revision lock, refusals, rollback.

Two real formal entry points are exercised offline through the in-process API:

* ``POST /api/evaluations/run`` - first draft PASS creates the initial lock
  (both preservation states ``NOT_APPLICABLE``);
* ``POST /api/revisions/run`` - each revision round resolves the exact parent
  lock, and a passing round creates the child lock next to its evaluation.

Generators and judges are TEST DOUBLEs; no model, Neo4j or network call happens.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.fact_lock import FactLockError, FactLockStore
from api.fact_lock_binding import (
    try_build_initial_lock,
    verify_parent_lock,
)
from api.evaluation_store import EvaluationStoreError

import test_formal_revision as t
import test_s1_5a_evaluation_entry_consistency as entry
from test_formal_evaluation_skill import MockContentJudge, MockSemanticJudge


def _judges():
    return MockSemanticJudge(), MockContentJudge()


def _post_eval(client, env, version, **extra):
    body = {
        "content_version_id": version.content_version_id,
        "task_id": env["task_id"],
        "expected_content_sha256": entry._sha(version.content),
    }
    body.update(extra)
    return client.post("/api/evaluations/run", json=body)


def _revision_body(env, **extra):
    target = env["target"]
    body = {
        "content_version_id": target.content_version_id,
        "task_id": env["task_id"],
        "evaluation_id": env["evaluation_id"],
        "expected_content_sha256": entry._sha(target.content),
        "max_iterations": 1,
    }
    body.update(extra)
    return body


# --------------------------------------------------------------------------- #
# 1. Initial draft
# --------------------------------------------------------------------------- #
def _cold_env():
    """Independent test stores for a first submission. No real record is changed."""
    env = t.build_replay_env()
    env.update(results=api_main.EvaluationResultStore(),
               audits=api_main.EvaluationAuditStore(), fact_locks=FactLockStore())
    env.pop("initial_lock")
    return env


def test_initial_draft_lock_uses_not_applicable_states(monkeypatch):
    env = _cold_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    before = len(env["fact_locks"])
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, env["target"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["part1"]["status"] == "PASS"
    assert body["part1"]["protected_fact_status"] == "NOT_APPLICABLE"
    lock = body["fact_lock"]
    assert lock["preserved_parent_claim_ids"] == []
    assert lock["parent_version_id"] is None
    assert lock["source_evaluation_id"] is None
    assert lock["fact_count"] == 3
    assert lock["content_sha256"] == entry._sha(env["target"].content)
    # every locked fact carries a real original excerpt
    for fact in lock["facts"]:
        assert fact["statement"]
        assert fact["evidence"]
        for ref in fact["evidence"]:
            assert ref["evidence_id"] and ref["source_ref"] and ref["original_excerpt"]
    stored = env["fact_locks"].get(env["target"].content_version_id, body["data"]["evaluation_id"])
    assert stored is not None and stored.identity.content_sha256 == lock["content_sha256"]
    assert len(env["fact_locks"]) == before + 1
    assert env["fact_locks"].for_version(env["target"].content_version_id) is stored


def test_existing_initial_draft_reuses_evaluation_and_lock(monkeypatch):
    env = t.build_replay_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    parent = env["initial_lock"]
    snapshot = parent.to_snapshot()
    with patch.object(api_main, "evaluation_judge_provider") as provider, TestClient(api_main.app) as client:
        for _ in range(2):
            response = _post_eval(client, env, env["target"])
            assert response.status_code == 200, response.text
            assert response.json()["data"]["evaluation_id"] == env["evaluation_id"]
            assert response.json()["fact_lock"] == snapshot
        provider.assert_not_called()
    assert env["fact_locks"].get(*parent.key) is parent
    assert len(env["results"]) == len(env["audits"]) == len(env["fact_locks"]) == 1


def test_master_version_keeps_existing_behaviour(monkeypatch):
    env = t.build_replay_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    before = len(env["fact_locks"])
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, env["master"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["fact_lock"] == {
        "created": False,
        "reason": "CONTENT_ROLE_NOT_LOCKED:master",
    }
    assert len(env["fact_locks"]) == before


def test_blocked_part1_creates_no_lock(monkeypatch):
    env = _cold_env()
    entry._bind(
        monkeypatch,
        env,
        judge_provider=lambda: (MockSemanticJudge(verdict="UNSUPPORTED"), MockContentJudge()),
    )
    before = len(env["fact_locks"])
    with TestClient(api_main.app) as client:
        resp = _post_eval(client, env, env["target"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["part1"]["status"] == "BLOCKED"
    assert body["fact_lock"]["created"] is False
    assert body["fact_lock"]["reason"].startswith("FACT_LOCK_PART1_NOT_PASSED")
    assert len(env["fact_locks"]) == before


def test_request_cannot_declare_locked_facts(monkeypatch):
    env = t.build_replay_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    with TestClient(api_main.app) as client:
        resp = client.post(
            "/api/evaluations/run",
            json={
                "content_version_id": env["target"].content_version_id,
                "facts": [{"claim_id": "clm_forged", "statement": "forged fact"}],
            },
        )
    assert resp.status_code == 422


# --------------------------------------------------------------------------- #
# 2. Revision rounds
# --------------------------------------------------------------------------- #
def test_revision_round_creates_child_lock_and_keeps_parent(monkeypatch):
    env = t.build_replay_env()
    data, judge, _content = entry._revision_child(monkeypatch, env)
    child_id = data["new_version_id"]
    child_eval = data["new_evaluation_id"]
    child_lock = env["fact_locks"].get(child_id, child_eval)
    assert child_lock is not None
    identity = child_lock.identity
    assert identity.parent_version_id == env["target"].content_version_id
    assert identity.source_evaluation_id == env["evaluation_id"]
    assert identity.master_version_id == env["master"].content_version_id
    parent_ids = sorted(fact.claim_id for fact in env["initial_lock"].facts)
    assert list(child_lock.preserved_parent_claim_ids) == parent_ids
    # the child lock records the child facts, not the parent ones
    assert sorted(fact.claim_id for fact in child_lock.facts) != parent_ids
    # the parent lock is unchanged and still readable
    assert env["fact_locks"].get(
        env["target"].content_version_id, env["evaluation_id"]
    ) == env["initial_lock"]
    # the response carries the same snapshot
    assert data["fact_lock"]["version_id"] == child_id
    assert data["fact_lock"]["preserved_parent_claim_ids"] == parent_ids
    assert data["fact_lock"]["content_sha256"] == child_lock.identity.content_sha256
    assert judge.calls == 1


def test_revision_without_parent_lock_is_refused(monkeypatch):
    env = t.build_replay_env()
    env["fact_locks"] = FactLockStore()  # deliberately lock-less base
    generator = t.SequenceGenerator([t._payload(t.VALID_REVISED_CONTENT)])
    judge = MockSemanticJudge(callback=entry._all_supported)
    content_judge = MockContentJudge()
    entry._bind(
        monkeypatch,
        env,
        generator=generator,
        judge_provider=lambda: (judge, content_judge),
    )
    with TestClient(api_main.app) as client:
        resp = client.post("/api/revisions/run", json=_revision_body(env))
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "REVISION_FACT_LOCK_MISSING"
    assert generator.calls == 0
    assert judge.calls == 0 and content_judge.calls == 0
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(env["results"]) == 1 and len(env["audits"]) == 1
    assert len(env["fact_locks"]) == 0


def test_blocked_revision_creates_no_child_lock(monkeypatch):
    env = t.build_replay_env()
    data, _judge, content_judge = entry._revision_child(
        monkeypatch, env, block_preservation=True
    )
    assert data["status"] == "REVISION_PART1_BLOCKED"
    assert data["fact_lock"] is None
    assert content_judge.calls == 0
    assert env["fact_locks"].get(data["new_version_id"], data["new_evaluation_id"]) is None
    assert env["fact_locks"].get(
        env["target"].content_version_id, env["evaluation_id"]
    ) == env["initial_lock"]
    record = env["revisions"].get(data["revision_id"])
    assert record["iterations"][0]["fact_lock"] is None


def test_two_round_revision_chains_two_child_locks(monkeypatch):
    env = t.build_replay_env()
    data, _judge, content_judge = entry._revision_run(
        monkeypatch,
        env,
        content_judge=t._recommended_content_judge(),
        payloads=[
            t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP),
            t._payload(t.VALID_REVISED_CONTENT_2, t.VALID_REVISED_EVIDENCE_MAP_2),
        ],
        max_iterations=2,
    )
    record = env["revisions"].get(data["revision_id"])
    assert len(record["iterations"]) == 2
    first, second = record["iterations"]
    first_lock = env["fact_locks"].get(first["new_version_id"], first["new_evaluation_id"])
    second_lock = env["fact_locks"].get(second["new_version_id"], second["new_evaluation_id"])
    assert first_lock is not None and second_lock is not None
    assert first_lock.identity.parent_version_id == env["target"].content_version_id
    assert second_lock.identity.parent_version_id == first["new_version_id"]
    assert second_lock.identity.source_evaluation_id == first["new_evaluation_id"]
    assert list(second_lock.preserved_parent_claim_ids) == sorted(
        fact.claim_id for fact in first_lock.facts
    )
    # the original first-draft lock is still intact after two rounds
    assert env["fact_locks"].get(
        env["target"].content_version_id, env["evaluation_id"]
    ) == env["initial_lock"]
    assert content_judge.calls == 2


# --------------------------------------------------------------------------- #
# 3. Failure injection around the commit boundaries
# --------------------------------------------------------------------------- #
def _failing_write(store, name):
    """Make one store write refuse before it stores anything."""
    return patch.object(
        store, name, side_effect=EvaluationStoreError("offline simulated write failure")
    )


def test_audit_write_failure_rolls_back_revision_and_leaves_no_lock(monkeypatch):
    env = t.build_replay_env()
    generator = t.SequenceGenerator([
        t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP)
    ])
    judge = MockSemanticJudge(callback=entry._all_supported)
    entry._bind(
        monkeypatch,
        env,
        generator=generator,
        judge_provider=lambda: (judge, MockContentJudge()),
    )
    results_before, audits_before = len(env["results"]), len(env["audits"])
    locks_before = len(env["fact_locks"])
    with _failing_write(env["audits"], "put_new_tracked"):
        with TestClient(api_main.app) as client:
            resp = client.post("/api/revisions/run", json=_revision_body(env))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "REVISION_REEVALUATION_FAILED"
    assert len(env["results"]) == results_before
    assert len(env["audits"]) == audits_before
    assert len(env["fact_locks"]) == locks_before
    assert len(env["versions"].get_history(env["task_id"])) == 2


def test_lock_write_failure_rolls_back_evaluation_and_audit(monkeypatch):
    env = t.build_replay_env()
    generator = t.SequenceGenerator([
        t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP)
    ])
    judge = MockSemanticJudge(callback=entry._all_supported)
    entry._bind(
        monkeypatch,
        env,
        generator=generator,
        judge_provider=lambda: (judge, MockContentJudge()),
    )
    results_before, audits_before = len(env["results"]), len(env["audits"])
    with patch.object(
        env["fact_locks"],
        "put_tracked",
        side_effect=FactLockError("simulated lock store failure", "FACT_LOCK_CONFLICT"),
    ):
        with TestClient(api_main.app) as client:
            resp = client.post("/api/revisions/run", json=_revision_body(env))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "REVISION_FACT_LOCK_INVALID"
    assert len(env["results"]) == results_before
    assert len(env["audits"]) == audits_before
    assert len(env["fact_locks"]) == 1
    assert len(env["versions"].get_history(env["task_id"])) == 2


def test_evaluation_commit_failure_leaves_no_initial_lock(monkeypatch):
    env = _cold_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    before_locks = len(env["fact_locks"])
    with _failing_write(env["audits"], "put_new_tracked"):
        with TestClient(api_main.app) as client:
            resp = _post_eval(client, env, env["target"])
    assert resp.status_code >= 400, resp.text
    assert len(env["fact_locks"]) == before_locks
    assert len(env["results"]) == 0 and len(env["audits"]) == 0


# --------------------------------------------------------------------------- #
# 4. Read endpoint and adapter guards
# --------------------------------------------------------------------------- #
def test_fact_lock_read_endpoint(monkeypatch):
    env = t.build_replay_env()
    entry._bind(monkeypatch, env, judge_provider=_judges)
    with TestClient(api_main.app) as client:
        run = _post_eval(client, env, env["target"])
        evaluation_id = run.json()["data"]["evaluation_id"]
        path = f"/api/fact-locks/{env['target'].content_version_id}/{evaluation_id}"
        ok = client.get(path, params={"task_id": env["task_id"]})
        missing = client.get(
            f"/api/fact-locks/{env['target'].content_version_id}/does-not-exist"
        )
        wrong_task = client.get(path, params={"task_id": "task-other"})
    assert ok.status_code == 200, ok.text
    body = ok.json()["data"]
    assert body["evaluation_id"] == evaluation_id
    assert body["fact_count"] == 3
    assert missing.status_code == 404
    assert wrong_task.status_code == 409


def test_missing_excerpt_blocks_lock_without_fabrication():
    env = t.build_replay_env()
    pack = deepcopy(env["pack"])
    for item in pack.items:
        if item.evidence_id == "ev_s13b_tea_unesco":
            item.spans = []
    lock, reason = try_build_initial_lock(
        version=env["target"],
        evaluation=env["results"].get(env["evaluation_id"]),
        part1=env["fixture"]["evaluation_sidecar"]["part1"],
        evidence_pack=pack,
    )
    assert lock is None
    assert reason.startswith("FACT_LOCK_EVIDENCE_INCOMPLETE")


def test_parent_lock_must_match_the_trusted_binding():
    env = t.build_replay_env()
    revision_input = t._input_from_env(env)
    verify_parent_lock(env["initial_lock"], revision_input)  # exact match passes
    wrong = replace(revision_input, evaluation_id="eval-other")
    with pytest.raises(FactLockError) as exc:
        verify_parent_lock(env["initial_lock"], wrong)
    assert exc.value.code == "FACT_LOCK_PARENT_EVALUATION_MISMATCH"


def test_initial_lock_is_immutable_from_outside():
    env = t.build_replay_env()
    snapshot = env["initial_lock"].to_snapshot()
    snapshot["facts"].clear()
    assert len(env["initial_lock"].facts) == 3
    assert len(env["fact_locks"]) == 1
