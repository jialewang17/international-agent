"""S0-2C — Plan failure paths must be typed, fixed-text and empty-safe.

Before this batch both Plan error branches did::

    str(exc).splitlines()[0][:300]

which raises ``IndexError`` when a provider exception carries an empty
message (``TimeoutError()``, ``ConnectionError()``), and which echoes the
raw SDK text — base URLs, auth headers, credentials — to the client.

These tests pin the replacement contract:

* empty-message failures produce ``MODEL_UNAVAILABLE`` / ``MODEL_CALL_FAILED``
  instead of ``IndexError``;
* the response text is a stable first-party message plus the exception class
  name only;
* JSON/dict-shaped credentials in the original message never reach the client;
* the feedback path keeps its pending/invalidated plan semantics on failure.

All models here are local test doubles; no network, no credentials.
"""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.plan_service as plan_service
import api.story_router as sr
from api.evidence_adapter import build_evidence_pack
from api.evidence_store import EvidencePackStore
from api.schemas import EvidencePack
from api.story_session import (
    DraftTaskContext,
    GroundDigest,
    NarrativePlan,
    StorySection,
    StorySessionStore,
)

#: Fabricated credentials — never used against a provider.
FAKE_KEY = "sk-live-FAKE-PLANSECRET-0001"
FAKE_TOKEN = "tok_fake_plan_access_0001"
FAKE_PASSWORD = "plan-hunter2-fake"

TOPIC = "苏绣"


class _EmptyMessageError(RuntimeError):
    """A provider-style exception whose ``str()`` is empty."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return ""


class _BoomModel:
    def __init__(self, exc: BaseException):
        self.exc = exc

    def invoke(self, _messages):
        raise self.exc


def _raise(exc: BaseException):
    raise exc


def _pack() -> EvidencePack:
    return build_evidence_pack([
        {"category": "工艺", "statement": "苏绣为中国四大名绣之一，以精细雅洁著称",
         "source": "https://www.ihchina.cn/project_details/13978/", "source_type": "本地库"},
    ])


def _ground_and_pack():
    pack = _pack()
    ground = GroundDigest(
        evidence_pack_id=pack.evidence_pack_id,
        source_ids=[s.source_id for s in pack.sources],
        evidence_ids=[i.evidence_id for i in pack.items],
    )
    return ground, pack


def _task() -> DraftTaskContext:
    return DraftTaskContext(topic=TOPIC)


def _fresh_client(monkeypatch):
    store = StorySessionStore()
    packs = EvidencePackStore()
    store.bind_evidence_pack_store(packs)
    monkeypatch.setattr(sr, "story_session_store", store)
    monkeypatch.setattr(sr, "_evidence_pack_store", packs)
    app = FastAPI()
    app.include_router(sr.router)
    return TestClient(app), store, packs


def _task_at_plan_stage(store: StorySessionStore, packs: EvidencePackStore) -> str:
    """Create a session whose Ground pack is attached (stage == PLAN)."""
    session = store.start(TOPIC)
    task_id = session.task.task_id
    pack = _pack()
    packs.put(pack)
    store.attach_ground(
        task_id,
        GroundDigest(
            evidence_pack_id=pack.evidence_pack_id,
            source_ids=[s.source_id for s in pack.sources],
            evidence_ids=[i.evidence_id for i in pack.items],
        ),
    )
    return task_id


def _task_with_saved_plan(
    store: StorySessionStore, packs: EvidencePackStore
) -> str:
    task_id = _task_at_plan_stage(store, packs)
    pack = packs.get(store.get(task_id).ground.evidence_pack_id)
    store.save_plan(
        task_id,
        NarrativePlan(
            title="v1 方案",
            central_message="中心信息",
            sections=[StorySection(title="s1", evidence_ids=[pack.items[0].evidence_id])],
        ),
    )
    return task_id


SETTINGS = {"audience": "青年", "genre": "post", "language": "English"}


def _review_the_saved_plan(monkeypatch, client, store, packs, task_id) -> int:
    """S1-4C: feedback is only legal for a REVIEWED plan.

    Drives the real candidate review (generate -> choose) with two TEST
    DOUBLES: the planner model and the semantic assessment. Neither touches the
    network; assessment behaviour itself is covered by
    tests/test_s14c_plan_evidence.py.
    """
    from api import gate_b_service

    pack = packs.get(store.get(task_id).ground.evidence_pack_id)
    eid = pack.items[0].evidence_id
    directions = [{
        "title": "苏绣入门",
        "angle": "从技艺说起",
        "central_message": "苏绣以精细雅洁著称",
        "sections": [{"title": "工艺", "purpose": "介绍", "evidence_ids": [eid]}],
    }]

    class _PlanModel:
        def invoke(self, _messages):
            return SimpleNamespace(
                content=json.dumps({"directions": directions}, ensure_ascii=False)
            )

    monkeypatch.setattr(plan_service, "_default_model", lambda: _PlanModel())
    monkeypatch.setattr(
        gate_b_service, "assess_candidate",
        lambda task, plan, pack, **kw: ("SUFFICIENT", "模拟：证据充分", [], []),
    )
    revision = store.machine.get(task_id).plan_revision
    r = client.post(f"/api/story-tasks/{task_id}/plan/generate",
                    json=dict(SETTINGS, expected_plan_revision=revision))
    assert r.status_code == 200, r.text
    cid = r.json()["data"]["candidates"][0]["candidate_id"]
    r = client.post(f"/api/story-tasks/{task_id}/plan", json={"candidate_id": cid})
    assert r.status_code == 200, r.text
    return r.json()["data"]["workflow"]["plan_revision"]


# ---------------------------------------------------------------------------
# service level
# ---------------------------------------------------------------------------

def test_model_build_failure_with_empty_message_is_typed(monkeypatch):
    """An empty ``str(exc)`` must not become an IndexError."""
    import model.factory as model_factory

    monkeypatch.setattr(
        model_factory.ModelFactory,
        "create",
        classmethod(lambda cls, **kwargs: _raise(_EmptyMessageError())),
    )
    ground, pack = _ground_and_pack()

    with pytest.raises(plan_service.PlanServiceError) as exc:
        plan_service.generate_plan_candidates(_task(), ground, pack)

    assert exc.value.code == "MODEL_UNAVAILABLE"
    assert "_EmptyMessageError" in str(exc.value)
    assert "规划模型客户端不可用" in str(exc.value)


def test_model_call_failure_with_empty_message_is_typed():
    ground, pack = _ground_and_pack()

    with pytest.raises(plan_service.PlanServiceError) as exc:
        plan_service.generate_plan_candidates(
            _task(), ground, pack, model=_BoomModel(TimeoutError())
        )

    assert exc.value.code == "MODEL_CALL_FAILED"
    assert "TimeoutError" in str(exc.value)
    assert "规划模型调用失败" in str(exc.value)


def test_model_call_failure_does_not_echo_json_credentials():
    leaky = (
        '{"api_key": "%s", "access_token": "%s", "password": "%s", '
        '"base_url": "https://upstream.invalid/v1"}'
        % (FAKE_KEY, FAKE_TOKEN, FAKE_PASSWORD)
    )
    ground, pack = _ground_and_pack()

    with pytest.raises(plan_service.PlanServiceError) as exc:
        plan_service.generate_plan_candidates(
            _task(), ground, pack, model=_BoomModel(RuntimeError(leaky))
        )

    message = str(exc.value)
    assert exc.value.code == "MODEL_CALL_FAILED"
    for secret in (FAKE_KEY, FAKE_TOKEN, FAKE_PASSWORD, "upstream.invalid"):
        assert secret not in message
    assert message.startswith("规划模型调用失败")


def test_model_build_failure_does_not_echo_plain_connection_error(monkeypatch):
    import model.factory as model_factory

    def _boom(cls, **kwargs):
        raise ConnectionError(
            f"failed to reach https://api.example.invalid/v1 (token={FAKE_TOKEN})"
        )

    monkeypatch.setattr(model_factory.ModelFactory, "create", classmethod(_boom))
    ground, pack = _ground_and_pack()

    with pytest.raises(plan_service.PlanServiceError) as exc:
        plan_service.generate_plan_candidates(_task(), ground, pack)

    assert exc.value.code == "MODEL_UNAVAILABLE"
    assert FAKE_TOKEN not in str(exc.value)
    assert "api.example.invalid" not in str(exc.value)


# ---------------------------------------------------------------------------
# HTTP: generate
# ---------------------------------------------------------------------------

def test_generate_endpoint_returns_503_with_fixed_text(monkeypatch):
    client, store, packs = _fresh_client(monkeypatch)
    task_id = _task_at_plan_stage(store, packs)

    leaked = f'{{"api_key": "{FAKE_KEY}"}}'
    monkeypatch.setattr(
        plan_service,
        "_default_model",
        lambda: _BoomModel(RuntimeError(leaked)),
    )

    resp = client.post(f"/api/story-tasks/{task_id}/plan/generate",
                       json=dict(SETTINGS, expected_plan_revision=0))

    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert detail["code"] == "MODEL_CALL_FAILED"
    # Fixed first-party text: no upstream text, no model class name, no secrets.
    assert detail["reason"] == "规划或证据检查未完成，请核对设置后重试"
    assert FAKE_KEY not in resp.text
    assert "api_key" not in resp.text


# ---------------------------------------------------------------------------
# HTTP: feedback keeps the invalidation contract on failure
# ---------------------------------------------------------------------------

def test_feedback_model_failure_is_fixed_text_and_keeps_pending(monkeypatch):
    client, store, packs = _fresh_client(monkeypatch)
    task_id = _task_with_saved_plan(store, packs)
    revision = _review_the_saved_plan(monkeypatch, client, store, packs, task_id)

    monkeypatch.setattr(
        plan_service,
        "_default_model",
        lambda: _BoomModel(_EmptyMessageError()),
    )

    resp = client.post(
        f"/api/story-tasks/{task_id}/feedback",
        json={"instruction": "更突出年轻传承人", "expected_plan_revision": revision},
    )

    # S1-4C: a failed revision is an HTTP error with fixed first-party text; the
    # exception class name is no longer echoed at all.
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert detail["code"] == "MODEL_CALL_FAILED"
    assert detail["reason"] == "规划或证据检查未完成，请核对设置后重试"
    assert "_EmptyMessageError" not in resp.text
    # The invalidated plan is not resurrected and the revision stays pending.
    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    assert snap["plan_update_pending"] is True
    assert snap["plan"] is None
    assert snap["feedback"] == ["更突出年轻传承人"]
    assert snap["joint_confirmed"] is False


def test_feedback_failure_never_leaks_credentials(monkeypatch):
    client, store, packs = _fresh_client(monkeypatch)
    task_id = _task_with_saved_plan(store, packs)
    revision = _review_the_saved_plan(monkeypatch, client, store, packs, task_id)

    leaky = f"upstream 401: Authorization: Bearer {FAKE_KEY}"
    monkeypatch.setattr(
        plan_service,
        "_default_model",
        lambda: _BoomModel(RuntimeError(leaky)),
    )

    resp = client.post(
        f"/api/story-tasks/{task_id}/feedback",
        json={"instruction": "改一下", "expected_plan_revision": revision},
    )

    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "MODEL_CALL_FAILED"
    assert FAKE_KEY not in resp.text
    assert "Bearer" not in resp.text


def test_feedback_records_instruction_without_fabricating_revision(monkeypatch):
    """A failed revision must not pretend the instruction was interpreted."""
    client, store, packs = _fresh_client(monkeypatch)
    task_id = _task_with_saved_plan(store, packs)
    revision = _review_the_saved_plan(monkeypatch, client, store, packs, task_id)
    monkeypatch.setattr(
        plan_service, "_default_model", lambda: _BoomModel(TimeoutError())
    )

    resp = client.post(
        f"/api/story-tasks/{task_id}/feedback",
        json={"instruction": "更口语化", "expected_plan_revision": revision},
    )
    assert resp.status_code == 503

    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    assert snap["feedback"] == ["更口语化"]
    assert snap["plan_update_pending"] is True
    assert snap["plan"] is None
    # no revised plan was fabricated: the revision counter only moved by the
    # invalidation itself, and there is no Plan to confirm
    assert snap["workflow"]["plan_revision"] == revision + 1
