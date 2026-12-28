"""S0-2B — ``/api/posts/generate`` task binding and Story Task boundary.

The endpoint has three legitimate shapes:

1. no ``task_id``  -> server assigns a task, creates V1 (legacy clients),
2. ``task_id`` of a legacy workflow task / a task this endpoint already owns,
3. ``task_id`` of a real Story Task -> gate checks, then an explicit 409
   because the formal Story Task generation seam is not wired yet.

An invented ``task_id`` must be a 404 and must not reach the model or any
store. These tests use a stubbed composer, so no model is ever called.
"""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from api import main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.evidence_store import EvidencePackStore
from api.schemas import GateDecision
from api.story_session import story_session_store
from api.versioning import ContentVersionStore
from api.workflow import workflow_state_machine
from tools import story_post_gen

PACK = {
    "evidence_pack_id": "ep_s02b_fixture",
    "items": [
        {
            "evidence_id": "ev_s02b_fixture",
            "source_id": "src_s02b_fixture",
            "statement": "苏绣是中国传统手工艺。",
            "category": "culture",
            "spans": [],
        }
    ],
    "sources": [
        {
            "source_id": "src_s02b_fixture",
            "uri": "https://example.org/synthetic-fixture",
            "title": "Synthetic test source",
            "source_type": "test",
        }
    ],
    "status": "ready",
}


@pytest.fixture()
def env(monkeypatch):
    """Fresh canonical stores + a recording stand-in for the composer."""
    versions = ContentVersionStore()
    packs = EvidencePackStore()
    claims = ClaimStore()

    monkeypatch.setattr(api_main, "content_version_store", versions)
    monkeypatch.setattr(api_main, "evidence_pack_store", packs)
    monkeypatch.setattr(api_main, "claim_store", claims)
    monkeypatch.setattr(api_main, "claim_extractor", DeterministicClaimExtractor())

    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return {
            "post": "Suzhou embroidery is a living craft.",
            "_evidence_pack": deepcopy(PACK),
            "hashtags": ["#SuzhouEmbroidery"],
        }

    monkeypatch.setattr(story_post_gen, "run_story_post_generation", fake_generate)

    return {
        "client": TestClient(api_main.app),
        "versions": versions,
        "packs": packs,
        "claims": claims,
        "calls": calls,
    }


def _story_task(*, gates="", genre=None, language=None):
    """Create a real Story Task and advance the shared state machine.

    ``gates=""``  -> PLAN, nothing decided.
    ``gates="A"`` -> PLAN, revision 1, Gate B (joint confirmation) passed, Gate A untouched.
    ``gates="AB"``-> as above plus trusted SUFFICIENT evidence (Gate A), at CREATE.
    """
    session = story_session_store.start("苏绣")
    task_id = session.task.task_id
    if genre is not None:
        session.task.genre = genre
    if language is not None:
        session.task.language = language

    workflow_state_machine.advance(task_id, "PLAN")
    if gates:
        workflow_state_machine.mark_plan_updated(task_id)  # plan_revision = 1
        workflow_state_machine.allow_joint_confirmation(task_id)
        workflow_state_machine.decide_gate(
            task_id,
            GateDecision(gate="B", decision="passed", decided_by="human"),
        )
    if gates == "AB":
        workflow_state_machine.set_evidence_status(task_id, "SUFFICIENT", "test evidence")
        workflow_state_machine.advance(task_id, "CREATE")
    return task_id


def test_legacy_generation_without_task_id_still_works(env):
    resp = env["client"].post(
        "/api/posts/generate", json={"theme": "苏绣", "genre": "post"}
    )

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    data = resp.json()["data"]
    assert data["task_id"]
    assert len(env["calls"]) == 1
    assert len(env["versions"].get_history(data["task_id"])) == 1


def test_unknown_task_id_is_rejected_before_any_side_effect(env):
    resp = env["client"].post(
        "/api/posts/generate",
        json={"task_id": "task-invented-by-client", "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 404
    detail = resp.json()["detail"]
    assert detail["code"] == "TASK_NOT_FOUND"

    # No model call, no pack, no claim, no content version.
    assert env["calls"] == []
    assert env["versions"].get_history("task-invented-by-client") == []
    assert len(env["packs"]) == 0
    assert len(env["claims"]) == 0


def test_task_created_by_this_endpoint_can_be_reused(env):
    first = env["client"].post(
        "/api/posts/generate", json={"theme": "苏绣", "genre": "post"}
    )
    task_id = first.json()["data"]["task_id"]

    second = env["client"].post(
        "/api/posts/generate",
        json={"task_id": task_id, "theme": "苏绣", "genre": "post"},
    )

    assert second.status_code == 200
    assert len(env["versions"].get_history(task_id)) == 2


def test_legacy_workflow_task_binding_is_preserved(env):
    task_id = "task-s02b-legacy-workflow"
    if not workflow_state_machine.has(task_id):
        workflow_state_machine.start(task_id)

    resp = env["client"].post(
        "/api/posts/generate",
        json={"task_id": task_id, "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 200
    version = env["versions"].get_version(resp.json()["data"]["content_version_id"])
    assert version.task_id == task_id


def test_story_task_without_gate_a_is_rejected(env):
    task_id = _story_task()

    resp = env["client"].post(
        "/api/posts/generate",
        json={"task_id": task_id, "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["gate"] in {"A", "stage"}
    assert env["calls"] == []
    assert env["versions"].get_history(task_id) == []


def test_story_task_with_missing_gate_a_is_rejected(env):
    task_id = _story_task(gates="AB")
    # Simulate a server-side trusted-evidence verdict that is no longer there.
    workflow_state_machine.get(task_id).gates.pop("A")

    resp = env["client"].post(
        "/api/posts/generate",
        json={"task_id": task_id, "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["gate"] == "A"
    assert env["calls"] == []
    assert env["versions"].get_history(task_id) == []


def test_stale_evidence_revision_is_rejected(env):
    task_id = _story_task(gates="AB")
    state = workflow_state_machine.get(task_id)
    state.evidence_checked_revision = state.plan_revision - 1  # evidence is now stale

    resp = env["client"].post(
        "/api/posts/generate",
        json={"task_id": task_id, "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["gate"] == "A"
    assert env["calls"] == []


def test_formal_story_task_with_missing_context_is_refused_not_faked(env):
    task_id = _story_task(gates="AB", genre="post", language="English")

    resp = env["client"].post(
        "/api/posts/generate",
        json={
            "task_id": task_id,
            "theme": "苏绣",
            "genre": "post",
            "language": "English",
        },
    )

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "PLAN_MISSING"
    assert detail["gate"] == "create"

    # Refused, not faked: nothing generated and nothing persisted.
    assert env["calls"] == []
    assert env["versions"].get_history(task_id) == []
    assert len(env["packs"]) == 0
    assert len(env["claims"]) == 0


def test_confirmed_task_parameter_mismatch_is_rejected(env):
    task_id = _story_task(gates="AB", genre="post", language="English")

    resp = env["client"].post(
        "/api/posts/generate",
        json={
            "task_id": task_id,
            "theme": "苏绣",
            "genre": "news",  # contradicts the confirmed task
            "language": "English",
        },
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["gate"] == "B"
    assert env["calls"] == []
    assert env["versions"].get_history(task_id) == []
