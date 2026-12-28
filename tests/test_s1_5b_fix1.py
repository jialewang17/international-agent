"""Additional offline checks for the two actual API paths. Use S1-5B fixtures."""
from unittest.mock import patch
from fastapi.testclient import TestClient
import api.main as api
import test_s1_5b_fact_lock as previous
import test_formal_revision as t
import test_s1_5a_evaluation_entry_consistency as entry
from test_formal_evaluation_skill import MockContentJudge, MockSemanticJudge
from api.fact_lock import FactLockError

def test_fresh_evaluation_becomes_actual_revision_parent(monkeypatch):
    env = previous._cold_env()
    # Start without a seeded evaluation for this version.
    entry._bind(monkeypatch, env, judge_provider=lambda: (
        MockSemanticJudge(callback=entry._all_supported), t._recommended_content_judge()))
    with TestClient(api.app) as client:
        fresh = previous._post_eval(client, env, env["target"])
        assert fresh.status_code == 200, fresh.text
        new_id = fresh.json()["data"]["evaluation_id"]
        parent = fresh.json()["fact_lock"]
        assert parent["evaluation_id"] == new_id != env["evaluation_id"]
        assert fresh.json()["part1"]["status"] == "PASS"
        with patch.object(api, "evaluation_judge_provider") as provider:
            repeated = previous._post_eval(client, env, env["target"])
            assert repeated.status_code == 200, repeated.text
            assert repeated.json()["data"]["evaluation_id"] == new_id
            assert repeated.json()["fact_lock"] == parent
            provider.assert_not_called()
        assert len(env["fact_locks"]) == len(env["results"]) == len(env["audits"]) == 1
        generator = t.SequenceGenerator([t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP)])
        entry._bind(monkeypatch, env, generator=generator, judge_provider=lambda: (
            MockSemanticJudge(callback=entry._all_supported), MockContentJudge()))
        revised = client.post("/api/revisions/run", json=previous._revision_body(env, evaluation_id=new_id))
        assert revised.status_code == 200, revised.text
        data = revised.json()["data"]
        child = data["fact_lock"]
        assert child["parent_version_id"] == parent["version_id"]
        assert child["source_evaluation_id"] == new_id
        assert child["evaluation_id"] == data["new_evaluation_id"]
        assert child["version_id"] == data["new_version_id"]
        assert set(child["preserved_parent_claim_ids"]) == {f["claim_id"] for f in parent["facts"]}
        assert len(env["fact_locks"]) == 2
        for lock in (parent, child):
            url = "/api/fact-locks/{version_id}/{evaluation_id}".format(**lock)
            response = client.get(url, params={"task_id": env["task_id"]})
            assert response.status_code == 200
            assert response.json()["data"] == lock

def test_pass_without_lock_is_not_committed(monkeypatch):
    env = previous._cold_env()
    entry._bind(monkeypatch, env, judge_provider=previous._judges)
    counts = tuple(len(env[k]) for k in ("results", "audits", "fact_locks"))
    with patch.object(api, "try_build_initial_lock", return_value=(None, "FACT_LOCK_EVIDENCE_INCOMPLETE:no excerpt")), TestClient(api.app) as client:
        resp = previous._post_eval(client, env, env["target"])
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "FACT_LOCK_REQUIRED"
    assert counts == tuple(len(env[k]) for k in ("results", "audits", "fact_locks"))

def _after_insert(monkeypatch, revision):
    env = t.build_replay_env() if revision else previous._cold_env()
    gen = t.SequenceGenerator([t._payload(t.VALID_REVISED_CONTENT, t.VALID_REVISED_EVIDENCE_MAP)])
    entry._bind(monkeypatch, env, generator=gen, judge_provider=lambda: (
        MockSemanticJudge(callback=entry._all_supported), MockContentJudge()))
    store = env["fact_locks"]
    original = store.put_tracked
    inserted = []
    def fail_after(value):
        original(value)
        inserted.append(value.key)
        raise FactLockError("simulated post-insertion error")
    with patch.object(store, "put_tracked", side_effect=fail_after), TestClient(api.app, raise_server_exceptions=False) as client:
        if revision:
            response = client.post("/api/revisions/run", json=previous._revision_body(env))
        else:
            response = previous._post_eval(client, env, env["target"])
    assert response.status_code in (409, 500)
    assert len(inserted) == 1
    assert store.get(*inserted[0]) is None
    if revision:
        assert store.get(*env["initial_lock"].key) == env["initial_lock"]
    assert len(store) == len(env["results"]) == len(env["audits"]) == int(revision)
    assert len(env["versions"].get_history(env["task_id"])) == 2

def test_target_lock_post_insert_error(monkeypatch):
    _after_insert(monkeypatch, False)

def test_revision_lock_post_insert_error(monkeypatch):
    _after_insert(monkeypatch, True)

def test_concurrent_initial_evaluation_uses_one_lock(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    env = previous._cold_env()
    providers = []
    def make_judges():
        providers.append(1)
        return previous._judges()
    entry._bind(monkeypatch, env, judge_provider=make_judges)
    start = Barrier(8)
    def send(_):
        start.wait(timeout=15)
        return previous._post_eval(client, env, env["target"])
    with TestClient(api.app) as client, ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(send, range(8)))
    assert all(r.status_code == 200 for r in responses)
    assert len(providers) == 1
    first = responses[0].json()
    assert first["part1"]["status"] == "PASS"
    assert first["fact_lock"]["evaluation_id"] == first["data"]["evaluation_id"]
    for response in responses[1:]:
        assert response.json()["data"]["evaluation_id"] == first["data"]["evaluation_id"]
        assert response.json()["fact_lock"] == first["fact_lock"]
    assert len(env["results"]) == len(env["audits"]) == len(env["fact_locks"]) == 1


def test_wrong_source_cannot_use_same_version_lock(monkeypatch):
    env = t.build_replay_env()
    parent = env["initial_lock"]
    generator = t.SequenceGenerator([t._payload(t.VALID_REVISED_CONTENT)])
    entry._bind(monkeypatch, env, generator=generator, judge_provider=previous._judges)
    with TestClient(api.app) as client:
        response = client.post("/api/revisions/run",
                               json=previous._revision_body(env, evaluation_id="unknown-evaluation"))
        assert response.status_code in (404, 409), response.text
        assert client.get(f"/api/fact-locks/{parent.identity.version_id}/unknown-evaluation").status_code == 404
    assert generator.calls == 0
    assert env["fact_locks"].get(*parent.key) is parent
    assert len(env["results"]) == len(env["audits"]) == len(env["fact_locks"]) == 1
