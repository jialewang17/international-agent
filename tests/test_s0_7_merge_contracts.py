"""S0-7 merged contracts: legacy display vs real step audit, format None, C06.

These tests pin the behaviour that must survive the team merge:

* displayed stage/gate statuses never contradict ``step_audit``;
* a completed generation sub-flow is **not** fact verification or approval;
* ``format`` keeps its remote contract while tolerating ``None``;
* task binding still fails closed before any generation.
"""
from pathlib import Path

import pytest

from api.schemas import PostGenerateRequest
from tools import story_post_gen as gen
from tools.genre_router import resolve_selection
from utils import step_audit as sa
from utils.step_audit import StepAudit

ROOT = Path(__file__).resolve().parents[1]


def _state(audit, **overrides):
    kwargs = dict(
        genre="post",
        skill_ids=["china-story-generation"],
        n_user=0,
        n_local=0,
        evidence_ok=False,
        aligned=False,
        has_draft=False,
        audit=audit,
    )
    kwargs.update(overrides)
    return gen._pipeline_state(**kwargs)


def _map(state, key="pipeline_steps"):
    return {x["id"]: x for x in state[key]}


def test_c00_failure_marks_later_steps_not_run():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    audit.failed("C00", "invalid genre", code="INVALID_GENRE")

    state = _state(audit)
    steps = _map(state)
    gates = _map(state, "gates")

    assert steps["DEFINE"]["status"] == "stop"
    assert steps["GROUND"]["status"] == "n/a"
    assert steps["PLAN"]["status"] == "n/a"
    assert steps["CREATE"]["status"] == "n/a"
    assert steps["REVISE_AUDIT"]["status"] == "n/a"
    assert steps["APPROVE"]["status"] == "n/a"
    assert gates["A"]["status"] == "n/a"
    assert gates["B"]["status"] == "n/a"
    assert gates["C"]["status"] == "n/a"


def test_c01_block_keeps_evidence_counts_and_stops_before_skill():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    audit.ok("C00")
    audit.blocked("C01", "alignment_failed", evidence_user=2, evidence_local=3)

    state = _state(audit, n_user=2, n_local=3, evidence_ok=True, aligned=False)
    steps = _map(state)
    gates = _map(state, "gates")
    executed = {x["id"]: x for x in state["legacy"]["executed_steps"]}

    assert steps["GROUND"]["status"] == "stop"
    assert "用户2/本地3" in steps["GROUND"]["detail"]
    assert gates["B"]["status"] == "stop"
    assert executed["RETRIEVAL"]["status"] == "stop"
    assert executed["ALIGNMENT"]["status"] == "stop"
    assert executed["SKILL_SELECT"]["status"] == "n/a"
    assert state["generation_mode"] == "legacy_independent_draft"
    assert state["legacy"]["formal_gates_executed"] is False


def test_c02_failure_keeps_ground_success_and_reports_skill_stop():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    audit.ok("C00")
    audit.ok("C01")
    audit.failed("C02", "skill_not_registered")

    state = _state(
        audit, n_user=1, n_local=2, evidence_ok=True, aligned=True, has_draft=False
    )
    steps = _map(state)
    gates = _map(state, "gates")
    executed = {x["id"]: x for x in state["legacy"]["executed_steps"]}

    assert steps["GROUND"]["status"] == "ok"
    assert gates["B"]["status"] == "legacy"
    assert steps["CREATE"]["status"] == "n/a"
    assert executed["SKILL_SELECT"]["status"] == "stop"
    assert executed["DRAFT"]["status"] == "n/a"


def test_c05_failure_marks_create_stopped_and_no_draft():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    for step in ("C00", "C01", "C02", "C03", "C04"):
        audit.ok(step)
    audit.failed("C05", "output_contract_violated")

    state = _state(
        audit, n_user=1, n_local=1, evidence_ok=True, aligned=True, has_draft=False
    )
    steps = _map(state)
    executed = {x["id"]: x for x in state["legacy"]["executed_steps"]}

    assert steps["CREATE"]["status"] == "stop"
    assert executed["DRAFT"]["status"] == "stop"
    assert state["gates"][2]["status"] == "n/a"  # Gate C never runs


def test_success_is_legacy_draft_not_formal_approval():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    for step in ("C00", "C01", "C02", "C03", "C04", "C05"):
        audit.ok(step)

    state = _state(
        audit, n_user=1, n_local=2, evidence_ok=True, aligned=True, has_draft=True
    )
    steps = _map(state)
    gates = _map(state, "gates")

    assert steps["CREATE"]["status"] == "legacy"
    assert steps["REVISE_AUDIT"]["status"] == "n/a"
    assert steps["APPROVE"]["status"] == "n/a"
    assert gates["A"]["status"] == "n/a"
    assert gates["B"]["status"] == "legacy"
    assert gates["C"]["status"] == "n/a"


def test_c06_complete_does_not_claim_facts_verified():
    audit = StepAudit(sa.PIPELINE_GENERATION)
    for step in ("C00", "C01", "C02", "C03", "C04", "C05"):
        audit.ok(step)

    finished = gen._finish_success_audit(
        audit, genre="post", body="一段非空正文。", skill_ids=["china-story-generation"]
    )
    c06 = next(s for s in finished["steps"] if s["step_id"] == "C06")
    self_check = c06["detail"]["self_check"]

    assert c06["status"] == sa.STATUS_OK
    assert self_check["every_fact_citable"].startswith("NOT_VERIFIED")
    assert self_check["no_fabricated_quote_or_link"].startswith("PENDING_HUMAN")
    assert c06["detail"]["human_review"] == "PENDING"
    assert c06["detail"]["publishable"] is False
    # COMPLETE only means the generation sub-flow finished, not approval.
    assert finished["verdict"] == "COMPLETE"
    assert finished["verdict"] != "APPROVED"


def test_format_none_and_empty_keep_remote_contract():
    assert PostGenerateRequest(theme="x").format == ""
    assert PostGenerateRequest(theme="x", format=None).format is None

    default = resolve_selection(genre="post", format_id=None)
    assert default.issue is None
    assert default.genre == "post"
    assert default.format == "social_post"

    explicit = resolve_selection(genre="post", format_id="social_post")
    assert explicit.issue is None
    assert explicit.format == "social_post"


def test_payload_carries_format_and_define_fields():
    from api.main import _build_generation_payload

    body = PostGenerateRequest(
        theme="", topic="苏绣", goal="文化理解", audience="海外青年", format=None
    )
    payload, task_id = _build_generation_payload(body)

    assert task_id == ""
    assert payload["theme"] == "苏绣"
    assert payload["format"] is None
    assert payload["user_brief"] and "文化理解" in payload["user_brief"]
    assert "topic" not in payload and "goal" not in payload


def test_unknown_task_id_still_fails_before_generation():
    from fastapi.testclient import TestClient

    import api.main as api_main

    client = TestClient(api_main.app)
    resp = client.post(
        "/api/posts/generate",
        json={"theme": "苏绣", "format": None, "task_id": "task-does-not-exist"},
    )
    assert resp.status_code == 404


def test_success_pipeline_string_does_not_claim_formal_stages():
    src = (ROOT / "tools" / "story_post_gen.py").read_text(encoding="utf-8")
    assert "no formal Plan/Revise/Approve" in src
    assert "Create(news) -> Revise & Audit -> Approve" not in src


def test_part3_refuses_to_score_when_part1_blocked():
    from api.evaluation_part3 import evaluate_part3_with_audit

    class SpyJudge:
        name = "spy"
        calls = 0

        def evaluate(self, *a, **k):  # pragma: no cover - must never run
            SpyJudge.calls += 1
            raise AssertionError("judge must not be called when Part 1 is blocked")

    result, audit = evaluate_part3_with_audit(
        "cv-1",
        "一段正文",
        {"task_id": "t-1"},
        SpyJudge(),
        part1_status="BLOCKED",
        task_id="t-1",
    )

    assert result.status == "RETURN_TO_PART1"
    assert result.return_to_part1 is True
    assert result.scores == {}
    assert SpyJudge.calls == 0
    e00 = next(s for s in audit["steps"] if s["step_id"] == "E00")
    assert e00["status"] == "BLOCKED"


def test_part3_without_judge_also_respects_part1_block():
    from api.evaluation_part3 import evaluate_part3_with_audit

    result, _ = evaluate_part3_with_audit(
        "cv-1", "正文", {}, None, part1_status="BLOCKED", task_id="t-1"
    )
    assert result.status == "RETURN_TO_PART1"
    assert result.scores == {}
