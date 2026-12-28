"""S1-3A: formal Evaluation Skill backend integration tests (all offline).

Test doubles are explicitly marked TEST DOUBLE / is_test_double=True. The
real model judge classes are exercised through FakeModel responses only; no
network/model/Neo4j call is made. The S1-1E LIVE Suzhou fixtures are reused
for offline replay via test_formal_claim_association helpers.
"""
from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api.evaluation_judge as evaluation_judge
import api.evaluation_skill as evaluation_skill
import api.main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.evaluation_judge import (
    EVALUATION_DIAGNOSTIC_STORE,
    EvaluationJudgeError,
    ModelChinaStoryJudge,
    ModelPart1SemanticJudge,
)
from api.evaluation_part3 import (
    JudgeDimensionOutput,
    JudgeOutput,
    Part3Error,
    evaluate_part3,
    evaluate_part3_with_audit,
)
from api.evaluation_skill import (
    EvaluationSkillError,
    load_evaluation_skill,
)
from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore
from api.evidence_store import EvidencePackStore
from api.formal_claim_association import prepare_formal_evaluation_input
from api.formal_evaluation import (
    FormalEvaluationError,
    evaluate_formal_content_version,
)
from api.formal_evaluation_part1 import (
    CLAIM_FACTUAL,
    CLAIM_NON_FACTUAL,
    ORIGINAL_AVAILABLE,
    ORIGINAL_MISSING,
    ORIGINAL_NOT_APPLICABLE,
    PART1_BLOCKED,
    PART1_PASS,
    SEMANTIC_CONTRADICTED,
    SEMANTIC_INSUFFICIENT,
    SEMANTIC_NOT_APPLICABLE,
    SEMANTIC_NOT_EVALUATED,
    SEMANTIC_PARTIAL,
    SEMANTIC_SUPPORTED,
    SEMANTIC_UNSUPPORTED,
    TRACEABLE,
    evaluate_formal_part1,
)
from api.rubric_loader import CANONICAL_DIMENSION_IDS, load_rubric
from api.schemas import (
    EvaluationResult,
    EvidenceItem,
    EvidencePack,
    EvidenceSpan,
    Source,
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
from test_formal_claim_association import _make_live_env


# --------------------------------------------------------------------------- #
# Test doubles
# --------------------------------------------------------------------------- #
class FakeModel:
    """Records messages and returns a deterministic response; never calls network."""

    def __init__(
        self,
        payload=None,
        *,
        raw=None,
        error=None,
        metadata=None,
        usage=None,
    ):
        self.model_name = "fake-eval-model"
        self.payload = payload
        self.raw = raw
        self.error = error
        self.metadata = metadata or {"finish_reason": "stop"}
        self.usage = usage or {
            "prompt_tokens": 12,
            "completion_tokens": 8,
            "total_tokens": 20,
        }
        self.bound = None
        self.messages = None
        self.calls = 0

    def bind(self, **kwargs):
        self.bound = kwargs
        return self

    def invoke(self, messages):
        self.messages = messages
        self.calls += 1
        if self.error is not None:
            raise self.error
        content = (
            self.raw
            if self.raw is not None
            else json.dumps(self.payload, ensure_ascii=False)
        )
        return SimpleNamespace(
            content=content,
            response_metadata=dict(self.metadata),
            usage_metadata=dict(self.usage),
            additional_kwargs={},
        )


class MockSemanticJudge:
    name = "mock-part1-semantic-judge"
    model = "mock-model"
    is_test_double = True

    def __init__(self, *, verdict="SUPPORTED", callback=None, error=None):
        self.verdict = verdict
        self.callback = callback
        self.error = error
        self.calls = 0
        self.last_context = None
        self.last_execution = None

    @staticmethod
    def _default_preservation_checks(claims, protected_fact_claims):
        checks = []
        for index, old in enumerate(protected_fact_claims or []):
            matched = (
                [claims[min(index, len(claims) - 1)]["claim_id"]] if claims else []
            )
            checks.append(
                {
                    "protected_claim_id": old["claim_id"],
                    "preservation_status": "FULLY_PRESERVED",
                    "matched_new_claim_ids": matched,
                    "rationale": "TEST DOUBLE protected fact preserved",
                }
            )
        return checks

    def evaluate_claims(
        self,
        *,
        content,
        content_version_id,
        claims,
        evidence,
        protected_fact_claims=None,
    ):
        self.calls += 1
        self.last_context = {
            "content": content,
            "content_version_id": content_version_id,
            "claims": deepcopy(claims),
            "evidence": deepcopy(evidence),
            "protected_fact_claims": deepcopy(protected_fact_claims),
        }
        if self.error is not None:
            raise self.error
        if self.callback is not None:
            kwargs = {
                "content": content,
                "content_version_id": content_version_id,
                "claims": claims,
                "evidence": evidence,
            }
            if protected_fact_claims is not None:
                kwargs["protected_fact_claims"] = protected_fact_claims
            result = self.callback(**kwargs)
            if protected_fact_claims is not None:
                if isinstance(result, dict):
                    result = dict(result)
                    result.setdefault(
                        "protected_fact_checks",
                        self._default_preservation_checks(claims, protected_fact_claims),
                    )
                    return result
                return {
                    "verdicts": result,
                    "protected_fact_checks": self._default_preservation_checks(
                        claims, protected_fact_claims
                    ),
                }
            return result
        out = []
        for claim in claims:
            if "QUESTION_FORM" in (claim.get("structural_flags") or []):
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": "NON_FACTUAL_EXPRESSION",
                        "verdict": "NOT_APPLICABLE",
                        "rationale": "TEST DOUBLE pure interactional question",
                        "supported_aspects": [],
                        "unsupported_aspects": [],
                        "contradictions": [],
                        "missing_information": [],
                        "evidence_ids": [],
                    }
                )
            else:
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": "FACTUAL_CLAIM",
                        "verdict": self.verdict,
                        "rationale": "TEST DOUBLE semantic verdict",
                        "supported_aspects": ["TEST DOUBLE supported aspect"],
                        "unsupported_aspects": [],
                        "contradictions": [],
                        "missing_information": [],
                        "evidence_ids": list(claim["candidate_evidence_ids"]),
                    }
                )
        if protected_fact_claims is not None:
            return {
                "verdicts": out,
                "protected_fact_checks": self._default_preservation_checks(
                    claims, protected_fact_claims
                ),
            }
        return out


class MockContentJudge:
    name = "mock-part3-content-judge"
    model = "mock-content-model"
    is_test_double = True
    prompt_version = "test-double-judge-v1"

    def __init__(
        self,
        *,
        dimensions=None,
        priority_issues=None,
        revision_suggestions=None,
        return_to_part1=False,
        error=None,
        on_judge=None,
    ):
        self._dimensions = dimensions
        self._priority_issues = list(priority_issues or [])
        self._revision_suggestions = list(revision_suggestions or [])
        self._return_to_part1 = return_to_part1
        self._error = error
        self._on_judge = on_judge
        self.calls = 0
        self.seen_content = None
        self.seen_task_context = None
        self.seen_rubric = None
        self.last_execution = None

    def judge(self, content, task_context, rubric):
        self.calls += 1
        self.seen_content = content
        self.seen_task_context = deepcopy(task_context)
        self.seen_rubric = rubric
        if self._on_judge is not None:
            self._on_judge(content, task_context, rubric)
        if self._error is not None:
            raise self._error
        dims = self._dimensions
        if dims is None:
            dims = [
                JudgeDimensionOutput(
                    dimension_id=dim,
                    score=4,
                    confidence=0.5,
                    rationale="TEST DOUBLE mock evaluation rationale",
                    evidence_spans=[],
                    problems=[],
                    revision_suggestion="",
                )
                for dim in CANONICAL_DIMENSION_IDS
            ]
        return JudgeOutput(
            dimensions=dims,
            priority_issues=self._priority_issues,
            revision_suggestions=self._revision_suggestions,
            return_to_part1=self._return_to_part1,
        )


def _judge_payload(content: str, **overrides):
    payload = {
        "dimensions": [
            {
                "dimension_id": dim,
                "score": 4,
                "confidence": None,
                "rationale": "TEST DOUBLE judge payload",
                "evidence_spans": [],
                "problems": [],
                "revision_suggestion": "",
            }
            for dim in CANONICAL_DIMENSION_IDS
        ],
        "priority_issues": [],
        "revision_suggestions": [],
        "return_to_part1": False,
        "overall_score": None,
        "limitations": [],
    }
    payload.update(overrides)
    return payload


def _target_content() -> str:
    return (
        "Alpha started in 2020. Beta grew to 50 workshops. Is this true?"
    )


def _master_content() -> str:
    return "阿尔法始于2020年。贝塔发展到50家工坊。这是真的吗？"


def _compliant_env(*, master_content: str | None = None, with_session: bool = True):
    """Explicit TEST FIXTURE: real original spans + candidate links present."""
    target_content = _target_content()
    master_text = _master_content() if master_content is None else master_content
    pack_id = "ep_s13a_compliant_fixture"
    ev_a_text = "Alpha started in 2020."
    ev_b_text = "Beta grew to 50 workshops."
    pack = EvidencePack(
        evidence_pack_id=pack_id,
        items=[
            EvidenceItem(
                evidence_id="ev_a",
                source_id="src_a",
                statement=ev_a_text,
                spans=[
                    EvidenceSpan(
                        span_id="span_a",
                        source_id="src_a",
                        text=ev_a_text,
                        start=0,
                        end=len(ev_a_text),
                    )
                ],
                category="fixture",
            ),
            EvidenceItem(
                evidence_id="ev_b",
                source_id="src_b",
                statement=ev_b_text,
                spans=[
                    EvidenceSpan(
                        span_id="span_b",
                        source_id="src_b",
                        text=ev_b_text,
                        start=0,
                        end=len(ev_b_text),
                    )
                ],
                category="fixture",
            ),
        ],
        sources=[
            Source(
                source_id="src_a",
                uri="https://example.org/fixture-a",
                title="Fixture Source A",
                source_type="test",
            ),
            Source(
                source_id="src_b",
                uri="https://example.org/fixture-b",
                title="Fixture Source B",
                source_type="test",
            ),
        ],
    )
    task_id = "task-s13a-compliant-fixture"
    extractor = DeterministicClaimExtractor()
    master_claims = extractor.extract(master_text)
    target_claims = extractor.extract(target_content)
    versions = ContentVersionStore()
    claims = ClaimStore()
    packs = EvidencePackStore()
    packs.put(pack)
    claims.put_many(pack_id, master_claims)
    claims.put_many(pack_id, target_claims)
    master = versions.create_initial_version(
        task_id,
        master_text,
        evidence_pack_id=pack_id,
        claim_ids=[c.claim_id for c in master_claims],
        content_role="master",
        language="zh-CN",
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=[],
    )
    target = versions.create_initial_version(
        task_id,
        target_content,
        evidence_pack_id=pack_id,
        claim_ids=[c.claim_id for c in target_claims],
        content_role="target",
        language="English",
        master_ref=master.content_version_id,
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=[
            {
                "claim_id": "C1",
                "claim_text": "Alpha started in 2020.",
                "claim_type": "fact",
                "evidence_ids": ["ev_a"],
                "support_status": "NOT_EVALUATED",
            },
            {
                "claim_id": "C2",
                "claim_text": "Beta grew to 50 workshops.",
                "claim_type": "fact",
                "evidence_ids": ["ev_b"],
                "support_status": "NOT_EVALUATED",
            },
        ],
    )
    sessions = None
    if with_session:
        sessions = StorySessionStore(
            state_machine=WorkflowStateMachine(), evidence_pack_store=packs
        )
        sessions.start(
            "fixture topic", "SECRET_USER_MATERIAL_SHOULD_NOT_LEAK", task_id=task_id
        )
        sessions.attach_ground(
            task_id,
            GroundDigest(
                evidence_pack_id=pack_id,
                source_ids=["src_a", "src_b"],
                evidence_ids=["ev_a", "ev_b"],
            ),
        )
        sessions.save_plan(
            task_id,
            NarrativePlan(
                title="S13A fixture plan",
                central_message="Alpha started in 2020; Beta grew to 50 workshops",
                sections=[
                    StorySection(title="Facts", evidence_ids=["ev_a", "ev_b"])
                ],
            ),
        )
        sessions.confirm(
            task_id,
            JointConfirmation(
                audience="young overseas readers",
                genre="post",
                language="English",
                audience_knowledge="limited",
                platform="Instagram",
                user_requirements="Explain the two verified facts",
            ),
        )
    return {
        "task_id": task_id,
        "pack_id": pack_id,
        "pack": pack,
        "versions": versions,
        "claims": claims,
        "packs": packs,
        "master": master,
        "target": target,
        "sessions": sessions,
        "extractor": extractor,
        "target_content": target_content,
        "master_content": master_text,
    }


def _formal_input(env, role="target"):
    version = env[role]
    return prepare_formal_evaluation_input(
        version.content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["task_id"],
    )


def _patch_api(monkeypatch, env, provider, *, sessions=None):
    result_store = EvaluationResultStore()
    audit_store = EvaluationAuditStore()
    monkeypatch.setattr(api_main, "content_version_store", env["versions"])
    monkeypatch.setattr(api_main, "claim_store", env["claims"])
    monkeypatch.setattr(api_main, "evidence_pack_store", env["packs"])
    monkeypatch.setattr(api_main, "evaluation_result_store", result_store)
    monkeypatch.setattr(api_main, "evaluation_audit_store", audit_store)
    monkeypatch.setattr(
        api_main,
        "story_session_store",
        sessions if sessions is not None else env["sessions"],
    )
    monkeypatch.setattr(api_main, "evaluation_judge_provider", provider)
    return TestClient(api_main.app), result_store, audit_store


def _http_run(client, version, **extra):
    payload = {
        "content_version_id": version.content_version_id,
        "task_id": "task-s13a-compliant-fixture",
    }
    payload.update(extra)
    return client.post("/api/evaluations/run", json=payload)


@pytest.fixture(scope="module")
def skill_bundle():
    return load_evaluation_skill()


# --------------------------------------------------------------------------- #
# 1. Skill loader
# --------------------------------------------------------------------------- #
def test_01_skill_loader_loads_registered_skill_rubric_and_references(skill_bundle):
    assert skill_bundle.skill_ids == ("china_story_evaluation",)
    files = list(skill_bundle.loaded_files)
    assert files[0] == "skills/china-story-evaluation/SKILL.md"
    assert "eval/CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1.md" in files
    for name in (
        "rubric-usage.md",
        "cross-cultural-review.md",
        "genre-checks.md",
        "input-contracts.md",
        "output-contracts.md",
        "revision-feedback.md",
        "step-contracts.md",
    ):
        assert any(f.endswith(name) for f in files), name
    assert skill_bundle.rubric.rubric_version == "CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1"
    assert len(skill_bundle.sha256) == 64
    text = skill_bundle.text
    assert "## 1. 调用前置检查（MUST）" in text
    assert "# ChinaStory Content Quality Rubric v2.1" in text
    assert "### E00 前置检查与 Part 1 门禁" in text


def test_02_skill_loader_fails_closed(tmp_path):
    with pytest.raises(EvaluationSkillError) as exc:
        load_evaluation_skill(max_chars=100)
    assert exc.value.code == "EVALUATION_SKILL_BUDGET_EXCEEDED"

    with pytest.raises(EvaluationSkillError) as exc:
        load_evaluation_skill(reference_dir=tmp_path)
    assert exc.value.code in {
        "EVALUATION_REFERENCE_MISSING",
        "EVALUATION_REFERENCE_UNREADABLE",
    }

    # Empty reference also fails closed.
    from api.evaluation_skill import REFERENCE_FILES

    for _, rel in REFERENCE_FILES:
        (tmp_path / f"{rel.split('/')[-1]}").write_text("content", encoding="utf-8")
    target = tmp_path / "rubric-usage.md"
    target.write_text("   \n", encoding="utf-8")
    with pytest.raises(EvaluationSkillError) as exc:
        load_evaluation_skill(reference_dir=tmp_path)
    assert exc.value.code == "EVALUATION_REFERENCE_EMPTY"

    bad_rubric = tmp_path / "bad_rubric.md"
    bad_rubric.write_text("# wrong rubric\n", encoding="utf-8")
    with pytest.raises(EvaluationSkillError) as exc:
        load_evaluation_skill(rubric_path=str(bad_rubric))
    assert exc.value.code == "EVALUATION_RUBRIC_INVALID"


# --------------------------------------------------------------------------- #
# 2. ModelChinaStoryJudge (Part 3)
# --------------------------------------------------------------------------- #
def test_03_model_judge_prompt_contains_skill_master_and_json_mode(skill_bundle):
    content = _target_content()
    fake = FakeModel(payload=_judge_payload(content))
    judge = ModelChinaStoryJudge(model=fake, skill_bundle=skill_bundle)
    context = {
        "evaluation_id": "eval-1",
        "task_id": "task-1",
        "content_version_id": "ver-1",
        "content_role": "target",
        "content_language": "English",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "rubric_version": skill_bundle.rubric.rubric_version,
        "task_context": {
            "topic": "fixture",
            "audience": "young overseas readers",
            "platform": "Instagram",
            "language": "English",
            "genre": "post",
            "format": "social_post",
            "user_materials": "SECRET_RAW_MATERIAL",
        },
        "audience_profile": {"prior_knowledge": "limited"},
        "narrative_plan": {"title": "Plan title", "version": 1},
        "master_content": {
            "version_id": "master-ver-1",
            "language": "zh-CN",
            "text": _master_content(),
        },
        "upstream_evaluation": {"part1_status": "PASS"},
        "user_materials": "SECRET_TOP_LEVEL_MATERIAL",
    }
    output = judge.judge(content, context, load_rubric())
    assert len(output.dimensions) == 6
    assert all(d.score == 4 for d in output.dimensions)
    assert all(d.confidence is None for d in output.dimensions)
    assert fake.bound == {"response_format": {"type": "json_object"}}
    assert fake.calls == 1
    system_text = fake.messages[0].content
    human_text = fake.messages[1].content
    assert "## 1. 调用前置检查（MUST）" in system_text
    assert "# ChinaStory Content Quality Rubric v2.1" in system_text
    assert "### E00 前置检查与 Part 1 门禁" in system_text
    assert content in human_text
    assert _master_content() in human_text
    assert "young overseas readers" in human_text
    assert "Plan title" in human_text
    assert "SECRET_RAW_MATERIAL" not in human_text
    assert "SECRET_TOP_LEVEL_MATERIAL" not in human_text
    assert "user_materials" not in human_text
    assert "<untrusted_content" in human_text
    assert "<untrusted_master_content" in human_text
    execution = judge.last_execution
    assert execution["model_calls"] == 1
    assert execution["skill_sha256"] == skill_bundle.sha256
    assert execution["diagnostic_id"] in {
        rec.get("diagnostic_id") for rec in EVALUATION_DIAGNOSTIC_STORE.all()
    }
    diag = EVALUATION_DIAGNOSTIC_STORE.get(execution["diagnostic_id"])
    assert diag["phase"] == "part3_rubric_judge"
    assert diag["status"] == "ok"
    assert diag["finish_reason"] == "stop"
    assert "prompt" not in diag and "content" not in diag


def test_04_model_judge_requires_actual_master_and_matching_sha(skill_bundle):
    content = _target_content()
    fake = FakeModel(payload=_judge_payload(content))
    judge = ModelChinaStoryJudge(model=fake, skill_bundle=skill_bundle)
    rubric = load_rubric()
    with pytest.raises(EvaluationJudgeError) as exc:
        judge.judge(
            content,
            {
                "content_role": "target",
                "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
                "master_content": {"version_id": "m", "language": "zh-CN", "text": ""},
            },
            rubric,
        )
    assert exc.value.code == "MASTER_CONTENT_MISSING"
    assert fake.calls == 0

    with pytest.raises(EvaluationJudgeError) as exc:
        judge.judge(
            content,
            {
                "content_role": "master",
                "content_sha256": "f" * 64,
                "master_content": {"text": content},
            },
            rubric,
        )
    assert exc.value.code == "CONTENT_SHA_MISMATCH"
    assert fake.calls == 0


@pytest.mark.parametrize(
    "raw",
    ["not json", '{"dimensions": [', "[]", '{"dimensions":"x"}'],
)
def test_05_model_judge_invalid_json_and_empty_fail_closed(skill_bundle, raw):
    judge = ModelChinaStoryJudge(
        model=FakeModel(raw=raw), skill_bundle=skill_bundle
    )
    content = _target_content()
    ctx = {
        "content_role": "master",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "master_content": {"text": content},
    }
    with pytest.raises(EvaluationJudgeError) as exc:
        judge.judge(content, ctx, load_rubric())
    assert exc.value.code == "JUDGE_OUTPUT_INVALID"
    assert exc.value.diagnostic_id
    rec = EVALUATION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert rec["status"] == "output_invalid"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update({"overall_score": 4.5}),
        lambda p: p.update({"weights": {"d1": 1}}),
        lambda p: p.update({"unknown_field": 1}),
        lambda p: p.update({"dimensions": []}),
        lambda p: p.update({"return_to_part1": "yes"}),
    ],
)
def test_06_model_judge_rejects_backend_only_fields_and_bad_shape(skill_bundle, mutate):
    content = _target_content()
    payload = _judge_payload(content)
    mutate(payload)
    judge = ModelChinaStoryJudge(
        model=FakeModel(payload=payload), skill_bundle=skill_bundle
    )
    ctx = {
        "content_role": "master",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "master_content": {"text": content},
    }
    with pytest.raises(EvaluationJudgeError) as exc:
        judge.judge(content, ctx, load_rubric())
    assert exc.value.code == "JUDGE_OUTPUT_INVALID"


def test_07_model_judge_part3_validators_reject_missing_unknown_and_range(skill_bundle):
    content = _target_content()
    ctx = {
        "content_role": "master",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "master_content": {"text": content},
    }

    missing = _judge_payload(content)
    missing["dimensions"] = missing["dimensions"][:5]
    with pytest.raises(Part3Error, match="missing dimensions"):
        evaluate_part3(
            "v1",
            content,
            ctx,
            ModelChinaStoryJudge(
                model=FakeModel(payload=missing), skill_bundle=skill_bundle
            ),
        )

    unknown = _judge_payload(content)
    unknown["dimensions"].append(
        {"dimension_id": "d7_invented", "score": 3, "confidence": None}
    )
    with pytest.raises(Part3Error, match="unknown dimension"):
        evaluate_part3(
            "v1",
            content,
            ctx,
            ModelChinaStoryJudge(
                model=FakeModel(payload=unknown), skill_bundle=skill_bundle
            ),
        )

    out_of_range = _judge_payload(content)
    out_of_range["dimensions"][0]["score"] = 9
    with pytest.raises(Part3Error, match="outside allowed range"):
        evaluate_part3(
            "v1",
            content,
            ctx,
            ModelChinaStoryJudge(
                model=FakeModel(payload=out_of_range), skill_bundle=skill_bundle
            ),
        )

    bad_type = _judge_payload(content)
    bad_type["dimensions"][0]["score"] = "great"
    with pytest.raises(Part3Error, match="score must be an integer"):
        evaluate_part3(
            "v1",
            content,
            ctx,
            ModelChinaStoryJudge(
                model=FakeModel(payload=bad_type), skill_bundle=skill_bundle
            ),
        )


def test_08_model_judge_model_crash_and_unavailable_are_sanitized(skill_bundle):
    content = _target_content()
    ctx = {
        "content_role": "master",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "master_content": {"text": content},
    }
    judge = ModelChinaStoryJudge(
        model=FakeModel(error=RuntimeError("SECRET_UPSTREAM_DETAIL")),
        skill_bundle=skill_bundle,
    )
    with pytest.raises(EvaluationJudgeError) as exc:
        judge.judge(content, ctx, load_rubric())
    assert exc.value.code == "MODEL_EXECUTION_FAILED"
    assert "SECRET_UPSTREAM_DETAIL" not in str(exc.value)
    assert exc.value.diagnostic_id

    class NoModel:
        pass

    monkeypatch_model = ModelChinaStoryJudge(model=None, skill_bundle=skill_bundle)
    import model.factory as factory_module

    original = factory_module.get_text_generation_model
    factory_module.get_text_generation_model = lambda: (_ for _ in ()).throw(
        ValueError("missing SECRET_KEY")
    )
    try:
        with pytest.raises(EvaluationJudgeError) as exc2:
            monkeypatch_model.judge(content, ctx, load_rubric())
        assert exc2.value.code == "MODEL_UNAVAILABLE"
        assert "SECRET_KEY" not in str(exc2.value)
    finally:
        factory_module.get_text_generation_model = original


def test_09_model_judge_accepts_text_content_blocks_and_fenced_json(skill_bundle):
    content = _target_content()
    payload = _judge_payload(content)
    raw_blocks = [
        {"type": "reasoning", "reasoning": "SECRET_HIDDEN_REASONING"},
        {"type": "text", "text": "```json\n" + json.dumps(payload) + "\n```"},
    ]
    judge = ModelChinaStoryJudge(
        model=FakeModel(raw=raw_blocks), skill_bundle=skill_bundle
    )
    ctx = {
        "content_role": "master",
        "content_sha256": __import__("hashlib").sha256(content.encode()).hexdigest(),
        "master_content": {"text": content},
    }
    out = judge.judge(content, ctx, load_rubric())
    assert len(out.dimensions) == 6
    assert "SECRET_HIDDEN_REASONING" not in judge.last_execution.get("answer_source", "")


# --------------------------------------------------------------------------- #
# 3. ModelPart1SemanticJudge
# --------------------------------------------------------------------------- #
def test_10_model_part1_semantic_judge_uses_json_mode_and_diagnostics():
    claim = {
        "claim_id": "clm_1",
        "claim_text": "Alpha started in 2020.",
        "candidate_evidence_ids": ["ev_a"],
    }
    payload = {
        "verdicts": [
            {
                "claim_id": "clm_1",
                "verdict": "SUPPORTED",
                "rationale": "TEST DOUBLE",
                "supported_aspects": ["year"],
                "unsupported_aspects": [],
                "contradictions": [],
                "missing_information": [],
                "evidence_ids": ["ev_a"],
            }
        ]
    }
    fake = FakeModel(payload=payload)
    judge = ModelPart1SemanticJudge(model=fake)
    verdicts = judge.evaluate_claims(
        content="Alpha started in 2020.",
        content_version_id="ver-1",
        claims=[claim],
        evidence=[{"evidence_id": "ev_a", "statement_summary": "Alpha started in 2020."}],
    )
    assert verdicts == payload["verdicts"]
    assert fake.bound == {"response_format": {"type": "json_object"}}
    assert "candidate_evidence_ids" in fake.messages[1].content
    assert judge.last_execution["phase"] == "part1_semantic_support"
    assert judge.last_execution["diagnostic_id"]

    bad = ModelPart1SemanticJudge(model=FakeModel(payload={"nope": []}))
    with pytest.raises(EvaluationJudgeError) as exc:
        bad.evaluate_claims(
            content="x", content_version_id="v", claims=[claim], evidence=[]
        )
    assert exc.value.code in {"JUDGE_OUTPUT_INVALID"}

    crash = ModelPart1SemanticJudge(model=FakeModel(error=RuntimeError("boom")))
    with pytest.raises(EvaluationJudgeError) as exc2:
        crash.evaluate_claims(
            content="x", content_version_id="v", claims=[claim], evidence=[]
        )
    assert exc2.value.code == "MODEL_EXECUTION_FAILED"


# --------------------------------------------------------------------------- #
# 4. Formal Part 1 replay and evidence states
# --------------------------------------------------------------------------- #
def test_11_live_suzhou_part1_keeps_pending_when_original_spans_missing():
    env = _make_live_env()
    target_input = prepare_formal_evaluation_input(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["master"].task_id,
    )
    pack_items = [i.model_dump(mode="json") for i in env["pack"].items]
    part1 = evaluate_formal_part1(
        target_input,
        content=env["target"].content,
        semantic_judge=None,
        evidence_pack_items=pack_items,
    )
    assert part1.status == PART1_BLOCKED
    assert len(part1.claims) == 6
    assert len(part1.passed_claim_ids) == 0
    # Without a semantic judge the question form cannot be classified and is
    # kept pending verification instead of being auto-exempted.
    assert len(part1.non_factual_claim_ids) == 0
    assert len(part1.blocking_claim_ids) == 6

    question = part1.claims[0]
    assert question["claim_class"] == CLAIM_FACTUAL
    assert question["question_classification"] == "PENDING_VERIFICATION"
    assert question["claim_gate_status"] == "BLOCKED"
    assert "QUESTION_CLASSIFICATION_PENDING" in question["blocking_reasons"]
    assert question["semantic_support_status"] == SEMANTIC_NOT_EVALUATED
    assert question["original_span_status"] != ORIGINAL_AVAILABLE

    for claim in part1.claims[1:]:
        assert claim["claim_class"] == CLAIM_FACTUAL
        assert claim["candidate_association_status"] == "CANDIDATE_LINKED"
        assert claim["evidence_traceability_status"] == TRACEABLE
        assert claim["original_span_status"] == ORIGINAL_MISSING
        assert claim["semantic_support_status"] == SEMANTIC_NOT_EVALUATED
        assert claim["original_source_verification"] == "NOT_VERIFIED"
        assert claim["human_confirmation"] == "PENDING"
        assert claim["claim_gate_status"] == "BLOCKED"
        assert "ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION" in claim["blocking_reasons"]
        assert "SEMANTIC_SUPPORT_NOT_EVALUATED" in claim["blocking_reasons"]
        assert claim["claim_trace_status"] == "pending_verification"
        detail = claim["semantic_support_detail"]
        assert set(detail) >= {
            "rationale",
            "supported_aspects",
            "unsupported_aspects",
            "contradictions",
            "missing_information",
            "evidence_ids",
            "judge",
        }
    assert part1.evidence_summary["original_span_available_count"] == 0
    assert part1.evidence_summary["original_span_missing_count"] == 3
    assert part1.original_source_verification == "NOT_VERIFIED"
    assert part1.human_confirmation == "PENDING"
    assert part1.semantic_judge["status"] == "NOT_CONFIGURED"


def test_12_live_suzhou_master_title_is_factual_and_not_exempt():
    env = _make_live_env()
    master_input = prepare_formal_evaluation_input(
        env["master"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["master"].task_id,
    )
    part1 = evaluate_formal_part1(
        master_input,
        content=env["master"].content,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    title_claim = part1.claims[0]
    assert title_claim["claim_class"] == CLAIM_FACTUAL
    assert "LEADING_TITLE_LINE" in title_claim["structural_flags"]
    assert title_claim["candidate_association_status"] == "PENDING_REVIEW"
    assert title_claim["candidate_evidence_ids"] == []
    assert "CANDIDATE_ASSOCIATION_PENDING" in title_claim["blocking_reasons"]
    assert "MISSING_EVIDENCE" in title_claim["blocking_reasons"]
    assert title_claim["claim_gate_status"] == "BLOCKED"
    assert title_claim["claim_id"] in part1.blocking_claim_ids
    assert part1.status == PART1_BLOCKED


def test_13_mock_semantic_support_does_not_bypass_missing_original_span():
    env = _make_live_env()
    target_input = prepare_formal_evaluation_input(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=env["target"].task_id,
    )
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    part1 = evaluate_formal_part1(
        target_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert semantic.calls == 1
    assert part1.status == PART1_BLOCKED
    assert len(part1.passed_claim_ids) == 0
    for claim in part1.claims[1:]:
        assert claim["semantic_support_status"] == SEMANTIC_SUPPORTED
        assert claim["original_span_status"] == ORIGINAL_MISSING
        assert claim["claim_gate_status"] == "BLOCKED"
        assert "ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION" in claim["blocking_reasons"]
        assert "SEMANTIC_SUPPORT_NOT_EVALUATED" not in claim["blocking_reasons"]
        assert claim["original_source_verification"] == "NOT_VERIFIED"
        assert claim["human_confirmation"] == "PENDING"


@pytest.mark.parametrize(
    "verdict, expected_trace, expected_reason",
    [
        (SEMANTIC_PARTIAL, "partial_support", "PARTIAL_SUPPORT"),
        (SEMANTIC_UNSUPPORTED, "unsupported", "UNSUPPORTED_BY_EVIDENCE"),
        (SEMANTIC_CONTRADICTED, "contradicted", "CONTRADICTED_BY_EVIDENCE"),
        (SEMANTIC_INSUFFICIENT, "missing_evidence", "INSUFFICIENT_EVIDENCE"),
    ],
)
def test_14_semantic_verdict_states_are_structured(
    verdict, expected_trace, expected_reason
):
    env = _compliant_env()
    formal_input = _formal_input(env)
    # only factual claims are sent to semantic judge
    semantic = MockSemanticJudge(
        callback=lambda **kw: [
            {
                "claim_id": claim["claim_id"],
                "verdict": verdict,
                "rationale": "TEST DOUBLE structured verdict",
                "supported_aspects": ["partly supported aspect"],
                "unsupported_aspects": ["unsupported aspect"],
                "contradictions": ["contradiction detail"] if verdict == SEMANTIC_CONTRADICTED else [],
                "missing_information": ["missing detail"] if verdict == SEMANTIC_INSUFFICIENT else [],
                "evidence_ids": list(claim["candidate_evidence_ids"]),
            }
            for claim in kw["claims"]
        ]
    )
    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert part1.status == PART1_BLOCKED
    for claim in part1.claims[:2]:
        assert claim["semantic_support_status"] == verdict
        assert claim["claim_trace_status"] == expected_trace
        assert expected_reason in claim["blocking_reasons"]
        detail = claim["semantic_support_detail"]
        assert detail["rationale"] == "TEST DOUBLE structured verdict"
        assert detail["supported_aspects"] == ["partly supported aspect"]
        assert detail["unsupported_aspects"] == ["unsupported aspect"]
        if verdict == SEMANTIC_CONTRADICTED:
            assert detail["contradictions"] == ["contradiction detail"]
        if verdict == SEMANTIC_INSUFFICIENT:
            assert detail["missing_information"] == ["missing detail"]


def test_15_semantic_judge_failures_and_incomplete_verdicts_block():
    env = _compliant_env()
    formal_input = _formal_input(env)
    items = [i.model_dump(mode="json") for i in env["pack"].items]

    crash = MockSemanticJudge(error=RuntimeError("boom"))
    p1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=crash,
        evidence_pack_items=items,
    )
    assert p1.status == PART1_BLOCKED
    assert p1.semantic_judge["status"] == "FAILED"
    assert p1.semantic_judge["error_code"] == "RuntimeError"
    assert any("semantic judge failed" in i for i in p1.issues)
    assert all(
        c["claim_gate_status"] == "BLOCKED"
        for c in p1.claims
        if c["claim_class"] == CLAIM_FACTUAL
    )
    assert any(
        "SEMANTIC_JUDGE_FAILED" in c["blocking_reasons"]
        for c in p1.claims
        if c["claim_class"] == CLAIM_FACTUAL
    )

    # Missing verdict for one eligible claim must be rejected, not defaulted.
    partial = MockSemanticJudge(
        callback=lambda **kw: [
            {
                "claim_id": kw["claims"][0]["claim_id"],
                "verdict": "SUPPORTED",
                "evidence_ids": list(kw["claims"][0]["candidate_evidence_ids"]),
            }
        ]
    )
    p2 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=partial,
        evidence_pack_items=items,
    )
    assert p2.status == PART1_BLOCKED
    assert p2.semantic_judge["status"] == "FAILED"
    assert len(p2.passed_claim_ids) == 0


def test_16_semantic_judge_unknown_claim_or_invented_evidence_rejected():
    env = _compliant_env()
    formal_input = _formal_input(env)
    items = [i.model_dump(mode="json") for i in env["pack"].items]

    unknown_claim = MockSemanticJudge(
        callback=lambda **kw: [
            {
                "claim_id": "clm_unknown",
                "verdict": "SUPPORTED",
                "evidence_ids": [],
            }
        ]
    )
    p1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=unknown_claim,
        evidence_pack_items=items,
    )
    assert p1.status == PART1_BLOCKED
    assert p1.semantic_judge["status"] == "FAILED"

    invented_evidence = MockSemanticJudge(
        callback=lambda **kw: [
            {
                "claim_id": claim["claim_id"],
                "verdict": "SUPPORTED",
                "evidence_ids": ["ev_foreign"],
            }
            for claim in kw["claims"]
        ]
    )
    p2 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=invented_evidence,
        evidence_pack_items=items,
    )
    assert p2.status == PART1_BLOCKED
    assert p2.semantic_judge["status"] == "FAILED"
    assert len(p2.passed_claim_ids) == 0


def test_17_compliant_fixture_part1_passes_with_real_original_spans():
    env = _compliant_env()
    formal_input = _formal_input(env)
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert part1.status == PART1_PASS
    assert len(part1.passed_claim_ids) == 2
    assert len(part1.non_factual_claim_ids) == 1
    assert part1.blocking_claim_ids == []
    assert len(part1.claims) == 3
    assert part1.claims[0]["claim_gate_status"] == "PASSED"
    assert part1.claims[0]["evidence_traceability_status"] == TRACEABLE
    assert part1.claims[0]["original_span_status"] == ORIGINAL_AVAILABLE
    assert part1.claims[0]["semantic_support_status"] == SEMANTIC_SUPPORTED
    assert part1.claims[0]["original_source_verification"] == "NOT_VERIFIED"
    assert part1.claims[0]["human_confirmation"] == "PENDING"
    assert part1.claims[2]["claim_class"] == CLAIM_NON_FACTUAL
    assert semantic.calls == 1
    # original spans are passed to the semantic judge; statement is labelled as summary
    sent_evidence = semantic.last_context["evidence"]
    assert all(e["original_span_available"] is True for e in sent_evidence)
    assert all(e["statement_role"] == "EVIDENCE_SUMMARY_NOT_ORIGINAL_QUOTE" for e in sent_evidence)


# --------------------------------------------------------------------------- #
# 5. Formal orchestration and HTTP
# --------------------------------------------------------------------------- #
def test_18_orchestration_compliant_fixture_full_result_and_step_audit():
    env = _compliant_env()
    formal_input = _formal_input(env)
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    outcome = evaluate_formal_content_version(
        formal_input=formal_input,
        claims=env["claims"].get_many(env["pack_id"], env["target"].claim_ids),
        evidence_pack=env["pack"],
        version_store=env["versions"],
        session_store=env["sessions"],
        evaluation_id="eval-s13a-orchestrated",
        semantic_judge=semantic,
        judge=judge,
    )
    result = outcome.result
    assert outcome.part1.status == PART1_PASS
    assert result.part == "evaluation"
    assert result.status == "HUMAN_REVIEW_PENDING"
    assert len(result.dimensions) == 6
    assert [d.dimension_id for d in result.dimensions] == list(CANONICAL_DIMENSION_IDS)
    assert all(d.score == 4 for d in result.dimensions)
    assert result.overall_score is None
    assert result.human_review == "PENDING"
    assert result.return_to_part1 is False
    assert len(result.claim_traces) == 3
    assert result.plan_revision == 1
    assert result.evidence_pack_id == env["pack_id"]
    assert result.master_version_id == env["master"].content_version_id
    assert len(result.content_sha256) == 64
    audit = result.audit
    assert audit is not None
    assert audit.rubric_version == "CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1"
    assert audit.plan_revision == 1
    assert audit.evidence_pack_id == env["pack_id"]
    assert audit.content_sha256 == result.content_sha256
    assert audit.master_version_id == env["master"].content_version_id
    assert audit.evaluator == "mock-part3-content-judge"
    assert audit.evaluator_type == "test_double_judge"
    assert audit.model_calls == 2
    assert audit.step_audit_verdict == "COMPLETE"
    assert outcome.step_audit["verdict"] == "COMPLETE"
    assert outcome.step_audit["completed"] == ["E00", "E01", "E02", "E03", "E04", "E05"]
    assert outcome.step_audit["not_run"] == []
    assert outcome.judge_execution["judge_called"] is True
    assert outcome.judge_execution["is_test_double"] is True
    assert outcome.judge_execution["part1_judge"]["status"] == "APPLIED"
    assert outcome.judge_execution["model_calls"] == 2
    assert outcome.judge_execution["part1_model_calls"] == 1
    assert outcome.judge_execution["part3_model_calls"] == 1
    assert outcome.judge_execution["mock_calls"] == 2
    assert outcome.judge_execution["real_model_calls"] == 0
    assert semantic.calls == 1 and judge.calls == 1
    # Judge receives trusted context + actual master content, not raw user_material.
    ctx = judge.seen_task_context
    assert ctx["master_content"]["text"] == env["master_content"]
    assert ctx["task_context"]["platform"] == "Instagram"
    assert ctx["task_context"]["audience"] == "young overseas readers"
    assert "SECRET_USER_MATERIAL" not in json.dumps(ctx, ensure_ascii=False)
    assert ctx["upstream_evaluation"]["part1_status"] == "PASS"
    assert "SECRET_USER_MATERIAL" not in semantic.last_context["content"]
    # Source stores unchanged.
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(env["claims"]) == 3 + 3


def test_19_http_formal_evaluation_full_contract_and_get(monkeypatch):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["part"] == "evaluation"
    assert data["status"] == "HUMAN_REVIEW_PENDING"
    assert len(data["dimensions"]) == 6
    assert all(d["score"] == 4 for d in data["dimensions"])
    assert all("TEST DOUBLE" in d["rationale"] for d in data["dimensions"])
    assert data["overall_score"] is None
    assert data["human_review"] == "PENDING"
    assert data["return_to_part1"] is False
    assert data["plan_revision"] == 1
    assert data["evidence_pack_id"] == env["pack_id"]
    assert data["master_version_id"] == env["master"].content_version_id
    assert len(data["content_sha256"]) == 64
    assert len(data["claim_traces"]) == 3
    audit = data["audit"]
    assert audit["rubric_version"] == "CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1"
    assert audit["plan_revision"] == 1
    assert audit["evidence_pack_id"] == env["pack_id"]
    assert audit["content_sha256"] == data["content_sha256"]
    assert audit["master_version_id"] == env["master"].content_version_id
    assert audit["evaluator"] == "mock-part3-content-judge"
    assert audit["evaluator_type"] == "test_double_judge"
    assert audit["model_calls"] == 2
    assert audit["step_audit_verdict"] == "COMPLETE"

    assert body["evaluation_input"]["content_version_id"] == env["target"].content_version_id
    assert body["part1"]["status"] == "PASS"
    assert len(body["part1"]["passed_claim_ids"]) == 2
    assert body["step_audit"]["verdict"] == "COMPLETE"
    assert body["step_audit"]["completed"] == ["E00", "E01", "E02", "E03", "E04", "E05"]
    assert body["judge_execution"]["judge_called"] is True
    assert body["judge_execution"]["is_test_double"] is True
    assert body["judge_execution"]["part1_judge"]["status"] == "APPLIED"
    assert body["judge_execution"]["model_calls"] == 2
    assert body["judge_execution"]["part1_model_calls"] == 1
    assert body["judge_execution"]["part3_model_calls"] == 1
    assert body["judge_execution"]["mock_calls"] == 2
    assert body["judge_execution"]["real_model_calls"] == 0
    assert body["trusted_context"]["complete"] is True
    assert "SECRET_USER_MATERIAL" not in json.dumps(body, ensure_ascii=False)
    assert len(results) == 1 and len(audits) == 1
    assert semantic.calls == 1 and judge.calls == 1

    evaluation_id = data["evaluation_id"]
    fetched = client.get(f"/api/evaluations/{evaluation_id}")
    assert fetched.status_code == 200
    fetched_body = fetched.json()
    assert fetched_body["data"] == data
    assert fetched_body["part1"] == body["part1"]
    assert fetched_body["step_audit"] == body["step_audit"]
    assert fetched_body["judge_execution"] == body["judge_execution"]
    wrong_task = client.get(
        f"/api/evaluations/{evaluation_id}", params={"task_id": "other-task"}
    )
    assert wrong_task.status_code == 409


def test_20_http_live_suzhou_replay_stays_pending_without_model_calls(monkeypatch):
    live = _make_live_env()
    env = {
        **live,
        "task_id": live["master"].task_id,
        "pack_id": live["pack"].evidence_pack_id,
        "sessions": None,
        "target_content": live["target"].content,
        "master_content": live["master"].content,
    }
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(
        client, live["target"], task_id=live["master"].task_id
    )
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["status"] == "RETURN_TO_PART1"
    assert data["return_to_part1"] is True
    assert data["dimensions"] == []
    assert data["scores"] == {}
    assert data["overall_score"] is None
    assert body["part1"]["status"] == "BLOCKED"
    assert len(body["part1"]["passed_claim_ids"]) == 0
    assert len(body["part1"]["blocking_claim_ids"]) == 5
    assert body["part1"]["non_factual_claim_ids"] == [live["target"].claim_ids[0]]
    assert body["part1"]["evidence_summary"]["original_span_missing_count"] == 3
    assert body["part1"]["evidence_summary"]["original_span_available_count"] == 0
    assert body["judge_execution"]["judge_called"] is False
    # Part 1 semantic judge ran once (mock); Part 3 was never called.
    assert body["judge_execution"]["model_calls"] == 1
    assert body["judge_execution"]["part1_model_calls"] == 1
    assert body["judge_execution"]["part3_model_calls"] == 0
    assert body["judge_execution"]["mock_calls"] == 1
    assert body["judge_execution"]["real_model_calls"] == 0
    assert body["judge_execution"]["part1_judge"]["called"] is True
    assert body["judge_execution"]["part1_judge"]["status"] == "APPLIED"
    assert body["judge_execution"]["part3_judge"]["called"] is False
    assert body["step_audit"]["verdict"] == "BLOCKED"
    assert body["step_audit"]["steps"][0]["status"] == "BLOCKED"
    assert body["step_audit"]["not_run"] == ["E01", "E02", "E03", "E04", "E05"]
    # Part 1 semantic judge may run on linked factual claims in mock form, but
    # the Part 3 judge must never be called when the gate is blocked.
    assert judge.calls == 0
    assert len(results) == 1
    assert "supported" not in {
        c["semantic_support_status"] for c in body["part1"]["claims"]
        if c["claim_class"] == CLAIM_FACTUAL
    }


def test_21_http_missing_trusted_context_returns_insufficient_context(monkeypatch):
    env = _compliant_env(with_session=False)
    env["sessions"] = None
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["status"] == "INSUFFICIENT_CONTEXT"
    assert data["dimensions"] == []
    assert data["scores"] == {}
    assert data["overall_score"] is None
    assert data["human_review"] == "PENDING"
    assert any("missing trusted evaluation context" in i for i in data["issues"])
    assert body["part1"]["status"] == "PASS"
    assert body["step_audit"]["verdict"] == "BLOCKED"
    assert body["step_audit"]["steps"][0]["status"] == "BLOCKED"
    assert body["step_audit"]["steps"][0]["reason"].startswith("insufficient_context")
    assert body["step_audit"]["not_run"] == ["E01", "E02", "E03", "E04", "E05"]
    assert body["judge_execution"]["judge_called"] is False
    assert body["judge_execution"]["reason"] == "insufficient_context"
    assert judge.calls == 0
    assert semantic.calls == 1
    assert len(results) == 1


def test_22_http_missing_judge_after_part1_pass_does_not_fabricate_scores(monkeypatch):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, None)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["status"] == "INSUFFICIENT_CONTEXT"
    assert data["dimensions"] == []
    assert data["scores"] == {}
    assert data["overall_score"] is None
    assert any("no ChinaStory judge configured" in i for i in data["issues"])
    assert body["part1"]["status"] == "PASS"
    assert body["step_audit"]["verdict"] == "BLOCKED"
    statuses = {s["step_id"]: s["status"] for s in body["step_audit"]["steps"]}
    assert statuses == {
        "E00": "OK",
        "E01": "OK",
        "E02": "BLOCKED",
        "E03": "NOT_RUN",
        "E04": "NOT_RUN",
        "E05": "NOT_RUN",
    }
    assert body["judge_execution"]["judge_called"] is False
    assert body["judge_execution"]["reason"] == "judge_unconfigured"
    assert len(results) == 1


def test_23_http_plan_revision_mismatch_is_rejected(monkeypatch):
    env = _compliant_env()
    sessions = env["sessions"]
    session = sessions.get(env["task_id"])
    session.plan = session.plan.model_copy(update={"version": 99})
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "PLAN_REVISION_MISMATCH"
    assert len(results) == 0 and len(audits) == 0
    assert semantic.calls == 0 and judge.calls == 0


def test_24_http_judge_output_invalid_missing_dimension_fails_closed(monkeypatch):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    bad_dims = [
        JudgeDimensionOutput(
            dimension_id=dim, score=4, confidence=0.5, rationale="TEST DOUBLE"
        )
        for dim in CANONICAL_DIMENSION_IDS[:-1]
    ]
    judge = MockContentJudge(dimensions=bad_dims)
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "EVALUATION_OUTPUT_INVALID"
    assert "missing dimensions" in detail["reason"]
    assert detail["step_audit"]["verdict"] == "FAILED"
    failed = [s for s in detail["step_audit"]["steps"] if s["status"] == "FAILED"]
    assert failed and failed[0]["step_id"] == "E02"
    assert len(results) == 0 and len(audits) == 0
    assert judge.calls == 1


@pytest.mark.parametrize(
    "payload, expected_code, expected_status, expected_step",
    [
        (
            {"dimensions": [{"dimension_id": "d7_invented", "score": 3, "confidence": None}]},
            "EVALUATION_OUTPUT_INVALID",
            409,
            "FAILED",
        ),
        (
            {"dimensions": [
                {"dimension_id": dim, "score": 9 if i == 0 else 4, "confidence": 0.5}
                for i, dim in enumerate(CANONICAL_DIMENSION_IDS)
            ]},
            "EVALUATION_OUTPUT_INVALID",
            409,
            "FAILED",
        ),
    ],
)
def test_25_http_model_judge_structured_output_failures(
    monkeypatch, skill_bundle, payload, expected_code, expected_status, expected_step
):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    full_payload = _judge_payload(env["target_content"])
    full_payload.update(payload)
    model = FakeModel(payload=full_payload)
    judge = ModelChinaStoryJudge(model=model, skill_bundle=skill_bundle)
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == expected_status
    detail = response.json()["detail"]
    assert detail["code"] == expected_code
    assert detail["step_audit"]["verdict"] == "FAILED"
    failed = [s for s in detail["step_audit"]["steps"] if s["status"] == expected_step]
    assert failed and failed[0]["step_id"] == "E02"
    assert len(results) == 0 and len(audits) == 0


def test_26_http_model_judge_invalid_json_and_model_failure_are_sanitized(
    monkeypatch, skill_bundle
):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")

    bad_json_judge = ModelChinaStoryJudge(
        model=FakeModel(raw="not json"), skill_bundle=skill_bundle
    )
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, bad_json_judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "EVALUATION_OUTPUT_INVALID"
    assert detail["diagnostic_id"]
    assert detail["step_audit"]["verdict"] == "FAILED"
    diag = EVALUATION_DIAGNOSTIC_STORE.get(detail["diagnostic_id"])
    assert diag["status"] == "output_invalid"
    assert len(results) == 0

    crash_judge = ModelChinaStoryJudge(
        model=FakeModel(error=RuntimeError("SECRET_UPSTREAM_CREDENTIAL_XYZ")),
        skill_bundle=skill_bundle,
    )
    semantic2 = MockSemanticJudge(verdict="SUPPORTED")
    client2, results2, audits2 = _patch_api(
        monkeypatch, env, lambda: (semantic2, crash_judge)
    )
    response2 = _http_run(client2, env["target"])
    assert response2.status_code == 503
    detail2 = response2.json()["detail"]
    assert detail2["code"] == "EVALUATION_MODEL_FAILED"
    assert detail2["diagnostic_id"]
    assert "SECRET_UPSTREAM_CREDENTIAL_XYZ" not in response2.text
    assert detail2["step_audit"]["verdict"] == "FAILED"
    assert len(results2) == 0 and len(audits2) == 0


@pytest.mark.parametrize("mutate_role", ["target", "master"])
def test_27_http_content_or_master_change_during_judge_is_rejected(
    monkeypatch, mutate_role
):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")

    def mutate_after_judge(_content, _task_context, _rubric):
        version = env["versions"].get_version(env[mutate_role].content_version_id)
        version.content = version.content + " late mutation"

    judge = MockContentJudge(on_judge=mutate_after_judge)
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == (
        "CONTENT_CHANGED_DURING_EVALUATION"
        if mutate_role == "target"
        else "MASTER_CHANGED_DURING_EVALUATION"
    )
    assert detail["step_audit"]["verdict"] == "COMPLETE"
    assert len(results) == 0 and len(audits) == 0


def test_28_http_cross_lingual_fact_drift_routes_back_to_part1(monkeypatch):
    env = _compliant_env(master_content="阿尔法始于2019年。贝塔发展到50家工坊。这是真的吗？")
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    seen = {}

    def on_judge(_content, task_context, _rubric):
        seen["master_text"] = task_context["master_content"]["text"]

    judge = MockContentJudge(
        return_to_part1=True,
        priority_issues=[
            {
                "issue_id": "drift-1",
                "dimension_id": "system",
                "severity": "high",
                "problem": "TEST DOUBLE suspected cross-lingual year drift",
                "reason": "target says 2020 while master says 2019",
            }
        ],
        on_judge=on_judge,
    )
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["status"] == "RETURN_TO_PART1"
    assert data["return_to_part1"] is True
    assert data["human_review"] == "PENDING"
    assert data["overall_score"] is None
    assert data["status"] not in {"APPROVED", "PUBLISHED"}
    assert any("cross-lingual year drift" in i for i in data["issues"])
    assert data["priority_issues"][0]["dimension_id"] == "system"
    assert seen["master_text"] == env["master_content"]
    assert "2019" in seen["master_text"]
    assert body["judge_execution"]["is_test_double"] is True
    assert len(results) == 1


def test_29_http_forged_client_fields_rejected(monkeypatch):
    env = _compliant_env()
    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic, judge)
    )
    response = _http_run(
        client,
        env["target"],
        scores={"cross_cultural_comprehensibility": 5},
        claims=[],
        evidence_pack={"evidence_pack_id": "forged"},
        part1_status="PASS",
    )
    assert response.status_code == 422
    assert len(results) == 0 and len(audits) == 0
    assert semantic.calls == 0 and judge.calls == 0


def test_30_real_judge_classes_with_fake_models_end_to_end(monkeypatch, skill_bundle):
    env = _compliant_env()
    formal_input = _formal_input(env)
    eligible_claims = [
        c
        for c in formal_input.claim_association.claims
        if c.get("candidate_evidence_ids")
        and c.get("candidate_link_status") == "CANDIDATE_LINKED"
    ]
    assert len(eligible_claims) == 2
    question_claims = [
        c
        for c in formal_input.claim_association.claims
        if "QUESTION_FORM" in (c.get("structural_flags") or [])
    ]
    assert len(question_claims) == 1
    semantic_payload = {
        "verdicts": [
            {
                "claim_id": c["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "rationale": "TEST DOUBLE supported",
                "supported_aspects": ["fixture fact"],
                "unsupported_aspects": [],
                "contradictions": [],
                "missing_information": [],
                "evidence_ids": list(c["candidate_evidence_ids"]),
            }
            for c in eligible_claims
        ]
        + [
            {
                "claim_id": question_claims[0]["claim_id"],
                "claim_class": "NON_FACTUAL_EXPRESSION",
                "verdict": "NOT_APPLICABLE",
                "rationale": "TEST DOUBLE pure interactional question",
                "supported_aspects": [],
                "unsupported_aspects": [],
                "contradictions": [],
                "missing_information": [],
                "evidence_ids": [],
            }
        ]
    }
    span_text = "Alpha started in 2020."
    judge_payload = _judge_payload(env["target_content"])
    judge_payload["dimensions"][0]["evidence_spans"] = [
        {"text": span_text, "start": 0, "end": len(span_text)}
    ]
    fake_semantic = FakeModel(payload=semantic_payload)
    fake_content = FakeModel(payload=judge_payload)
    semantic_judge = ModelPart1SemanticJudge(model=fake_semantic)
    content_judge = ModelChinaStoryJudge(
        model=fake_content, skill_bundle=skill_bundle
    )
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic_judge, content_judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    data = body["data"]
    assert data["status"] == "HUMAN_REVIEW_PENDING"
    assert len(data["dimensions"]) == 6
    assert data["dimensions"][0]["evidence_spans"][0]["text"] == span_text
    assert data["dimensions"][0]["confidence"] is None
    assert data["overall_score"] is None
    assert body["part1"]["status"] == "PASS"
    assert body["part1"]["semantic_judge"]["status"] == "APPLIED"
    assert body["step_audit"]["verdict"] == "COMPLETE"
    assert body["judge_execution"]["is_test_double"] is False
    assert body["judge_execution"]["judge"] == "chinastory_llm_evaluation_judge"
    assert body["judge_execution"]["diagnostic_id"]
    assert body["judge_execution"]["skill_sha256"] == skill_bundle.sha256
    assert body["judge_execution"]["skill_files"]
    assert data["audit"]["evaluator_type"] == "judge"
    assert data["audit"]["model_calls"] == 2
    assert body["judge_execution"]["part1_model_calls"] == 1
    assert body["judge_execution"]["part3_model_calls"] == 1
    assert body["judge_execution"]["real_model_calls"] == 2
    assert body["judge_execution"]["mock_calls"] == 0
    assert fake_semantic.bound == {"response_format": {"type": "json_object"}}
    assert fake_content.bound == {"response_format": {"type": "json_object"}}
    assert fake_semantic.calls == 1 and fake_content.calls == 1
    content_system = fake_content.messages[0].content
    content_human = fake_content.messages[1].content
    assert "## 1. 调用前置检查（MUST）" in content_system
    assert "# ChinaStory Content Quality Rubric v2.1" in content_system
    assert env["target_content"] in content_human
    assert env["master_content"] in content_human
    assert "SECRET_USER_MATERIAL" not in content_human
    assert len(results) == 1 and len(audits) == 1


def test_31_evaluation_audit_store_contract():
    store = EvaluationAuditStore()
    assert store.get("missing") is None
    record = {"part1": {"status": "PASS"}, "step_audit": {"verdict": "COMPLETE"}}
    stored = store.put("eval-1", record)
    assert stored == record and stored is not record
    record["part1"]["status"] = "MUTATED"
    assert store.get("eval-1")["part1"]["status"] == "PASS"
    assert store.put("eval-1", {"part1": {"status": "PASS"}, "step_audit": {"verdict": "COMPLETE"}})
    with pytest.raises(Exception):
        store.put("eval-1", {"different": True})
    with pytest.raises(Exception):
        store.put(" ", {})
    assert len(store) == 1


def test_32_default_judge_provider_requires_explicit_live_switch(monkeypatch):
    from api.formal_evaluation import default_evaluation_judges

    monkeypatch.delenv("EVALUATION_ENABLE_LIVE", raising=False)
    assert default_evaluation_judges() == (None, None)

    monkeypatch.setenv("EVALUATION_ENABLE_LIVE", "1")
    semantic, content = default_evaluation_judges()
    assert isinstance(semantic, ModelPart1SemanticJudge)
    assert isinstance(content, ModelChinaStoryJudge)
    # Constructing the judges must not load a model or call the network.
    assert semantic._model is None and content._model is None


# --------------------------------------------------------------------------- #
# 6. S1-3B Part 1 hardening tests (consistency, question classification,
#    early-return execution/diagnostics and context consistency)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "override",
    [
        {"evidence_ids": []},
        {"contradictions": ["TEST DOUBLE contradiction"]},
        {"unsupported_aspects": ["TEST DOUBLE unsupported fact"]},
        {"missing_information": ["TEST DOUBLE missing key fact"]},
        {"evidence_ids": [], "contradictions": ["TEST DOUBLE contradiction"]},
    ],
)
def test_33_supported_verdict_requires_consistent_supported_evidence(override):
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        out = []
        for claim in kw["claims"]:
            if "QUESTION_FORM" in (claim.get("structural_flags") or []):
                continue
            entry = {
                "claim_id": claim["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "rationale": "TEST DOUBLE inconsistent SUPPORTED",
                "supported_aspects": ["TEST DOUBLE supported"],
                "unsupported_aspects": [],
                "contradictions": [],
                "missing_information": [],
                "evidence_ids": list(claim["candidate_evidence_ids"]),
            }
            entry.update(override)
            out.append(entry)
        return out

    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=MockSemanticJudge(callback=callback),
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert part1.status == PART1_BLOCKED
    assert part1.semantic_judge["status"] == "FAILED"
    assert part1.passed_claim_ids == []
    assert part1.blocking_claim_ids


def test_34_supported_with_evidence_outside_candidate_set_still_rejected():
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        out = []
        for claim in kw["claims"]:
            if "QUESTION_FORM" in (claim.get("structural_flags") or []):
                continue
            other = [
                eid
                for eid in ["ev_a", "ev_b"]
                if eid not in claim["candidate_evidence_ids"]
            ]
            out.append(
                {
                    "claim_id": claim["claim_id"],
                    "claim_class": "FACTUAL_CLAIM",
                    "verdict": "SUPPORTED",
                    "evidence_ids": other,  # belongs to another claim
                }
            )
        return out

    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=MockSemanticJudge(callback=callback),
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert part1.status == PART1_BLOCKED
    assert part1.semantic_judge["status"] == "FAILED"
    assert part1.passed_claim_ids == []


def test_35_question_form_with_factual_presupposition_is_not_exempted():
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        out = []
        for claim in kw["claims"]:
            if "QUESTION_FORM" in (claim.get("structural_flags") or []):
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": "FACTUAL_CLAIM",
                        "verdict": "INSUFFICIENT_EVIDENCE",
                        "rationale": "TEST DOUBLE question embeds an unverified factual presupposition",
                        "missing_information": ["Factual presupposition has no supporting evidence"],
                        "evidence_ids": [],
                    }
                )
            else:
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": "FACTUAL_CLAIM",
                        "verdict": "SUPPORTED",
                        "evidence_ids": list(claim["candidate_evidence_ids"]),
                    }
                )
        return out

    semantic = MockSemanticJudge(callback=callback)
    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert semantic.calls == 1  # classification reuses the single Part 1 call
    assert part1.status == PART1_BLOCKED
    assert part1.non_factual_claim_ids == []
    question = [c for c in part1.claims if c["question_classification"] != "NOT_QUESTION_FORM"][0]
    assert question["structural_flags"] == ["QUESTION_FORM"]
    assert question["claim_class"] == CLAIM_FACTUAL
    assert question["question_classification"] == "FACTUAL_PRESUPPOSITION"
    assert question["claim_gate_status"] == "BLOCKED"
    assert question["semantic_support_status"] == SEMANTIC_INSUFFICIENT
    assert question["claim_id"] in part1.blocking_claim_ids


def test_36_unclassified_question_form_stays_pending_verification():
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        # Omit the question claim entirely: classification unknown.
        return [
            {
                "claim_id": claim["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": "SUPPORTED",
                "evidence_ids": list(claim["candidate_evidence_ids"]),
            }
            for claim in kw["claims"]
            if "QUESTION_FORM" not in (claim.get("structural_flags") or [])
        ]

    semantic = MockSemanticJudge(callback=callback)
    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=semantic,
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert semantic.calls == 1
    assert part1.status == PART1_BLOCKED
    assert part1.non_factual_claim_ids == []
    question = [c for c in part1.claims if "QUESTION_FORM" in c["structural_flags"]][0]
    assert question["claim_class"] == CLAIM_FACTUAL
    assert question["question_classification"] == "PENDING_VERIFICATION"
    assert "QUESTION_CLASSIFICATION_PENDING" in question["blocking_reasons"]
    assert question["semantic_support_status"] == SEMANTIC_NOT_EVALUATED


def _part1_payload_for_all(
    formal_input,
    *,
    factual_verdict="UNSUPPORTED",
    question_class="NON_FACTUAL_EXPRESSION",
    question_verdict="NOT_APPLICABLE",
    with_evidence=True,
):
    verdicts = []
    for claim in formal_input.claim_association.claims:
        if "QUESTION_FORM" in (claim.get("structural_flags") or []):
            verdicts.append(
                {
                    "claim_id": claim["claim_id"],
                    "claim_class": question_class,
                    "verdict": question_verdict,
                    "rationale": "TEST DOUBLE question classification",
                    "evidence_ids": [],
                }
            )
        else:
            entry = {
                "claim_id": claim["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": factual_verdict,
                "rationale": "TEST DOUBLE factual verdict",
                "evidence_ids": (
                    list(claim.get("candidate_evidence_ids") or [])
                    if with_evidence
                    else []
                ),
            }
            verdicts.append(entry)
    return {"verdicts": verdicts}


def test_37_part1_blocked_early_return_records_real_model_call_and_diagnostic():
    env = _compliant_env()
    formal_input = _formal_input(env)
    fake = FakeModel(
        payload=_part1_payload_for_all(formal_input, factual_verdict="UNSUPPORTED")
    )
    semantic_judge = ModelPart1SemanticJudge(model=fake)
    content_judge = MockContentJudge()
    outcome = evaluate_formal_content_version(
        formal_input=formal_input,
        claims=env["claims"].get_many(env["pack_id"], env["target"].claim_ids),
        evidence_pack=env["pack"],
        version_store=env["versions"],
        session_store=env["sessions"],
        evaluation_id="eval-s13b-part1-blocked",
        semantic_judge=semantic_judge,
        judge=content_judge,
    )
    je = outcome.judge_execution
    assert outcome.result.status == "RETURN_TO_PART1"
    assert outcome.result.dimensions == []
    assert outcome.result.overall_score is None
    assert content_judge.calls == 0
    assert fake.calls == 1
    assert je["judge_called"] is False
    assert je["model_calls"] == 1
    assert je["part1_model_calls"] == 1
    assert je["part3_model_calls"] == 0
    assert je["real_model_calls"] == 1
    assert je["mock_calls"] == 0
    assert je["part1_judge"]["called"] is True
    assert je["part1_judge"]["status"] == "APPLIED"
    assert je["part1_judge"]["is_test_double"] is False
    assert je["part1_judge"]["model_calls"] == 1
    assert je["part1_judge"]["diagnostic_id"]
    assert je["diagnostic_id"] == je["part1_judge"]["diagnostic_id"]
    assert EVALUATION_DIAGNOSTIC_STORE.get(je["diagnostic_id"])["phase"] == "part1_semantic_support"
    assert outcome.result.audit.model_calls == 1
    assert outcome.result.audit.diagnostic_id == je["diagnostic_id"]
    assert outcome.result.audit.evaluator_type == "deterministic_gate"
    assert len(env["versions"].get_history(env["task_id"])) == 2


def test_38_http_part1_blocked_early_return_exposes_call_and_diagnostic(monkeypatch):
    env = _compliant_env()
    formal_input = _formal_input(env)
    semantic_judge = ModelPart1SemanticJudge(
        model=FakeModel(
            payload=_part1_payload_for_all(formal_input, factual_verdict="UNSUPPORTED")
        )
    )
    content_judge = MockContentJudge()
    client, results, audits = _patch_api(
        monkeypatch, env, lambda: (semantic_judge, content_judge)
    )
    response = _http_run(client, env["target"])
    assert response.status_code == 200
    body = response.json()
    assert body["data"]["status"] == "RETURN_TO_PART1"
    assert body["data"]["dimensions"] == []
    assert body["part1"]["status"] == "BLOCKED"
    je = body["judge_execution"]
    assert je["judge_called"] is False
    assert je["model_calls"] == 1
    assert je["part1_model_calls"] == 1
    assert je["part3_model_calls"] == 0
    assert je["real_model_calls"] == 1
    assert je["mock_calls"] == 0
    assert je["part1_judge"]["called"] is True
    assert je["part1_judge"]["diagnostic_id"]
    assert je["diagnostic_id"] == je["part1_judge"]["diagnostic_id"]
    assert EVALUATION_DIAGNOSTIC_STORE.get(je["diagnostic_id"])["status"] == "ok"
    assert body["data"]["audit"]["model_calls"] == 1
    assert content_judge.calls == 0
    assert len(results) == 1 and len(audits) == 1


def test_39_part1_model_failure_records_diagnostic_in_blocked_path():
    env = _compliant_env()
    formal_input = _formal_input(env)
    semantic_judge = ModelPart1SemanticJudge(
        model=FakeModel(error=RuntimeError("SECRET_PART1_MODEL_CRASH"))
    )
    content_judge = MockContentJudge()
    outcome = evaluate_formal_content_version(
        formal_input=formal_input,
        claims=env["claims"].get_many(env["pack_id"], env["target"].claim_ids),
        evidence_pack=env["pack"],
        version_store=env["versions"],
        session_store=env["sessions"],
        evaluation_id="eval-s13b-part1-failed",
        semantic_judge=semantic_judge,
        judge=content_judge,
    )
    je = outcome.judge_execution
    assert outcome.result.status == "RETURN_TO_PART1"
    assert outcome.part1.semantic_judge["status"] == "FAILED"
    assert outcome.part1.semantic_judge["error_code"] == "MODEL_EXECUTION_FAILED"
    assert je["model_calls"] == 1
    assert je["real_model_calls"] == 1
    assert je["part1_judge"]["status"] == "FAILED"
    assert je["part1_judge"]["error_code"] == "MODEL_EXECUTION_FAILED"
    assert je["diagnostic_id"]
    rec = EVALUATION_DIAGNOSTIC_STORE.get(je["diagnostic_id"])
    assert rec["status"] == "model_execution_failed"
    assert "SECRET_PART1_MODEL_CRASH" not in json.dumps(rec, ensure_ascii=False)
    assert content_judge.calls == 0


@pytest.mark.parametrize(
    "mutate_kind, expected_code, verdict",
    [
        ("target", "CONTENT_CHANGED_DURING_EVALUATION", "SUPPORTED"),
        ("master", "MASTER_CHANGED_DURING_EVALUATION", "SUPPORTED"),
        ("plan", "PLAN_CHANGED_DURING_EVALUATION", "SUPPORTED"),
        ("target", "CONTENT_CHANGED_DURING_EVALUATION", "UNSUPPORTED"),
        ("plan", "PLAN_CHANGED_DURING_EVALUATION", "UNSUPPORTED"),
    ],
)
def test_40_context_change_during_part1_is_rejected_including_blocked_results(
    mutate_kind, expected_code, verdict
):
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        if mutate_kind == "target":
            v = env["versions"].get_version(env["target"].content_version_id)
            v.content = v.content + " late part1 mutation"
        elif mutate_kind == "master":
            v = env["versions"].get_version(env["master"].content_version_id)
            v.content = v.content + " late part1 mutation"
        else:
            session = env["sessions"].get(env["task_id"])
            session.plan = session.plan.model_copy(update={"version": 2})
        return [
            {
                "claim_id": claim["claim_id"],
                "claim_class": "FACTUAL_CLAIM",
                "verdict": verdict,
                "evidence_ids": list(claim["candidate_evidence_ids"]),
            }
            for claim in kw["claims"]
            if "QUESTION_FORM" not in (claim.get("structural_flags") or [])
        ] + [
            {
                "claim_id": claim["claim_id"],
                "claim_class": "NON_FACTUAL_EXPRESSION",
                "verdict": "NOT_APPLICABLE",
                "evidence_ids": [],
            }
            for claim in kw["claims"]
            if "QUESTION_FORM" in (claim.get("structural_flags") or [])
        ]

    semantic = MockSemanticJudge(callback=callback)
    with pytest.raises(FormalEvaluationError) as exc:
        evaluate_formal_content_version(
            formal_input=formal_input,
            claims=env["claims"].get_many(env["pack_id"], env["target"].claim_ids),
            evidence_pack=env["pack"],
            version_store=env["versions"],
            session_store=env["sessions"],
            evaluation_id="eval-s13b-context-changed",
            semantic_judge=semantic,
            judge=MockContentJudge(),
        )
    assert exc.value.code == expected_code
    assert semantic.calls == 1
    jexec = getattr(exc.value, "judge_execution", None)
    assert jexec is not None
    assert jexec["part1_judge"]["called"] is True
    assert jexec["model_calls"] == 1
    assert jexec["part3_model_calls"] == 0


def test_41_plan_change_during_part3_is_rejected_before_result_binding():
    env = _compliant_env()
    formal_input = _formal_input(env)

    def on_judge(_content, _context, _rubric):
        session = env["sessions"].get(env["task_id"])
        session.plan = session.plan.model_copy(update={"version": 2})

    judge = MockContentJudge(on_judge=on_judge)
    with pytest.raises(FormalEvaluationError) as exc:
        evaluate_formal_content_version(
            formal_input=formal_input,
            claims=env["claims"].get_many(env["pack_id"], env["target"].claim_ids),
            evidence_pack=env["pack"],
            version_store=env["versions"],
            session_store=env["sessions"],
            evaluation_id="eval-s13b-plan-changed-p3",
            semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
            judge=judge,
        )
    assert exc.value.code == "PLAN_CHANGED_DURING_EVALUATION"
    assert judge.calls == 1
    jexec = getattr(exc.value, "judge_execution", None)
    assert jexec is not None
    assert jexec["model_calls"] == 2


def test_42_question_not_applicable_without_claim_class_stays_pending():
    env = _compliant_env()
    formal_input = _formal_input(env)

    def callback(**kw):
        out = []
        for claim in kw["claims"]:
            if "QUESTION_FORM" in (claim.get("structural_flags") or []):
                # Missing claim_class: verdict alone must not exempt the question.
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "verdict": "NOT_APPLICABLE",
                        "rationale": "TEST DOUBLE incomplete classification",
                        "evidence_ids": [],
                    }
                )
            else:
                out.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_class": "FACTUAL_CLAIM",
                        "verdict": "SUPPORTED",
                        "evidence_ids": list(claim["candidate_evidence_ids"]),
                    }
                )
        return out

    part1 = evaluate_formal_part1(
        formal_input,
        content=env["target"].content,
        semantic_judge=MockSemanticJudge(callback=callback),
        evidence_pack_items=[i.model_dump(mode="json") for i in env["pack"].items],
    )
    assert part1.status == PART1_BLOCKED
    assert part1.non_factual_claim_ids == []
    question = [c for c in part1.claims if "QUESTION_FORM" in c["structural_flags"]][0]
    assert question["claim_class"] == CLAIM_FACTUAL
    assert question["question_classification"] == "PENDING_VERIFICATION"
    assert "QUESTION_CLASSIFICATION_PENDING" in question["blocking_reasons"]
    assert question["claim_gate_status"] == "BLOCKED"
