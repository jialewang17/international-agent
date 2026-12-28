"""S1-4B-FIX offline regression tests.

All tests are deterministic, use the saved S1-3B tea replay fixture and explicit
TEST DOUBLEs. No real model or Neo4j call is made.
"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
import api.formal_evaluation as formal_evaluation
from api.evaluation_judge import ModelChinaStoryJudge
from api.formal_claim_association import resolve_formal_evaluation_context
from api.formal_evaluation_part1 import FormalPart1Result, evaluate_formal_part1
from api.formal_revision import FormalRevisionError, run_formal_revision
from api.revision_input import FormalRevisionInput, RevisionInputError
from api.revision_plan import build_execution_view, compile_revision_plan
from api.rubric_loader import load_rubric
from tools.generation_support import GenerationSupportError, load_transcreation_skills
from tools.revision_gen import (
    RevisionGenerationError,
    build_revision_prompt,
    validate_revision_fact_constraints,
)

from test_formal_evaluation_skill import (
    MockContentJudge,
    MockSemanticJudge,
    _compliant_env,
    _judge_payload,
)
from test_formal_revision import (
    SequenceGenerator,
    VALID_REVISED_CONTENT,
    VALID_REVISED_EVIDENCE_MAP,
    _input_from_env,
    _patch_revision_api,
    _payload,
    _recommended_content_judge,
    build_replay_env,
)

PHRASE = "ritual offerings to ancestors"


def _judge_execution() -> dict:
    return {
        "diagnostic_id": "diag_test_double",
        "phase": "part3_rubric_judge",
        "model": "test-double",
        "prompt_chars": 1,
    }


def _revision_env():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    skills = load_transcreation_skills(rev_input.genre or "")
    return env, rev_input, plan, skills


def test_revision_prompt_does_not_carry_unsupported_example():
    """PRECHECK failure: raw evaluator example leaked into both revision messages."""
    _env, rev_input, plan, skills = _revision_env()
    system = (
        "You are the ChinaStory directed Revision generator for a formal target-language ContentVersion."
    )
    prompt = build_revision_prompt(rev_input, plan, skills)
    assert PHRASE not in system
    assert PHRASE not in prompt
    assert prompt.count(PHRASE) == 0


def test_revision_plan_has_reproducible_execution_snapshot():
    """PRECHECK failure: plan_id did not cover protected facts / evidence binding."""
    env, rev_input, _plan, _skills = _revision_env()
    first = compile_revision_plan(rev_input)
    assert hasattr(first, "execution_snapshot_sha256")
    assert first.execution_snapshot_sha256

    changed = replace(
        rev_input,
        protected_fact_claims=(
            {**rev_input.part1_claim_traces[0], "claim_text": "People drink tea at work."},
        ),
    )
    second = compile_revision_plan(changed)
    assert second.execution_snapshot_sha256 != first.execution_snapshot_sha256


def test_empty_protected_facts_cannot_degrade_to_ordinary_initial_revision():
    """PRECHECK failure: an empty protected fact array was accepted."""
    env = build_replay_env()
    sidecar = env["audits"].get(env["evaluation_id"])
    sidecar["part1"]["claims"] = []
    env["audits"]._records[env["evaluation_id"]] = sidecar

    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "PROTECTED_FACTS_MISSING"


def test_model_judge_accepts_and_validates_revision_suggestion_extensions():
    """PRECHECK failure: extension fields were silently dropped."""
    content = "Suzhou embroidery is a traditional Chinese craft."
    payload = _judge_payload(
        content,
        revision_suggestions=[
            {
                "target_dimension": "cross_cultural_comprehensibility",
                "problem": "The term is unfamiliar.",
                "instruction": "Use only existing evidence.",
                "preserve": ["verified_facts"],
                "issue_id": "E-D1-001",
                "severity": "medium",
                "location": {"text": "Suzhou embroidery", "start": 0, "end": 17},
                "expected_check": "Term is explained without new facts.",
                "requires_fact_recheck": False,
                "source": "test-double-judge",
            }
        ],
        limitations=["TEST DOUBLE limitation"],
    )
    judge = ModelChinaStoryJudge(model=object(), skill_bundle=None)

    output = judge._parse_output(payload, content, _judge_execution())
    suggestion = output.revision_suggestions[0]
    assert suggestion["issue_id"] == "E-D1-001"
    assert suggestion["severity"] == "medium"
    assert suggestion["location"]["start"] == 0
    assert suggestion["expected_check"] == "Term is explained without new facts."
    assert suggestion["requires_fact_recheck"] is False
    assert output.execution_metadata["limitations"] == ["TEST DOUBLE limitation"]

    bad = _judge_payload(
        content,
        revision_suggestions=[
            {
                "target_dimension": "cross_cultural_comprehensibility",
                "instruction": "Use only existing evidence.",
                "location": {"text": "not in text", "start": 0, "end": 8},
            }
        ]
    )
    with pytest.raises(Exception):
        judge._parse_output(bad, content, _judge_execution())


def test_part3_context_has_minimal_evidence_and_part2_not_connected():
    """PRECHECK failure: Part 3 had no evidence context and no Part 2 status."""
    env = build_replay_env()
    fixture = env["fixture"]
    sidecar = env["audits"].get(fixture["evaluation_id"])
    part1_data = sidecar["part1"]
    part1 = FormalPart1Result(
        content_version_id=part1_data["content_version_id"],
        task_id=part1_data["task_id"],
        evidence_pack_id=part1_data["evidence_pack_id"],
        content_sha256=part1_data["content_sha256"],
        content_role=part1_data["content_role"],
        status=part1_data["status"],
        claims=part1_data["claims"],
        issues=part1_data["issues"],
        blocking_claim_ids=part1_data["blocking_claim_ids"],
        passed_claim_ids=part1_data["passed_claim_ids"],
        non_factual_claim_ids=part1_data["non_factual_claim_ids"],
        evidence_summary=part1_data["evidence_summary"],
        semantic_judge=part1_data["semantic_judge"],
    )
    formal_input, claims, pack = resolve_formal_evaluation_context(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["task_id"],
        expected_content_sha256=fixture["content_sha256"],
    )
    trusted = formal_evaluation._prepare_trusted_context(
        formal_input=formal_input,
        version_store=env["versions"],
        session_store=env["sessions"],
    )
    context = formal_evaluation._part3_context(
        evaluation_id=fixture["evaluation_id"],
        formal_input=formal_input,
        trusted=trusted,
        part1=part1,
        rubric=load_rubric(),
        claims=claims,
        evidence_pack=pack,
    )
    assert context["upstream_evaluation"]["part2_status"] == "NOT_CONNECTED"
    evidence_context = context["evidence_context"]
    assert evidence_context["part2_status"] == "NOT_CONNECTED"
    assert evidence_context["facts"]
    assert all("original_excerpts" in fact for fact in evidence_context["facts"])
    assert "statement" not in json.dumps(evidence_context, ensure_ascii=False)


def test_url_date_does_not_authorize_new_number_in_body():
    """PRECHECK failure: source URI/date strings were treated as evidence."""
    env, rev_input, _plan, _skills = _revision_env()
    pack = rev_input.evidence_pack.model_copy(deep=True)
    pack.sources[0].uri = "https://example.invalid/archive/2022-11-30"
    bad_input = FormalRevisionInput(**{**rev_input.__dict__, "evidence_pack": pack})
    new_content = VALID_REVISED_CONTENT + " This began in 2022."
    with pytest.raises(GenerationSupportError) as exc:
        validate_revision_fact_constraints(
            base_content=rev_input.base_content,
            new_content=new_content,
            revision_input=bad_input,
            plan=compile_revision_plan(rev_input),
            new_evidence_map=VALID_REVISED_EVIDENCE_MAP,
        )
    assert exc.value.code == "UNSUPPORTED_NEW_FACT"


def test_no_executable_actions_blocks_generation_before_model_call():
    """PRECHECK failure: raw free-text suggestions reached the model unfiltered."""
    env = build_replay_env()
    evaluation = env["results"].get(env["evaluation_id"])
    evaluation = evaluation.model_copy(deep=True)
    for dim in evaluation.dimensions:
        dim.problems = []
        dim.revision_suggestion = ""
        dim.evidence_spans = []
    evaluation.priority_issues = []
    evaluation.revision_suggestions = []
    env["results"]._results[env["evaluation_id"]] = evaluation

    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
    with pytest.raises(FormalRevisionError) as exc:
        run_formal_revision(
            base_version_id=env["target"].content_version_id,
            evaluation_id=env["evaluation_id"],
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
            evaluation_result_store=env["results"],
            evaluation_audit_store=env["audits"],
            session_store=env["sessions"],
            revision_store=env["revisions"],
            generator=generator,
            semantic_judge=object(),
            content_judge=object(),
            claim_extractor=env["extractor"],
            max_iterations=1,
        )
    assert exc.value.code == "NO_EXECUTABLE_REVISION_ACTIONS"
    assert generator.calls == 0


def _part1_env():
    env = build_replay_env()
    fixture = env["fixture"]
    prepared, claims, pack = resolve_formal_evaluation_context(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["task_id"],
        expected_content_sha256=fixture["content_sha256"],
    )
    return env, prepared, claims, pack


def _preservation_callback(*, question_only: bool):
    def callback(*, claims, protected_fact_claims, **kwargs):
        verdicts = []
        for index, claim in enumerate(claims):
            nonfactual = question_only and "QUESTION_FORM" in (
                claim.get("structural_flags") or []
            )
            verdicts.append(
                {
                    "claim_id": claim["claim_id"],
                    "claim_class": "NON_FACTUAL_EXPRESSION"
                    if nonfactual
                    else "FACTUAL_CLAIM",
                    "verdict": "NOT_APPLICABLE" if nonfactual else "SUPPORTED",
                    "rationale": "TEST DOUBLE",
                    "supported_aspects": [],
                    "unsupported_aspects": [],
                    "contradictions": [],
                    "missing_information": [],
                    "evidence_ids": [] if nonfactual else list(claim["candidate_evidence_ids"]),
                }
            )
        if question_only:
            matched = [
                c["claim_id"]
                for c in claims
                if "QUESTION_FORM" in (c.get("structural_flags") or [])
            ]
        else:
            matched = [
                c["claim_id"]
                for c in claims
                if "QUESTION_FORM" not in (c.get("structural_flags") or [])
            ][:2]
        checks = [
            {
                "protected_claim_id": old["claim_id"],
                "preservation_status": "FULLY_PRESERVED",
                "matched_new_claim_ids": matched,
                "rationale": "TEST DOUBLE preservation",
            }
            for old in protected_fact_claims
        ]
        return {"verdicts": verdicts, "protected_fact_checks": checks}

    return callback


def test_matching_only_interactional_question_blocks_preservation():
    env = _compliant_env()
    prepared, claims, pack = resolve_formal_evaluation_context(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["task_id"],
    )
    protected = [
        {
            "claim_id": "clm_old_work",
            "claim_text": "People drink tea at work.",
            "semantic_support_status": "SUPPORTED",
        }
    ]
    judge = MockSemanticJudge(callback=_preservation_callback(question_only=True))
    result = evaluate_formal_part1(
        prepared,
        content=env["target"].content,
        semantic_judge=judge,
        evidence_pack_items=[item.model_dump(mode="json") for item in pack.items],
        protected_fact_claims=protected,
    )
    assert result.status == "BLOCKED"
    assert result.protected_fact_status == "UNCONFIRMED"
    assert result.passed_claim_ids == []
    assert any("unqualified matched_new_claim_ids" in issue for issue in result.issues)


def test_valid_merge_and_split_of_protected_fact_can_pass():
    env, prepared, claims, pack = _part1_env()
    protected = [
        {
            "claim_id": "clm_old_work",
            "claim_text": "People drink tea at work and in teahouses.",
            "semantic_support_status": "SUPPORTED",
        }
    ]
    judge = MockSemanticJudge(callback=_preservation_callback(question_only=False))
    result = evaluate_formal_part1(
        prepared,
        content=env["target"].content,
        semantic_judge=judge,
        evidence_pack_items=[item.model_dump(mode="json") for item in pack.items],
        protected_fact_claims=protected,
    )
    assert result.status == "PASS"
    assert result.protected_fact_status == "FULLY_PRESERVED"
    assert result.passed_claim_ids
    assert all(
        check["preservation_status"] == "FULLY_PRESERVED"
        for check in result.protected_fact_checks
    )


def test_model_false_requires_fact_recheck_does_not_skip_part1():
    env = build_replay_env()
    evaluation = env["results"].get(env["evaluation_id"]).model_copy(deep=True)
    for suggestion in evaluation.revision_suggestions:
        suggestion.requires_fact_recheck = False
    env["results"]._results[env["evaluation_id"]] = evaluation
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    outcome = run_formal_revision(
        base_version_id=env["target"].content_version_id,
        evaluation_id=env["evaluation_id"],
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        evaluation_result_store=env["results"],
        evaluation_audit_store=env["audits"],
        session_store=env["sessions"],
        revision_store=env["revisions"],
        generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
        semantic_judge=semantic,
        content_judge=MockContentJudge(),
        claim_extractor=env["extractor"],
        max_iterations=1,
    )
    assert semantic.calls == 1
    assert outcome.new_evaluation.audit is not None
    assert outcome.new_evaluation.audit.part1_status == "PASS"


def test_preserve_text_cannot_reintroduce_unsupported_example():
    env = build_replay_env()
    evaluation = env["results"].get(env["evaluation_id"]).model_copy(deep=True)
    evaluation.revision_suggestions[1].preserve = [PHRASE]
    env["results"]._results[env["evaluation_id"]] = evaluation
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    skills = load_transcreation_skills(rev_input.genre or "")
    prompt = build_revision_prompt(rev_input, plan, skills)
    assert PHRASE not in prompt
    view = build_execution_view(plan, rev_input)
    assert all(PHRASE not in json.dumps(action, ensure_ascii=False) for action in view["actions"])


def test_failure_record_stages_messages_and_post_get_parity(monkeypatch):
    env = build_replay_env()
    generator = SequenceGenerator([RuntimeError("TEST DOUBLE model failure")])
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    content_judge = MockContentJudge()
    client, _results, revisions = _patch_revision_api(
        monkeypatch, env, generator, semantic, content_judge
    )
    response = client.post(
        "/api/revisions/run",
        json={
            "content_version_id": env["target"].content_version_id,
            "evaluation_id": env["evaluation_id"],
            "task_id": env["task_id"],
            "expected_content_sha256": env["fixture"]["content_sha256"],
            "max_iterations": 1,
        },
    )
    assert response.status_code == 503
    detail = response.json()["detail"]
    record = detail["revision_record"]
    assert record["stage"] == "generation"
    assert record["status"] == "REVISION_FAILED"
    assert record["model_calls"] == 1
    assert record["mock_model_calls"] == 1
    assert record["real_model_calls"] == 0
    assert record["diagnostic_id"]
    assert record["system_message_sha256"] and record["user_message_sha256"]
    assert record["system_message_chars"] > 0 and record["user_message_chars"] > 0
    fetched = client.get(f"/api/revisions/{record['revision_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["data"] == record
    assert len(revisions) == 1


def test_multi_round_interruption_rolls_back_all_created_artifacts():
    env = build_replay_env()
    original_claims = len(env["claims"])
    generator = SequenceGenerator(
        [_payload(VALID_REVISED_CONTENT), RuntimeError("TEST DOUBLE second-round failure")]
    )
    with pytest.raises(FormalRevisionError) as exc:
        run_formal_revision(
            base_version_id=env["target"].content_version_id,
            evaluation_id=env["evaluation_id"],
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
            evaluation_result_store=env["results"],
            evaluation_audit_store=env["audits"],
            session_store=env["sessions"],
            revision_store=env["revisions"],
            generator=generator,
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=_recommended_content_judge(),
            claim_extractor=env["extractor"],
            max_iterations=2,
        )
    assert generator.calls == 2
    assert exc.value.code == "MODEL_EXECUTION_FAILED"
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(env["results"]) == 1
    assert len(env["audits"]) == 1
    assert len(env["claims"]) == original_claims
    assert env["revisions"].get(exc.value.revision_id)["stage"] == "generation"
