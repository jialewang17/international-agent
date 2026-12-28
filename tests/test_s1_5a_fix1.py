"""S1-5A-FIX1. Offline endpoint tests using the S1-5A fixtures."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from copy import deepcopy

from fastapi.testclient import TestClient

import api.main as api
from api.fact_lock import FactLockStore
import test_s1_5a_evaluation_entry_consistency as entry
import test_s1_5a_evaluation_write_rollback as writes


def _first_draft_env():
    """Replay env whose target has not been submitted yet.

    S1-5B-FIX1 v2 reuses a stored evaluation together with its single version
    lock. These cases assert what a *first* submission writes and rolls back, so
    the pre-seeded lock of the fixture is removed; nothing else is changed.
    """
    env = entry.t.build_replay_env()
    env["fact_locks"] = FactLockStore()
    return env


def _state(env):
    return deepcopy((env["results"]._results, env["audits"]._records))


def _incomplete(mp, change):
    env = entry.t.build_replay_env()
    data, _, _ = entry._revision_child(mp, env, block_preservation=True)
    assert data["status"] == "REVISION_PART1_BLOCKED"
    child = env["versions"].get_version(data["new_version_id"])
    change(child, env)
    before = _state(env)
    calls = []
    judges = entry._judge_pair()

    def provider():
        calls.append(1)
        return judges

    mp.setattr(api, "evaluation_judge_provider", provider)
    with TestClient(api.app) as client:
        resp = entry._post_eval(client, env, child.content_version_id, entry._sha(child.content))
    body = resp.json()
    observed = (resp.status_code, body.get("detail", {}).get("code"),
                len(calls), judges[0].calls, judges[1].calls,
                len(env["results"]) - len(before[0]), len(env["audits"]) - len(before[1]),
                (body.get("part1") or {}).get("status"))
    assert observed == (409, entry.INCOMPLETE_CODE, 0, 0, 0, 0, 0, None), observed
    assert _state(env) == before


def test_parent_only_blocked_child(monkeypatch):
    def change(child, env):
        assert child.parent_version_id
        child.revision_metadata = child.revision_of_evaluation_id = None
    _incomplete(monkeypatch, change)


def test_source_missing_from_store(monkeypatch):
    def change(child, env):
        env["results"].rollback([child.revision_of_evaluation_id])
    _incomplete(monkeypatch, change)


def test_disagreeing_source_ids(monkeypatch):
    _incomplete(monkeypatch, lambda c, e: c.revision_metadata.update(source_evaluation_id="other"))


def test_parent_not_the_evaluated_version(monkeypatch):
    _incomplete(monkeypatch, lambda c, e: setattr(c, "parent_version_id", e["master"].content_version_id))


def test_unknown_revision(monkeypatch):
    _incomplete(monkeypatch, lambda c, e: c.revision_metadata.update(revision_id="rev-unknown"))


def test_wrong_iteration(monkeypatch):
    _incomplete(monkeypatch, lambda c, e: c.revision_metadata.update(iteration=2))


def test_child_missing_audit(monkeypatch):
    _incomplete(monkeypatch, lambda c, e: e["audits"]._records.pop(c.revision_metadata["new_evaluation_id"]))


def test_child_wrong_audit(monkeypatch):
    def change(child, env):
        row = env["audits"]._records[child.revision_metadata["new_evaluation_id"]]
        row["part1"]["status"] = "PASS"
    _incomplete(monkeypatch, change)


def test_read_during_rollback(monkeypatch):
    """Force GET to try the real lock while the writer pauses before undo."""
    env = _first_draft_env()
    writes._bind(monkeypatch, env)
    before = _state(env)
    pending, resume, tried = Event(), Event(), Event()
    put = env["results"].put_new_tracked
    lock = api.EVALUATION_WRITE_LOCK
    ids, acquired = [], []

    def paused_put(result):
        undo = put(result)
        ids.append(result.evaluation_id)

        def paused_undo():
            pending.set()
            try:
                assert resume.wait(20)
            finally:
                undo()
        return paused_undo

    class ObserveLock:
        def __enter__(self):
            if pending.is_set() and not tried.is_set():
                acquired.append(lock.acquire(blocking=False))
                tried.set()
                if acquired[-1]:
                    return self
            lock.acquire()
            return self

        def __exit__(self, *args):
            lock.release()

    monkeypatch.setattr(api, "EVALUATION_WRITE_LOCK", ObserveLock())
    monkeypatch.setattr(env["results"], "put_new_tracked", paused_put)
    with (writes._faulting_put(env["audits"], write_first=False),
          TestClient(api.app, raise_server_exceptions=False) as post,
          TestClient(api.app) as get,
          ThreadPoolExecutor(max_workers=2) as pool):
        writer = pool.submit(post.post, "/api/evaluations/run", json=writes._payload(env))
        try:
            assert pending.wait(10)
            url = "/api/evaluations/" + ids[0]
            reader = pool.submit(get.get, url)
            assert tried.wait(10)
            if acquired[0]:
                reader.result(timeout=5)
        finally:
            resume.set()
        failed = writer.result(timeout=10)
        read = reader.result(timeout=10)
        after = get.get(url)
    observed = (failed.status_code, acquired, read.status_code,
                "part1" in read.json(), after.status_code)
    assert observed == (409, [False], 404, False, 404), observed
    assert _state(env) == before


def test_result_raises_after_insert(monkeypatch):
    env = _first_draft_env()
    writes._bind(monkeypatch, env)
    before = _state(env)
    with writes._faulting_put(env["results"], write_first=True), TestClient(api.app) as client:
        response = client.post("/api/evaluations/run", json=writes._payload(env))
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "EVALUATION_WRITE_CONFLICT"
    assert _state(env) == before


def test_preexisting_id_is_not_deleted(monkeypatch):
    env = _first_draft_env()
    writes._bind(monkeypatch, env)
    before = _state(env)
    monkeypatch.setattr(api, "uuid4", lambda: env["evaluation_id"])
    with TestClient(api.app) as client:
        response = client.post("/api/evaluations/run", json=writes._payload(env))
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "EVALUATION_WRITE_CONFLICT"
    assert _state(env) == before


def test_concurrent_repeats_preserve_block(monkeypatch):
    env = entry.t.build_replay_env()
    data, _, _ = entry._revision_child(monkeypatch, env, block_preservation=True)
    before = _state(env)
    calls = []

    def provider():
        calls.append(1)
        return entry._judge_pair()

    monkeypatch.setattr(api, "evaluation_judge_provider", provider)
    with TestClient(api.app) as client, ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(entry._post_eval, client, env, data["new_version_id"]) for _ in range(6)]
        for job in jobs:
            response = job.result(timeout=15)
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == entry.BOUND_CODE
            assert response.json()["detail"]["evaluation_id"] == data["new_evaluation_id"]
        read = client.get("/api/evaluations/" + data["new_evaluation_id"])
        assert read.json()["part1"]["status"] == "BLOCKED"
    assert not calls
    assert _state(env) == before
