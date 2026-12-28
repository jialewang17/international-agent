"""S1-5A: formal evaluation write rollback (isolated copy only).

``POST /api/evaluations/run`` must persist the EvaluationResult and its audit
record as one unit: a failure of either write removes only the objects created
by that request and never touches existing records.

The fault injection patches the real in-memory stores; no model, Neo4j or
network call happens.
"""
from __future__ import annotations

import hashlib
import threading
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.evaluation_store import EvaluationStoreError
from api.fact_lock import FactLockStore

import test_formal_revision as t
from test_formal_evaluation_skill import MockContentJudge, MockSemanticJudge


def _first_draft_env():
    """Replay env whose target has not been submitted yet.

    S1-5B-FIX1 v2 answers a repeated submission of the same version from the
    stored evaluation and its single lock. These cases are about what a *first*
    submission writes and rolls back, so the pre-seeded lock is removed; every
    other fixture artifact stays as it is.
    """
    env = t.build_replay_env()
    env["fact_locks"] = FactLockStore()
    return env


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bind(monkeypatch, env):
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
    monkeypatch.setattr(
        api_main,
        "evaluation_judge_provider",
        lambda: (MockSemanticJudge(), MockContentJudge()),
    )


def _payload(env):
    version = env["target"]
    return {
        "content_version_id": version.content_version_id,
        "task_id": env["task_id"],
        "expected_content_sha256": _sha(version.content),
    }


def _faulting_put(store, *, write_first: bool):
    """Replace ``store.put`` with a failing writer (optionally writes first)."""
    original = store.put

    def faulty(*args, **kwargs):
        if write_first:
            original(*args, **kwargs)
        raise EvaluationStoreError("offline simulated failure")

    return patch.object(store, "put", side_effect=faulty)


@pytest.mark.parametrize("write_first", [False, True], ids=["before-write", "after-write"])
def test_audit_failure_rolls_back_result(monkeypatch, write_first):
    env = _first_draft_env()
    _bind(monkeypatch, env)
    results, audits = env["results"], env["audits"]
    before_results, before_audits = len(results), len(audits)
    old_result = results.get(env["evaluation_id"])
    old_audit = audits.get(env["evaluation_id"])

    with _faulting_put(audits, write_first=write_first):
        with TestClient(api_main.app, raise_server_exceptions=False) as client:
            resp = client.post("/api/evaluations/run", json=_payload(env))

    assert resp.status_code >= 400, resp.text
    assert resp.json()["detail"]["code"] in {
        "EVALUATION_WRITE_CONFLICT",
        "EVALUATION_WRITE_FAILED",
    }
    assert len(results) == before_results
    assert len(audits) == before_audits
    assert results.get(env["evaluation_id"]) == old_result
    assert audits.get(env["evaluation_id"]) == old_audit


def test_result_failure_writes_no_audit(monkeypatch):
    env = _first_draft_env()
    _bind(monkeypatch, env)
    results, audits = env["results"], env["audits"]
    before_results, before_audits = len(results), len(audits)

    with patch.object(results, "put", side_effect=RuntimeError("offline simulated failure")):
        with TestClient(api_main.app, raise_server_exceptions=False) as client:
            resp = client.post("/api/evaluations/run", json=_payload(env))

    assert resp.status_code == 500
    assert resp.json()["detail"]["code"] == "EVALUATION_WRITE_FAILED"
    assert len(results) == before_results
    assert len(audits) == before_audits


def test_successful_write_keeps_result_and_audit_paired(monkeypatch):
    env = _first_draft_env()
    _bind(monkeypatch, env)
    results, audits = env["results"], env["audits"]

    with TestClient(api_main.app) as client:
        resp = client.post("/api/evaluations/run", json=_payload(env))

    assert resp.status_code == 200, resp.text
    evaluation_id = resp.json()["data"]["evaluation_id"]
    assert results.get(evaluation_id) is not None
    assert audits.get(evaluation_id) is not None
    # Every stored result has its audit sidecar.
    assert {r.evaluation_id for r in results._results.values()} <= set(audits._records)
    with TestClient(api_main.app) as client:
        read = client.get(f"/api/evaluations/{evaluation_id}")
    assert read.status_code == 200
    assert read.json()["part1"] is not None


def test_concurrent_requests_leave_no_unpaired_result(monkeypatch):
    """Concurrent first-draft evaluations stay paired and distinct."""
    env = _first_draft_env()
    _bind(monkeypatch, env)
    results, audits = env["results"], env["audits"]
    payload = _payload(env)
    statuses = []
    lock = threading.Lock()

    def worker():
        with TestClient(api_main.app, raise_server_exceptions=False) as client:
            status = client.post("/api/evaluations/run", json=payload).status_code
        with lock:
            statuses.append(status)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert statuses and all(code == 200 for code in statuses), statuses
    # No result without its audit, and each request produced its own id.
    assert set(results._results) <= set(audits._records)
    assert len(results._results) == len(audits._records)


def test_failure_does_not_disturb_other_requests(monkeypatch):
    """A failed write leaves a previously successful record intact."""
    env = _first_draft_env()
    _bind(monkeypatch, env)
    results, audits = env["results"], env["audits"]

    with TestClient(api_main.app) as client:
        first = client.post("/api/evaluations/run", json=_payload(env))
    assert first.status_code == 200
    kept_id = first.json()["data"]["evaluation_id"]
    kept_result = results.get(kept_id)
    kept_audit = audits.get(kept_id)

    # The next submission must again reach the write path (a fresh first
    # submission in another context, not the reuse path of the stored lock).
    monkeypatch.setattr(api_main, "fact_lock_store", FactLockStore())
    with _faulting_put(audits, write_first=True):
        with TestClient(api_main.app, raise_server_exceptions=False) as client:
            failed = client.post("/api/evaluations/run", json=_payload(env))
    assert failed.status_code >= 400

    assert results.get(kept_id) == kept_result
    assert audits.get(kept_id) == kept_audit
    assert len(audits) == len(results)
