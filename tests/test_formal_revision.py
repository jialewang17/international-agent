"""S1-4A offline tests: trusted Revision Input -> Revision Plan -> directed
revision generation -> new ContentVersion -> formal re-evaluation.

Uses the actual S1-3B live tea-culture content / EvaluationResult / EvidencePack
and real sanitized diagnostics as an offline replay fixture. Model generators
and judges are explicit TEST DOUBLEs; no real model or Neo4j call is made.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore
from api.evidence_store import EvidencePackStore
from api.fact_lock import FactLockStore
from api.fact_lock_binding import try_build_initial_lock
from api.formal_claim_association import FormalClaimAssociationError
from api.formal_evaluation_part1 import (
    PRESERVATION_NOT_APPLICABLE,
    _preservation_summary,
)
from api.formal_revision import (
    FormalRevisionError,
    REVISION_COMPLETED,
    REVISION_MAX_ITERATIONS_REACHED,
    REVISION_PART1_BLOCKED,
    build_revision_comparison,
    run_formal_revision,
)
from api.revision_input import (
    FormalRevisionInput,
    RevisionInputError,
    build_formal_revision_input,
)
from api.revision_plan import RevisionPlanError, compile_revision_plan
from api.revision_store import RevisionRecordStore
from api.schemas import (
    Claim,
    ContentVersion,
    EvaluationResult,
    EvidencePack,
)
from api.story_session import (
    GroundDigest,
    JointConfirmation,
    NarrativePlan,
    StorySection,
    StorySessionStore,
)
from api.versioning import ContentVersionStore
from api.workflow import WorkflowStateMachine
from tools.revision_gen import (
    REVISION_DIAGNOSTIC_STORE,
    RevisionGenerationError,
    generate_revision,
)
from test_formal_evaluation_skill import (
    MockContentJudge,
    MockSemanticJudge,
    FakeModel,
)
from api.evaluation_part3 import JudgeDimensionOutput

FIXTURE = Path(__file__).parent / "fixtures" / "s1_3b_tea_live_replay.json"
CANONICAL_DIMENSIONS = (
    "cross_cultural_comprehensibility",
    "cultural_expression_quality",
    "audience_fit",
    "narrative_engagement_potential",
    "genre_platform_fit",
    "naturalness_non_sloganeering",
)

VALID_REVISED_CONTENT = (
    "Tea is everywhere in Chinese daily life — at home, at work, in teahouses, "
    "restaurants, and temples, people brew or boil tea. "
    "Tea is an important part of social life and of ceremonies such as weddings and sacrifices. "
    "China's traditional tea processing techniques and their associated social practices "
    "have been inscribed on UNESCO's Representative List of the Intangible Cultural Heritage of Humanity."
)
VALID_REVISED_CONTENT_2 = (
    "People brew or boil tea at home, at work, in teahouses, restaurants, and temples: "
    "tea is everywhere in Chinese daily life. "
    "Tea is an important part of social life and of ceremonies such as weddings and sacrifices. "
    "China's traditional tea processing techniques and their associated social practices "
    "have been inscribed on UNESCO's Representative List of the Intangible Cultural Heritage of Humanity."
)
VALID_REVISED_EVIDENCE_MAP = [
    {
        "claim_id": "C1",
        "claim_text": (
            "Tea is everywhere in Chinese daily life — at home, at work, in teahouses, "
            "restaurants, and temples, people brew or boil tea."
        ),
        "claim_type": "fact",
        "evidence_ids": ["ev_s13b_tea_unesco"],
    },
    {
        "claim_id": "C2",
        "claim_text": (
            "Tea is an important part of social life and of ceremonies such as weddings and sacrifices."
        ),
        "claim_type": "fact",
        "evidence_ids": ["ev_s13b_tea_unesco"],
    },
    {
        "claim_id": "C3",
        "claim_text": (
            "China's traditional tea processing techniques and their associated social practices "
            "have been inscribed on UNESCO's Representative List of the Intangible Cultural Heritage of Humanity."
        ),
        "claim_type": "fact",
        "evidence_ids": ["ev_s13b_tea_cgtn"],
    },
]
VALID_REVISED_EVIDENCE_MAP_2 = [
    {
        "claim_id": "C1",
        "claim_text": (
            "People brew or boil tea at home, at work, in teahouses, restaurants, and temples: "
            "tea is everywhere in Chinese daily life."
        ),
        "claim_type": "fact",
        "evidence_ids": ["ev_s13b_tea_unesco"],
    },
    VALID_REVISED_EVIDENCE_MAP[1],
    VALID_REVISED_EVIDENCE_MAP[2],
]


def _payload(content: str, evidence_map=None, **extra):
    payload = {
        "post": content,
        "evidence_map": deepcopy(evidence_map or VALID_REVISED_EVIDENCE_MAP),
        "research_gaps": [],
    }
    payload.update(extra)
    return payload


def _load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _insert_exact_version(store: ContentVersionStore, version: ContentVersion):
    store._versions[version.content_version_id] = version


def _complete_first_draft_part1(fx):
    """Add the fields the production Part 1 adapter always emits.

    The archived S1-3B sidecar predates the S1-4B preservation summary, so this
    replay fixture fills in exactly what ``_preservation_summary([], [])``
    returns for a first draft (no protected parent facts). Nothing else about
    the archived sidecar is changed.
    """
    part1 = fx["evaluation_sidecar"]["part1"]
    part1.setdefault("protected_fact_checks", [])
    part1.setdefault("protected_fact_status", PRESERVATION_NOT_APPLICABLE)
    part1.setdefault("fact_preservation_summary", _preservation_summary([], []))
    return fx


def build_replay_env():
    fx = _complete_first_draft_part1(_load_fixture())
    packs = EvidencePackStore()
    pack = EvidencePack.model_validate(fx["pack"])
    packs.put(pack)
    claims = ClaimStore()
    extractor = DeterministicClaimExtractor()
    master_claims = extractor.extract(fx["master_content"])
    target_claims = extractor.extract(fx["target_content"])
    claims.put_many(fx["pack_id"], master_claims + target_claims)
    versions = ContentVersionStore()
    master = ContentVersion(
        content_version_id=fx["master_version_id"],
        content=fx["master_content"],
        task_id=fx["task_id"],
        parent_version_id=None,
        evidence_pack_id=fx["pack_id"],
        claim_ids=[c.claim_id for c in master_claims],
        content_role="master",
        language="zh-CN",
        plan_revision=1,
        genre="post",
        format="social_post",
        genre_output={},
        evidence_map=[],
    )
    target = ContentVersion(
        content_version_id=fx["target_version_id"],
        content=fx["target_content"],
        task_id=fx["task_id"],
        parent_version_id=None,
        evidence_pack_id=fx["pack_id"],
        claim_ids=[c.claim_id for c in target_claims],
        content_role="target",
        language="English",
        master_ref=fx["master_version_id"],
        plan_revision=1,
        genre="post",
        format="social_post",
        genre_output={},
        evidence_map=deepcopy(fx["target_evidence_map"]),
    )
    _insert_exact_version(versions, master)
    _insert_exact_version(versions, target)
    results = EvaluationResultStore()
    results.put(EvaluationResult.model_validate(fx["evaluation_result"]))
    audits = EvaluationAuditStore()
    audits.put(fx["evaluation_id"], fx["evaluation_sidecar"])
    sessions = StorySessionStore(
        state_machine=WorkflowStateMachine(), evidence_pack_store=packs
    )
    sessions.start(
        "Controlled S1-3B validation: Chinese tea culture and UNESCO intangible cultural heritage",
        "[CONTROLLED VALIDATION FIXTURE]",
        task_id=fx["task_id"],
    )
    sessions.attach_ground(
        fx["task_id"],
        GroundDigest(
            evidence_pack_id=fx["pack_id"],
            source_ids=[],
            evidence_ids=["ev_s13b_tea_unesco", "ev_s13b_tea_cgtn"],
        ),
    )
    sessions.save_plan(
        fx["task_id"],
        NarrativePlan(
            title="Tea culture controlled validation plan",
            central_message="Controlled S1-3B tea evaluation fixture",
            sections=[
                StorySection(
                    title="Tea in daily and ceremonial life",
                    evidence_ids=["ev_s13b_tea_unesco"],
                ),
                StorySection(
                    title="UNESCO listing",
                    evidence_ids=["ev_s13b_tea_cgtn"],
                ),
            ],
        ),
    )
    sessions.confirm(
        fx["task_id"],
        JointConfirmation(
            audience="young overseas readers interested in Chinese culture",
            genre="post",
            language="English",
            audience_knowledge="limited",
            platform="Instagram",
            user_requirements="Explain the verified facts clearly for an international audience",
        ),
    )
    # S1-5B: the first draft of this fixture passed Part 1, so it owns an
    # initial fact lock built through the same production adapter the API uses.
    fact_locks = FactLockStore()
    initial_lock, lock_reason = try_build_initial_lock(
        version=target,
        evaluation=results.get(fx["evaluation_id"]),
        part1=fx["evaluation_sidecar"]["part1"],
        evidence_pack=pack,
    )
    assert initial_lock is not None, lock_reason
    fact_locks.put_tracked(initial_lock)
    return {
        "fixture": fx,
        "packs": packs,
        "pack": pack,
        "claims": claims,
        "extractor": extractor,
        "versions": versions,
        "master": master,
        "target": target,
        "master_claims": master_claims,
        "target_claims": target_claims,
        "results": results,
        "audits": audits,
        "sessions": sessions,
        "revisions": RevisionRecordStore(),
        "fact_locks": fact_locks,
        "initial_lock": initial_lock,
        "task_id": fx["task_id"],
        "pack_id": fx["pack_id"],
        "evaluation_id": fx["evaluation_id"],
    }


def _input_from_env(env, **kwargs):
    return build_formal_revision_input(
        base_version_id=kwargs.pop("base_version_id", env["target"].content_version_id),
        evaluation_id=kwargs.pop("evaluation_id", env["evaluation_id"]),
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        evaluation_result_store=env["results"],
        evaluation_audit_store=env["audits"],
        session_store=env["sessions"],
        task_id=kwargs.pop("task_id", env["task_id"]),
        **kwargs,
    )


class SequenceGenerator:
    """TEST DOUBLE generator: returns queued payloads and records prompts."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = 0
        self.prompts = []
        self.bound = None
        self.model_name = "test-double-revision-model"
        self.is_test_double = True

    def bind(self, **kwargs):
        self.bound = kwargs
        return self

    def invoke(self, messages):
        self.prompts.append([m.content for m in messages])
        idx = min(self.calls, len(self.payloads) - 1)
        payload = self.payloads[idx]
        self.calls += 1
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, str):
            raw = payload
        else:
            raw = json.dumps(payload, ensure_ascii=False)
        return SimpleNamespace(
            content=raw,
            response_metadata={"finish_reason": "stop"},
            usage_metadata={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            additional_kwargs={},
        )


def _recommended_content_judge(*, calls_remaining: int = 1):
    dims = [
        JudgeDimensionOutput(
            dimension_id=dim,
            score=4 if dim != "genre_platform_fit" else 3,
            confidence=None,
            rationale="TEST DOUBLE re-evaluation",
            evidence_spans=[],
            problems=["TEST DOUBLE remaining issue: tone is too formal for the platform."],
            revision_suggestion="TEST DOUBLE adjust tone and structure using existing evidence only.",
        )
        for dim in CANONICAL_DIMENSIONS
    ]
    return MockContentJudge(
        dimensions=dims,
        priority_issues=[],
        revision_suggestions=[
            {
                "target_dimension": "genre_platform_fit",
                "problem": "TEST DOUBLE remaining issue",
                "instruction": "TEST DOUBLE adjust wording using existing evidence.",
                "preserve": ["verified_facts"],
            }
        ],
    )


# --------------------------------------------------------------------------- #
# 1. Trusted Revision Input
# --------------------------------------------------------------------------- #
def test_01_revision_input_from_real_tea_evaluation_replay():
    env = build_replay_env()
    before_target = env["versions"].get_version(env["target"].content_version_id).model_dump()
    before_eval = env["results"].get(env["evaluation_id"]).model_dump()
    rev_input = _input_from_env(env)
    assert isinstance(rev_input, FormalRevisionInput)
    assert rev_input.task_id == env["task_id"]
    assert rev_input.base_version_id == env["target"].content_version_id
    assert rev_input.base_content == env["target"].content
    assert rev_input.base_content_sha256 == env["fixture"]["content_sha256"]
    assert rev_input.master_version_id == env["master"].content_version_id
    assert rev_input.master_content == env["master"].content
    assert rev_input.plan_revision == 1
    assert rev_input.evidence_pack_id == env["pack_id"]
    assert rev_input.evaluation_id == env["evaluation_id"]
    assert rev_input.evaluation.status == "REVISION_RECOMMENDED"
    assert rev_input.part1["status"] == "PASS"
    assert rev_input.rubric_version == "CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1"
    assert len(rev_input.claims) == 3
    assert rev_input.task_context["platform"] == "Instagram"
    assert rev_input.task_context["language"] == "English"
    assert "user_materials" not in rev_input.task_context
    assert rev_input.judge_execution["diagnostic_id"] == "diag_e75c241481bd4c1280ea48e4d67a1998"
    # real diagnostic fixture preserved unchanged
    assert env["fixture"]["model_diagnostics"][0]["diagnostic_id"] == "diag_bb28e84132334f85bd0129a3cc0752b4"
    # original version/evaluation stores untouched by input read
    assert env["versions"].get_version(env["target"].content_version_id).model_dump() == before_target
    assert env["results"].get(env["evaluation_id"]).model_dump() == before_eval


def test_02_revision_input_rejects_stale_cross_task_wrong_version_rubric_and_master_role():
    env = build_replay_env()
    # expected SHA stale
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env, expected_content_sha256="0" * 64)
    assert exc.value.code == "CONTENT_SHA_MISMATCH"

    # cross-task evaluation
    ev = env["results"].get(env["evaluation_id"]).model_copy(update={"task_id": "other-task"})
    env["results"]._results[env["evaluation_id"]] = ev
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "CROSS_TASK_EVALUATION"
    env["results"]._results[env["evaluation_id"]] = EvaluationResult.model_validate(
        env["fixture"]["evaluation_result"]
    )

    # wrong version association
    ev2 = env["results"].get(env["evaluation_id"]).model_copy(
        update={"content_version_id": "another-version"}
    )
    env["results"]._results[env["evaluation_id"]] = ev2
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "EVALUATION_VERSION_MISMATCH"
    env["results"]._results[env["evaluation_id"]] = EvaluationResult.model_validate(
        env["fixture"]["evaluation_result"]
    )

    # stale evaluation: version content changed after evaluation
    target = env["versions"].get_version(env["target"].content_version_id)
    original = target.content
    target.content = original + " changed later"
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "EVALUATION_SHA_MISMATCH"
    target.content = original

    # rubric mismatch
    ev3 = env["results"].get(env["evaluation_id"]).model_copy(
        update={"rubric_version": "OLD_RUBRIC"}
    )
    env["results"]._results[env["evaluation_id"]] = ev3
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "RUBRIC_VERSION_MISMATCH"
    env["results"]._results[env["evaluation_id"]] = EvaluationResult.model_validate(
        env["fixture"]["evaluation_result"]
    )

    # plan revision mismatch
    session = env["sessions"].get(env["task_id"])
    plan = session.plan
    session.plan = plan.model_copy(update={"version": 2})
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(env)
    assert exc.value.code == "PLAN_REVISION_MISMATCH"
    session.plan = plan

    # master role version is out of S1-4A target-only scope
    with pytest.raises(RevisionInputError) as exc:
        _input_from_env(
            env,
            base_version_id=env["master"].content_version_id,
        )
    assert exc.value.code == "UNSUPPORTED_CONTENT_ROLE"


def test_03_blocked_suzhou_part1_sample_cannot_enter_revision():
    from test_formal_claim_association import _make_live_env

    live = _make_live_env()
    blocked = EvaluationResult(
        evaluation_id="eval-suzhou-blocked",
        content_version_id=live["target"].content_version_id,
        part="evaluation",
        status="RETURN_TO_PART1",
        task_id=live["target"].task_id,
        return_to_part1=True,
        claim_traces=[],
    )
    results = EvaluationResultStore()
    results.put(blocked)
    audits = EvaluationAuditStore()
    with pytest.raises(RevisionInputError) as exc:
        build_formal_revision_input(
            base_version_id=live["target"].content_version_id,
            evaluation_id="eval-suzhou-blocked",
            version_store=live["versions"],
            claim_store=live["claims"],
            evidence_pack_store=live["packs"],
            evaluation_result_store=results,
            evaluation_audit_store=audits,
            session_store=None,
        )
    assert exc.value.code == "PART1_NOT_PASSED"


# --------------------------------------------------------------------------- #
# 2. Revision Plan
# --------------------------------------------------------------------------- #
def test_04_revision_plan_merges_all_evaluation_feedback_and_exact_spans():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    assert len(plan.targets) == 6
    assert set(t.dimension_id for t in plan.targets) == set(CANONICAL_DIMENSIONS)
    by_dim = {t.dimension_id: t for t in plan.targets}
    # all six dimensions' actual problems included, not only revision_suggestions
    assert by_dim["cross_cultural_comprehensibility"].priority == "medium"
    assert by_dim["genre_platform_fit"].priority == "high"
    assert by_dim["audience_fit"].priority == "medium"
    assert by_dim["naturalness_non_sloganeering"].priority == "unspecified"
    assert by_dim["naturalness_non_sloganeering"].problems
    assert "The register is slightly formal" in by_dim["naturalness_non_sloganeering"].problems[0]
    assert by_dim["naturalness_non_sloganeering"].instructions
    # missing suggestion problem/preserve is supplemented from dimension context
    assert by_dim["naturalness_non_sloganeering"].suggestion_preserve_missing is True
    assert "verified_facts" in by_dim["naturalness_non_sloganeering"].preserve
    assert "confirmed_task_context" in by_dim["naturalness_non_sloganeering"].preserve
    # spans validated exact
    for target in plan.targets:
        for span in target.evidence_spans:
            text = rev_input.base_content[span["start"] : span["end"]]
            assert text == span["text"]
    assert any(s["origin"] == "priority_issue" for s in by_dim["genre_platform_fit"].evidence_spans)
    assert "E-D5-001" in by_dim["genre_platform_fit"].source_issue_ids
    assert len(plan.protected_fact_claims) == 3
    assert set(plan.base_evidence_ids) == {"ev_s13b_tea_unesco", "ev_s13b_tea_cgtn"}
    assert plan.plan_id.startswith("rpl_")


def test_05_revision_plan_rejects_mismatched_span_offsets():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    evaluation = env["results"].get(env["evaluation_id"])
    bad = evaluation.model_copy(deep=True)
    span = bad.dimensions[0].evidence_spans[0]
    span.start = 0
    span.end = len(span.text)
    # content[0:len(text)] != span.text
    bad_input = FormalRevisionInput(**{**rev_input.__dict__, "evaluation": bad})
    with pytest.raises(RevisionPlanError) as exc:
        compile_revision_plan(bad_input)
    assert exc.value.code == "REVISION_SPAN_MISMATCH"


# --------------------------------------------------------------------------- #
# 3. Directed revision generation + fact guards
# --------------------------------------------------------------------------- #
def test_06_generate_revision_reads_skill_base_master_evidence_plan_and_diagnostics():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    gen = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
    draft = generate_revision(rev_input, plan, generator=gen)
    assert draft.content == VALID_REVISED_CONTENT
    assert draft.base_version_id == env["target"].content_version_id
    assert draft.source_evaluation_id == env["evaluation_id"]
    assert gen.calls == 1
    assert gen.bound == {"response_format": {"type": "json_object"}}
    system_prompt, user_prompt = gen.prompts[0]
    assert "directed Revision" in system_prompt
    assert "sacrifices" in user_prompt
    assert rev_input.base_content in user_prompt
    assert rev_input.master_content in user_prompt
    assert "ev_s13b_tea_unesco" in user_prompt
    assert plan.plan_id in user_prompt
    assert "ChinaStory Generation Skill" in user_prompt or "china-story-generation" in user_prompt.lower() or "Generation" in user_prompt
    assert "sacrifices" in draft.content
    assert "ancestors" not in draft.content.lower()
    diag = REVISION_DIAGNOSTIC_STORE.get(draft.execution["diagnostic_id"])
    assert diag["status"] == "ok"
    assert diag["phase"] == "revision_target"
    assert diag["plan_id"] == plan.plan_id
    assert diag["model_calls"] == 1
    assert draft.execution["diagnostic_id"] == diag["diagnostic_id"]


def test_07_revision_rejects_unverified_suggestion_adoption_ancestors():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    bad_content = VALID_REVISED_CONTENT.replace(
        "ceremonies such as weddings and sacrifices.",
        "ceremonies such as weddings and sacrifices (ritual offerings to ancestors).",
    )
    bad_map = deepcopy(VALID_REVISED_EVIDENCE_MAP)
    bad_map[1]["claim_text"] = (
        "Tea is an important part of social life and of ceremonies such as weddings "
        "and sacrifices (ritual offerings to ancestors)."
    )
    gen = SequenceGenerator([_payload(bad_content, bad_map)])
    with pytest.raises(RevisionGenerationError) as exc:
        generate_revision(rev_input, plan, generator=gen)
    assert exc.value.code == "UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED"
    assert exc.value.diagnostic_id
    diag = REVISION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["status"] == "output_invalid"
    assert diag["error_code"] == "UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED"


@pytest.mark.parametrize(
    "new_content, expected_code",
    [
        (
            VALID_REVISED_CONTENT.replace(
                "China's traditional tea processing techniques",
                "In 2024, China's traditional tea processing techniques",
            ),
            "UNSUPPORTED_NEW_FACT",
        ),
        (
            VALID_REVISED_CONTENT.replace(
                "UNESCO's Representative List",
                "Emperor Shennong's Representative List",
            ),
            "FACT_LOSS_OR_DRIFT",
        ),
    ],
)
def test_08_revision_rejects_new_fact_and_fact_drift(new_content, expected_code):
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    # Keep evidence_map locating the mutated content; the guard rejects before
    # any persistence.
    sentences = [
        new_content.split(". ")[0] + ".",
        new_content.split(". ")[1] + ".",
        new_content.split(". ", 2)[2],
    ]
    emap = deepcopy(VALID_REVISED_EVIDENCE_MAP)
    for row, sentence in zip(emap, sentences):
        row["claim_text"] = sentence
    with pytest.raises(RevisionGenerationError) as exc:
        generate_revision(rev_input, plan, generator=SequenceGenerator([_payload(new_content, emap)]))
    assert exc.value.code == expected_code


def test_09_revision_model_output_anomalies_fail_closed():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    cases = [
        ("not json at all", "OUTPUT_INVALID"),
        ({"wrong_key": VALID_REVISED_CONTENT, "evidence_map": VALID_REVISED_EVIDENCE_MAP}, "OUTPUT_INVALID"),
        ({"post": VALID_REVISED_CONTENT, "evidence_map": [], "research_gaps": []}, "EVIDENCE_MAP_MISSING"),
        (_payload(VALID_REVISED_CONTENT, extra_field="x"), "OUTPUT_INVALID"),
    ]
    for payload, expected_code in cases:
        gen = SequenceGenerator([payload])
        with pytest.raises(RevisionGenerationError) as exc:
            generate_revision(rev_input, plan, generator=gen)
        assert exc.value.code == expected_code
        assert exc.value.diagnostic_id
    # model execution failure
    gen_err = SequenceGenerator([RuntimeError("SECRET_PROVIDER_TOKEN")])
    with pytest.raises(RevisionGenerationError) as exc:
        generate_revision(rev_input, plan, generator=gen_err)
    assert exc.value.code == "MODEL_EXECUTION_FAILED"
    diag = REVISION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["status"] == "model_execution_failed"
    assert "SECRET_PROVIDER_TOKEN" not in json.dumps(diag, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# 4. End-to-end offline revision + re-evaluation replay
# --------------------------------------------------------------------------- #
def test_10_formal_revision_creates_new_version_and_reevaluates_without_mutating_base():
    env = build_replay_env()
    base_version_before = env["versions"].get_version(env["target"].content_version_id).model_dump()
    base_eval_before = env["results"].get(env["evaluation_id"]).model_dump()
    base_audit_before = env["audits"].get(env["evaluation_id"])
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    content_judge = MockContentJudge()
    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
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
        generator=generator,
        semantic_judge=semantic,
        content_judge=content_judge,
        claim_extractor=env["extractor"],
        max_iterations=1,
    )
    assert outcome.status == REVISION_COMPLETED
    assert generator.calls == 1
    assert semantic.calls == 1
    assert content_judge.calls == 1
    new_version = env["versions"].get_version(outcome.new_version_id)
    assert new_version.content_version_id != env["target"].content_version_id
    assert new_version.parent_version_id == env["target"].content_version_id
    assert new_version.master_ref == env["master"].content_version_id
    assert new_version.plan_revision == 1
    assert new_version.evidence_pack_id == env["pack_id"]
    assert new_version.content == VALID_REVISED_CONTENT
    assert new_version.revision_of_evaluation_id == env["evaluation_id"]
    assert new_version.revision_metadata["revision_id"] == outcome.revision_id
    assert new_version.revision_metadata["source_evaluation_id"] == env["evaluation_id"]
    assert new_version.revision_metadata["new_evaluation_id"] == outcome.new_evaluation.evaluation_id
    assert new_version.revision_metadata["target_ids"]
    assert new_version.revision_metadata["before_content"] == env["target"].content
    assert new_version.revision_metadata["after_content"] == VALID_REVISED_CONTENT
    assert new_version.revision_metadata["generator_diagnostic_id"]
    # new claims were freshly extracted; old claim IDs/verdicts not copied
    assert new_version.claim_ids == [c.claim_id for c in env["extractor"].extract(VALID_REVISED_CONTENT)]
    assert set(new_version.claim_ids) != set(env["target"].claim_ids)
    assert [
        {
            "claim_id": r["claim_id"],
            "claim_text": r["claim_text"],
            "claim_type": r["claim_type"],
            "evidence_ids": r["evidence_ids"],
        }
        for r in new_version.evidence_map
    ] == VALID_REVISED_EVIDENCE_MAP
    assert all(r["support_status"] == "NOT_EVALUATED" for r in new_version.evidence_map)
    # old version and evaluation immutable
    assert env["versions"].get_version(env["target"].content_version_id).model_dump() == base_version_before
    assert env["results"].get(env["evaluation_id"]).model_dump() == base_eval_before
    assert env["audits"].get(env["evaluation_id"]) == base_audit_before
    # both independent evaluation results retained
    new_eval = env["results"].get(outcome.new_evaluation.evaluation_id)
    assert new_eval is not None
    assert new_eval.evaluation_id != env["evaluation_id"]
    assert new_eval.content_version_id == new_version.content_version_id
    assert new_eval.master_version_id == env["master"].content_version_id
    assert new_eval.plan_revision == 1
    assert new_eval.evidence_pack_id == env["pack_id"]
    assert new_eval.content_sha256 == new_version.revision_metadata["after_content_sha256"]
    assert new_eval.overall_score is None
    assert new_eval.human_review == "PENDING"
    assert new_eval.status in {"HUMAN_REVIEW_PENDING", "COMPLETED"}
    assert env["audits"].get(new_eval.evaluation_id) is not None
    # comparison is structured, no total/weighted/pass threshold
    comparison = outcome.comparison
    assert comparison["before_evaluation_id"] == env["evaluation_id"]
    assert comparison["after_evaluation_id"] == new_eval.evaluation_id
    assert len(comparison["dimensions"]) == 6
    assert all(d["before_score"] is not None for d in comparison["dimensions"])
    assert all(d["after_score"] is not None for d in comparison["dimensions"])
    assert comparison["before_overall_score"] is None
    assert comparison["after_overall_score"] is None
    assert comparison["aggregate_score_defined"] is False
    assert comparison["approval_or_threshold_defined"] is False
    assert comparison["fact_changes"]["claims_re_extracted"] is True
    assert comparison["fact_changes"]["old_claim_verdicts_copied"] is False
    assert len(comparison["target_resolution"]) == 6
    assert len(env["versions"].get_history(env["task_id"])) == 3  # master + base + revised
    record = env["revisions"].get(outcome.revision_id)
    assert record["status"] == REVISION_COMPLETED
    assert record["new_version_id"] == new_version.content_version_id
    assert record["revision_plan"]["targets"]
    assert record["generator_execution"]["diagnostic_id"]
    assert record["before_content"] == env["target"].content
    assert record["after_content"] == VALID_REVISED_CONTENT


def test_11_revision_replays_missing_suggestion_fields_from_dimension_context():
    env = build_replay_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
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
        generator=generator,
        semantic_judge=semantic,
        content_judge=MockContentJudge(),
        claim_extractor=env["extractor"],
        max_iterations=1,
    )
    targets = {t["dimension_id"]: t for t in outcome.revision_plan["targets"]}
    nat = targets["naturalness_non_sloganeering"]
    assert nat["problems"]
    assert nat["preserve"]
    assert nat["suggestion_problem_missing"] is True
    assert nat["suggestion_preserve_missing"] is True
    assert nat["problems_supplemented_from_dimension"] is True
    assert nat["evidence_spans"]
    # The plan preserves the original dimension problem, but the revision model
    # only receives the controlled execution view derived from it.
    user_prompt = generator.prompts[0][1]
    assert "The register is slightly formal" in json.dumps(
        outcome.revision_plan, ensure_ascii=False
    )
    assert "EXPRESSION_REVIEW" in user_prompt
    assert "The register is slightly formal" not in user_prompt
    assert "positive_and_negative" not in user_prompt


def test_12_failed_revision_keeps_original_version_and_evaluation_intact():
    env = build_replay_env()
    base_version_before = env["versions"].get_version(env["target"].content_version_id).model_dump()
    base_eval_before = env["results"].get(env["evaluation_id"]).model_dump()
    base_audit_before = env["audits"].get(env["evaluation_id"])
    bad_content = VALID_REVISED_CONTENT.replace(
        "ceremonies such as weddings and sacrifices.",
        "ceremonies such as weddings and sacrifices (ritual offerings to ancestors).",
    )
    bad_map = deepcopy(VALID_REVISED_EVIDENCE_MAP)
    bad_map[1]["claim_text"] = (
        "Tea is an important part of social life and of ceremonies such as weddings "
        "and sacrifices (ritual offerings to ancestors)."
    )
    generator = SequenceGenerator([_payload(bad_content, bad_map)])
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
            content_judge=MockContentJudge(),
            claim_extractor=env["extractor"],
        )
    assert exc.value.code == "UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED"
    assert exc.value.diagnostic_id
    assert len(env["versions"].get_history(env["task_id"])) == 2  # master + base target only
    assert env["versions"].get_version(env["target"].content_version_id).model_dump() == base_version_before
    assert env["results"].get(env["evaluation_id"]).model_dump() == base_eval_before
    assert env["audits"].get(env["evaluation_id"]) == base_audit_before
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"


def test_13_revision_dropping_fact_claim_is_rejected_before_version_creation():
    env = build_replay_env()
    short_content = (
        "Tea is everywhere in Chinese daily life: people brew or boil it at home, "
        "at work, in teahouses, restaurants, and temples. "
        "China's traditional tea processing techniques and their associated social practices "
        "have been inscribed on UNESCO's Representative List of the Intangible Cultural Heritage of Humanity."
    )
    short_map = [deepcopy(VALID_REVISED_EVIDENCE_MAP[0]), deepcopy(VALID_REVISED_EVIDENCE_MAP[2])]
    short_map[0]["claim_text"] = short_content.split(". ")[0] + "."
    generator = SequenceGenerator([_payload(short_content, short_map)])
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
            content_judge=MockContentJudge(),
            claim_extractor=env["extractor"],
        )
    assert exc.value.code == "FACT_LOSS_OR_DRIFT"
    assert len(env["versions"].get_history(env["task_id"])) == 2  # master + base target only


def test_14_revised_version_part1_blocked_stops_part3_and_keeps_blocked_result():
    env = build_replay_env()
    base_eval_before = env["results"].get(env["evaluation_id"]).model_dump()
    semantic = MockSemanticJudge(verdict="UNSUPPORTED")
    content_judge = MockContentJudge()
    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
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
        generator=generator,
        semantic_judge=semantic,
        content_judge=content_judge,
        claim_extractor=env["extractor"],
    )
    assert outcome.status == REVISION_PART1_BLOCKED
    assert content_judge.calls == 0
    assert outcome.new_evaluation.status == "RETURN_TO_PART1"
    assert outcome.new_evaluation.dimensions == []
    assert outcome.new_evaluation.scores == {}
    assert outcome.new_evaluation.overall_score is None
    assert outcome.new_evaluation.return_to_part1 is True
    assert outcome.comparison["part1_blocked"] is True
    assert all(r["status"] == "NOT_EVALUATED_PART1_BLOCKED" for r in outcome.comparison["target_resolution"])
    # new version retained for audit, original untouched
    assert len(env["versions"].get_history(env["task_id"])) == 3  # master + base + revised
    assert env["results"].get(env["evaluation_id"]).model_dump() == base_eval_before
    assert env["results"].get(outcome.new_evaluation.evaluation_id).status == "RETURN_TO_PART1"


def test_15_revision_loop_respects_max_iterations_cap():
    env = build_replay_env()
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
            generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=_recommended_content_judge(),
            claim_extractor=env["extractor"],
            max_iterations=0,
        )
    assert exc.value.code == "INVALID_MAX_ITERATIONS"
    with pytest.raises(FormalRevisionError) as exc2:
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
            generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=_recommended_content_judge(),
            claim_extractor=env["extractor"],
            max_iterations=99,
        )
    assert exc2.value.code == "MAX_ITERATIONS_EXCEEDED"

    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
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
        generator=generator,
        semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
        content_judge=_recommended_content_judge(),
        claim_extractor=env["extractor"],
        max_iterations=1,
    )
    assert generator.calls == 1
    assert outcome.status == REVISION_MAX_ITERATIONS_REACHED
    assert len(env["versions"].get_history(env["task_id"])) == 3  # master + base + one revision
    assert outcome.new_evaluation.status == "REVISION_RECOMMENDED"

    # two iterations are possible only when explicitly bounded and both evaluative
    # steps remain revision-recommended; generator called exactly twice.
    env2 = build_replay_env()
    gen2 = SequenceGenerator(
        [
            _payload(VALID_REVISED_CONTENT, VALID_REVISED_EVIDENCE_MAP),
            _payload(VALID_REVISED_CONTENT_2, VALID_REVISED_EVIDENCE_MAP_2),
        ]
    )
    outcome2 = run_formal_revision(
        base_version_id=env2["target"].content_version_id,
        evaluation_id=env2["evaluation_id"],
        version_store=env2["versions"],
        claim_store=env2["claims"],
        evidence_pack_store=env2["packs"],
        evaluation_result_store=env2["results"],
        evaluation_audit_store=env2["audits"],
        session_store=env2["sessions"],
        revision_store=env2["revisions"],
        generator=gen2,
        semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
        content_judge=_recommended_content_judge(),
        claim_extractor=env2["extractor"],
        max_iterations=2,
    )
    assert gen2.calls == 2
    assert outcome2.status == REVISION_MAX_ITERATIONS_REACHED
    assert len(env2["versions"].get_history(env2["task_id"])) == 4  # master + base + two revisions
    assert len(outcome2.iterations) == 2


# --------------------------------------------------------------------------- #
# 5. HTTP surface (offline; no real model)
# --------------------------------------------------------------------------- #
def _patch_revision_api(monkeypatch, env, generator, semantic, content_judge):
    results = EvaluationResultStore()
    results.put(EvaluationResult.model_validate(env["fixture"]["evaluation_result"]))
    audits = EvaluationAuditStore()
    audits.put(env["evaluation_id"], env["fixture"]["evaluation_sidecar"])
    revisions = RevisionRecordStore()
    monkeypatch.setattr(api_main, "content_version_store", env["versions"])
    monkeypatch.setattr(api_main, "claim_store", env["claims"])
    monkeypatch.setattr(api_main, "evidence_pack_store", env["packs"])
    monkeypatch.setattr(api_main, "story_session_store", env["sessions"])
    monkeypatch.setattr(api_main, "evaluation_result_store", results)
    monkeypatch.setattr(api_main, "evaluation_audit_store", audits)
    monkeypatch.setattr(api_main, "revision_record_store", revisions)
    monkeypatch.setattr(api_main, "fact_lock_store", env["fact_locks"])
    monkeypatch.setattr(api_main, "revision_generator_provider", lambda: generator)
    monkeypatch.setattr(
        api_main, "evaluation_judge_provider", lambda: (semantic, content_judge)
    )
    return TestClient(api_main.app), results, revisions


def test_16_http_revision_trigger_and_get_are_bound_and_reject_forged_fields(monkeypatch):
    env = build_replay_env()
    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    content_judge = MockContentJudge()
    client, results, revisions = _patch_revision_api(
        monkeypatch, env, generator, semantic, content_judge
    )
    forged = client.post(
        "/api/revisions/run",
        json={
            "content_version_id": env["target"].content_version_id,
            "evaluation_id": env["evaluation_id"],
            "scores": {"audience_fit": 5},
            "revision_suggestions": [],
        },
    )
    assert forged.status_code == 422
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
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["status"] == REVISION_COMPLETED
    assert data["base_version_id"] == env["target"].content_version_id
    assert data["new_version_id"] != data["base_version_id"]
    assert data["base_evaluation"]["evaluation_id"] == env["evaluation_id"]
    assert data["new_evaluation"]["evaluation_id"] == data["new_evaluation_id"]
    assert data["comparison"]["aggregate_score_defined"] is False
    assert data["new_version"]["parent_version_id"] == env["target"].content_version_id
    assert data["new_version"]["revision_of_evaluation_id"] == env["evaluation_id"]
    assert data["new_version"]["master_ref"] == env["master"].content_version_id
    assert len(results) == 2
    fetched = client.get(f"/api/revisions/{data['revision_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["data"]["revision_id"] == data["revision_id"]
    assert client.get("/api/revisions/missing").status_code == 404


def test_17_http_offline_revision_is_disabled_by_default(monkeypatch):
    env = build_replay_env()
    monkeypatch.setattr(api_main, "revision_generator_provider", api_main.default_revision_generator)
    monkeypatch.delenv("REVISION_ENABLE_LIVE", raising=False)
    import os

    assert os.environ.get("REVISION_ENABLE_LIVE") != "1"
    client = TestClient(api_main.app)
    response = client.post(
        "/api/revisions/run",
        json={
            "content_version_id": env["target"].content_version_id,
            "evaluation_id": env["evaluation_id"],
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "REVISION_GENERATOR_UNAVAILABLE"


def test_18_reevaluation_exception_rolls_back_candidate_and_keeps_original_intact():
    env = build_replay_env()
    base_version_before = env["versions"].get_version(env["target"].content_version_id).model_dump()
    base_eval_before = env["results"].get(env["evaluation_id"]).model_dump()
    base_audit_before = env["audits"].get(env["evaluation_id"])
    content_judge = MockContentJudge(error=RuntimeError("SECRET_REEVAL_FAILURE"))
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
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=content_judge,
            claim_extractor=env["extractor"],
        )
    assert exc.value.code in {"EVALUATION_OUTPUT_INVALID", "EVALUATION_MODEL_FAILED"}
    assert "SECRET_REEVAL_FAILURE" not in str(exc.value)
    # candidate version rolled back; original version/evaluation unchanged
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert env["versions"].get_version(env["target"].content_version_id).model_dump() == base_version_before
    assert env["results"].get(env["evaluation_id"]).model_dump() == base_eval_before
    assert env["audits"].get(env["evaluation_id"]) == base_audit_before
    assert len(env["results"]) == 1
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"


# --------------------------------------------------------------------------- #
# 6. S1-4B review fixes: semantic protected-fact preservation + guard bounds
# --------------------------------------------------------------------------- #
from api.claim_store import ClaimStoreError
from api.evaluation_judge import EvaluationJudgeError, ModelPart1SemanticJudge
from api.formal_evaluation_part1 import (
    PART1_BLOCKED as P1_BLOCKED,
    PART1_PASS as P1_PASS,
    PRESERVATION_DELETED,
    PRESERVATION_DRIFTED,
    PRESERVATION_FULLY,
    PRESERVATION_PARTIAL,
    PRESERVATION_UNCONFIRMED,
    evaluate_formal_part1,
)
from api.formal_claim_association import prepare_formal_evaluation_input
from api.revision_store import RevisionStoreError
from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore as EvalResultStore
import re


def _sentences(text: str):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def _evidence_map_for(content: str, sentence_start: int = 0):
    sents = _sentences(content)[sentence_start:]
    evids = ["ev_s13b_tea_unesco", "ev_s13b_tea_unesco", "ev_s13b_tea_cgtn"]
    rows = []
    for i, sent in enumerate(sents[:3]):
        rows.append(
            {
                "claim_id": f"C{i + 1}",
                "claim_text": sent,
                "claim_type": "fact",
                "evidence_ids": [evids[i]],
            }
        )
    return rows


def test_19_deterministic_guard_rejects_deletion_at_work_and_negation_drift():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)

    # Delete "at work" from the canonical location list.
    delete_work = VALID_REVISED_CONTENT.replace("at home, at work, in teahouses", "at home, in teahouses")
    assert delete_work != VALID_REVISED_CONTENT
    with pytest.raises(RevisionGenerationError) as exc:
        generate_revision(
            rev_input,
            plan,
            generator=SequenceGenerator(
                [_payload(delete_work, _evidence_map_for(delete_work))]
            ),
        )
    assert exc.value.code == "FACT_LOSS_OR_DRIFT"

    # Change affirmative "is an important part" to negated "is not an important part".
    negated = VALID_REVISED_CONTENT.replace(
        "Tea is an important part", "Tea is not an important part"
    )
    with pytest.raises(RevisionGenerationError) as exc2:
        generate_revision(
            rev_input,
            plan,
            generator=SequenceGenerator(
                [_payload(negated, _evidence_map_for(negated))]
            ),
        )
    assert exc2.value.code == "FACT_DRIFTED"


def test_20_pure_interactive_curious_question_is_allowed_and_real_reeval_passes():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    curious = "Curious? " + VALID_REVISED_CONTENT
    map_rows = _evidence_map_for(curious, sentence_start=1)
    draft = generate_revision(
        rev_input,
        plan,
        generator=SequenceGenerator([_payload(curious, map_rows)]),
    )
    assert draft.content.startswith("Curious?")
    assert "at work" in draft.content

    # Through the formal closure: Curious? is a non-factual interactional
    # expression and does not block factual claims or protection checks.
    env2 = build_replay_env()
    outcome = run_formal_revision(
        base_version_id=env2["target"].content_version_id,
        evaluation_id=env2["evaluation_id"],
        version_store=env2["versions"],
        claim_store=env2["claims"],
        evidence_pack_store=env2["packs"],
        evaluation_result_store=env2["results"],
        evaluation_audit_store=env2["audits"],
        session_store=env2["sessions"],
        revision_store=env2["revisions"],
        generator=SequenceGenerator([_payload(curious, map_rows)]),
        semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
        content_judge=MockContentJudge(),
        claim_extractor=env2["extractor"],
    )
    assert outcome.status in {"REVISION_COMPLETED", "REVISION_MAX_ITERATIONS_REACHED"}
    new_sidecar = env2["audits"].get(outcome.new_evaluation.evaluation_id)
    assert new_sidecar["part1"]["status"] == "PASS"
    assert new_sidecar["part1"]["protected_fact_status"] == PRESERVATION_FULLY
    assert any(
        c["structural_flags"] == ["QUESTION_FORM"] and c["claim_class"] == "NON_FACTUAL_EXPRESSION"
        for c in new_sidecar["part1"]["claims"]
    )


def _base_formal_input(env):
    return prepare_formal_evaluation_input(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["task_id"],
    )


@pytest.mark.parametrize(
    "status, expected_overall, should_pass",
    [
        ("FULLY_PRESERVED", "FULLY_PRESERVED", True),
        ("PARTIALLY_OMITTED", "PARTIALLY_OMITTED", False),
        ("FACT_DELETED", "FACT_DELETED", False),
        ("FACT_DRIFTED", "FACT_DRIFTED", False),
        ("UNCONFIRMED", "UNCONFIRMED", False),
        (None, "UNCONFIRMED", False),  # judge omits protected_fact_checks
    ],
)
def test_21_part1_semantic_preservation_statuses_gate_part3(
    status, expected_overall, should_pass
):
    env = build_replay_env()
    rev_input = _input_from_env(env)
    formal_input = _base_formal_input(env)
    protected = [
        {"claim_id": c.claim_id, "claim_text": c.text} for c in rev_input.claims
    ]

    def callback(**kw):
        claims = kw["claims"]
        verdicts = [
            {
                "claim_id": c["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "evidence_ids": list(c["candidate_evidence_ids"]),
            }
            for c in claims
        ]
        if status is None:
            checks = []
        else:
            checks = [
                {
                    "protected_claim_id": old["claim_id"],
                    "preservation_status": status,
                    "matched_new_claim_ids": [claims[0]["claim_id"]] if claims else [],
                    "rationale": f"TEST DOUBLE preservation {status}",
                }
                for old in kw.get("protected_fact_claims", [])
            ]
        return {"verdicts": verdicts, "protected_fact_checks": checks}

    semantic = MockSemanticJudge(callback=callback)
    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
        protected_fact_claims=protected,
    )
    assert semantic.calls == 1  # same single Part 1 call, no extra model call
    if should_pass:
        assert part1.status == P1_PASS
        assert part1.protected_fact_status == expected_overall
        assert part1.fact_preservation_summary["all_preserved"] is True
        assert all(c["claim_gate_status"] == "PASSED" for c in part1.claims)
    else:
        assert part1.status == P1_BLOCKED
        assert part1.protected_fact_status == expected_overall
        assert part1.fact_preservation_summary["all_preserved"] is False
        assert part1.passed_claim_ids == []
        assert all(
            "PROTECTED_FACT_PRESERVATION_FAILED" in c["blocking_reasons"]
            for c in part1.claims
            if c["claim_class"] == "FACTUAL_CLAIM"
        )
        assert any(i.startswith("protected_fact ") for i in part1.issues)
    assert all(
        check["protected_claim_id"] in {c.claim_id for c in rev_input.claims}
        for check in part1.protected_fact_checks
    )


def test_22_semantic_partial_omission_blocks_real_part3_call_and_records_trace():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    protected_ids = {c.claim_id for c in rev_input.claims}
    old_ids = [c.claim_id for c in rev_input.claims]

    def callback(**kw):
        claims = kw["claims"]
        verdicts = [
            {
                "claim_id": c["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "evidence_ids": list(c["candidate_evidence_ids"]),
            }
            for c in claims
        ]
        checks = []
        for idx, old in enumerate(kw.get("protected_fact_claims", [])):
            checks.append(
                {
                    "protected_claim_id": old["claim_id"],
                    "preservation_status": "PARTIALLY_OMITTED" if idx == 0 else "FULLY_PRESERVED",
                    "matched_new_claim_ids": [claims[min(idx, len(claims) - 1)]["claim_id"]],
                    "rationale": "TEST DOUBLE omitted a location detail",
                }
            )
        return {"verdicts": verdicts, "protected_fact_checks": checks}

    semantic = MockSemanticJudge(callback=callback)
    content_judge = MockContentJudge()
    generator = SequenceGenerator([_payload(VALID_REVISED_CONTENT)])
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
        generator=generator,
        semantic_judge=semantic,
        content_judge=content_judge,
        claim_extractor=env["extractor"],
    )
    assert outcome.status == REVISION_PART1_BLOCKED
    assert semantic.calls == 1
    assert content_judge.calls == 0  # Part 3 must not run
    assert outcome.new_evaluation.status == "RETURN_TO_PART1"
    assert outcome.new_evaluation.dimensions == []
    assert outcome.new_evaluation.overall_score is None
    sidecar = env["audits"].get(outcome.new_evaluation.evaluation_id)
    assert sidecar["part1"]["status"] == "BLOCKED"
    assert sidecar["part1"]["protected_fact_status"] == "PARTIALLY_OMITTED"
    checks = sidecar["part1"]["protected_fact_checks"]
    assert len(checks) == 3
    assert checks[0]["preservation_status"] == "PARTIALLY_OMITTED"
    assert checks[0]["protected_claim_id"] in protected_ids
    assert checks[0]["matched_new_claim_ids"]
    assert checks[0]["protected_claim_text"] in env["target"].content or checks[0]["protected_claim_text"]
    assert outcome.comparison["fact_changes"]["protected_fact_status"] == "PARTIALLY_OMITTED"
    assert outcome.revision_record["fact_preservation"]["status"] == "PARTIALLY_OMITTED"


def test_23_model_part1_judge_accepts_protected_checks_in_same_call():
    old_claim = {"claim_id": "clm_old", "claim_text": "Tea is served at home and at work."}
    new_claim = {
        "claim_id": "clm_new",
        "claim_text": "Tea is served at home and at work.",
        "candidate_evidence_ids": ["ev_a"],
    }
    payload = {
        "verdicts": [
            {
                "claim_id": "clm_new",
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "evidence_ids": ["ev_a"],
            }
        ],
        "protected_fact_checks": [
            {
                "protected_claim_id": "clm_old",
                "preservation_status": "FULLY_PRESERVED",
                "matched_new_claim_ids": ["clm_new"],
                "rationale": "TEST DOUBLE split sentence but all facts preserved",
            }
        ],
    }
    fake = FakeModel(payload=payload)
    judge = ModelPart1SemanticJudge(model=fake)
    result = judge.evaluate_claims(
        content="Tea is served at home and at work.",
        content_version_id="ver-new",
        claims=[new_claim],
        evidence=[{"evidence_id": "ev_a"}],
        protected_fact_claims=[old_claim],
    )
    assert result["verdicts"] == payload["verdicts"]
    assert result["protected_fact_checks"] == payload["protected_fact_checks"]
    assert fake.calls == 1
    human = fake.messages[1].content
    assert "Protected original factual claims" in human
    assert "Tea is served at home and at work." in human
    assert "protected_fact_checks" in human
    # malformed protected checks type is rejected as invalid output
    bad = ModelPart1SemanticJudge(
        model=FakeModel(payload={"verdicts": payload["verdicts"], "protected_fact_checks": {}})
    )
    with pytest.raises(EvaluationJudgeError) as exc:
        bad.evaluate_claims(
            content="x",
            content_version_id="v",
            claims=[new_claim],
            evidence=[{"evidence_id": "ev_a"}],
            protected_fact_claims=[old_claim],
        )
    assert exc.value.code == "JUDGE_OUTPUT_INVALID"


class _MutatingGenerator(SequenceGenerator):
    def __init__(self, payloads, mutator):
        super().__init__(payloads)
        self._mutator = mutator

    def invoke(self, messages):
        self._mutator()
        return super().invoke(messages)


@pytest.mark.parametrize(
    "mutation, expected_code",
    [
        ("target", "CONTENT_CHANGED_DURING_REVISION"),
        ("master", "MASTER_CHANGED_DURING_REVISION"),
        ("plan", "PLAN_CHANGED_DURING_REVISION"),
        ("pack", "EVIDENCE_PACK_CHANGED_DURING_REVISION"),
        ("evaluation", "SOURCE_EVALUATION_CHANGED_DURING_REVISION"),
        ("audit", "SOURCE_EVALUATION_AUDIT_CHANGED_DURING_REVISION"),
    ],
)
def test_24_context_snapshot_change_after_generation_blocks_persistence(
    mutation, expected_code
):
    env = build_replay_env()

    def mutate():
        if mutation == "target":
            v = env["versions"].get_version(env["target"].content_version_id)
            v.content += " late mutation"
        elif mutation == "master":
            v = env["versions"].get_version(env["master"].content_version_id)
            v.content += " late mutation"
        elif mutation == "plan":
            session = env["sessions"].get(env["task_id"])
            session.plan = session.plan.model_copy(update={"version": 2})
        elif mutation == "pack":
            env["packs"]._packs[env["pack_id"]].items[0].statement += " late mutation"
        elif mutation == "evaluation":
            old = env["results"]._results[env["evaluation_id"]]
            env["results"]._results[env["evaluation_id"]] = old.model_copy(
                update={"issues": ["mutated"]}
            )
        elif mutation == "audit":
            env["audits"]._records[env["evaluation_id"]]["trusted_context"]["complete"] = False

    generator = _MutatingGenerator([_payload(VALID_REVISED_CONTENT)], mutate)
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
            content_judge=MockContentJudge(),
            claim_extractor=env["extractor"],
        )
    assert exc.value.code == expected_code
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(env["results"]) == 1
    assert len(env["revisions"]) == 1


def test_25_partial_persistence_failures_rollback_all_candidate_artifacts(monkeypatch):
    # 1) Claim write fails after version creation
    env = build_replay_env()
    original_claims_count = len(env["claims"])
    original_put = env["claims"].put_many_tracked

    def fail_claims(pack_id, claims):
        raise ClaimStoreError("TEST DOUBLE claim store write failed")

    monkeypatch.setattr(env["claims"], "put_many_tracked", fail_claims)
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
            generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=MockContentJudge(),
            claim_extractor=env["extractor"],
        )
    assert exc.value.code == "REVISION_PERSISTENCE_FAILED"
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(env["results"]) == 1
    assert len(env["audits"]) == 1
    assert len(env["claims"]) == original_claims_count
    monkeypatch.setattr(env["claims"], "put_many_tracked", original_put)

    # 2) Evaluation audit sidecar write fails after EvaluationResultStore.put
    env2 = build_replay_env()
    original_audit_put = env2["audits"].put

    def fail_audit(evaluation_id, audit):
        if evaluation_id != env2["evaluation_id"]:
            raise RuntimeError("TEST DOUBLE audit write failed")
        return original_audit_put(evaluation_id, audit)

    monkeypatch.setattr(env2["audits"], "put", fail_audit)
    with pytest.raises(FormalRevisionError) as exc2:
        run_formal_revision(
            base_version_id=env2["target"].content_version_id,
            evaluation_id=env2["evaluation_id"],
            version_store=env2["versions"],
            claim_store=env2["claims"],
            evidence_pack_store=env2["packs"],
            evaluation_result_store=env2["results"],
            evaluation_audit_store=env2["audits"],
            session_store=env2["sessions"],
            revision_store=env2["revisions"],
            generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=MockContentJudge(),
            claim_extractor=env2["extractor"],
        )
    assert exc2.value.code == "REVISION_REEVALUATION_FAILED"
    assert len(env2["versions"].get_history(env2["task_id"])) == 2
    assert len(env2["results"]) == 1
    assert len(env2["audits"]) == 1
    assert env2["versions"].get_version(env2["target"].content_version_id).content == env2["target"].content

    # 3) Final revision record write fails: rollback versions, claims, evaluation, audit
    env3 = build_replay_env()
    original_claims_count3 = len(env3["claims"])

    def fail_record(revision_id, record):
        raise RevisionStoreError("TEST DOUBLE record write failed")

    monkeypatch.setattr(env3["revisions"], "put", fail_record)
    with pytest.raises(FormalRevisionError) as exc3:
        run_formal_revision(
            base_version_id=env3["target"].content_version_id,
            evaluation_id=env3["evaluation_id"],
            version_store=env3["versions"],
            claim_store=env3["claims"],
            evidence_pack_store=env3["packs"],
            evaluation_result_store=env3["results"],
            evaluation_audit_store=env3["audits"],
            session_store=env3["sessions"],
            revision_store=env3["revisions"],
            generator=SequenceGenerator([_payload(VALID_REVISED_CONTENT)]),
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            content_judge=MockContentJudge(),
            claim_extractor=env3["extractor"],
        )
    # The success record and the failure-record fallback both fail; the error
    # explicitly reports that no GET record can exist, rather than faking one.
    assert exc3.value.code == "REVISION_FAILURE_RECORD_WRITE_FAILED"
    assert exc3.value.revision_record is None
    assert env3["revisions"].get(exc3.value.revision_id) is None
    assert len(env3["versions"].get_history(env3["task_id"])) == 2
    assert len(env3["results"]) == 1
    assert len(env3["audits"]) == 1
    assert len(env3["claims"]) == original_claims_count3


def test_26_hashtag_platform_style_allowed_but_ancestors_suggestion_still_blocked():
    env = build_replay_env()
    rev_input = _input_from_env(env)
    plan = compile_revision_plan(rev_input)
    hashtags = "\n\n#ChineseTea #TeaCulture #IntangibleCulturalHeritage #UNESCO #ChineseCulture"
    styled = VALID_REVISED_CONTENT + hashtags
    draft = generate_revision(
        rev_input,
        plan,
        generator=SequenceGenerator([_payload(styled, VALID_REVISED_EVIDENCE_MAP)]),
    )
    assert "#ChineseTea" in draft.content
    assert "ancestors" not in draft.content.lower()
    # Same platform-style hashtags plus the forbidden unsupported cultural
    # explanation must still be rejected by the cultural suggestion guard.
    bad = VALID_REVISED_CONTENT.replace(
        "ceremonies such as weddings and sacrifices.",
        "ceremonies such as weddings and sacrifices (ritual offerings to ancestors).",
    ) + hashtags
    bad_map = deepcopy(VALID_REVISED_EVIDENCE_MAP)
    bad_map[1]["claim_text"] = (
        "Tea is an important part of social life and of ceremonies such as weddings "
        "and sacrifices (ritual offerings to ancestors)."
    )
    with pytest.raises(RevisionGenerationError) as exc:
        generate_revision(
            rev_input,
            plan,
            generator=SequenceGenerator([_payload(bad, bad_map)]),
        )
    assert exc.value.code == "UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED"
