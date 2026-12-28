"""S1-4B-FINAL — regression tests for the five confirmed defects.

All offline; no real model, no Neo4j, no network.
"""
from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path

import pytest

from api.claim_extraction import DeterministicClaimExtractor
from api.revision_fact_binding import project_guard_plan
from api.revision_fact_guard import (
    FactReviewRequired, check_candidate, check_result,
)
from api.revision_fact_binding import build_candidate_rows


FIXTURE = Path(__file__).parent / "fixtures" / "s1_4b_fact_guard_tea.json"


def _scenario():
    import json
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 1. Goal residue --------------------------------------------------------
def test_01_formal_evaluation_task_projection_has_no_goal_key():
    """Downstream evaluation projection must not carry a standalone goal."""
    import inspect
    from api import formal_evaluation

    source = inspect.getsource(formal_evaluation)
    assert '"goal": raw_task.get("user_requirements", "")' not in source
    assert 'task_projection = {' in source


def test_02_revision_task_context_has_no_goal_key():
    """Revision task context must not carry a standalone goal."""
    import inspect
    from api import revision_input

    source = inspect.getsource(revision_input)
    assert '"goal": raw_task.get("user_requirements", "")' not in source
    assert '"user_requirements": raw_task.get("user_requirements", "")' in source


def test_03_define_stage_goal_input_is_preserved():
    """The legitimate Define-stage goal input must remain unchanged."""
    from api.schemas import PostGenerateRequest, TaskContext

    assert "goal" in PostGenerateRequest.model_fields
    assert "goal" in TaskContext.model_fields


# --- 2. project_guard_plan uses compiled plan facts -------------------------
def test_04_plan_projection_uses_compiled_plan_protected_facts():
    import json
    from types import SimpleNamespace

    scenario = _scenario()
    plan = SimpleNamespace(**scenario["plan"])
    revision_input = SimpleNamespace(
        protected_fact_claims=[{"claim_id": "clm_from_input", "claim_text": "not in plan"}],
    )
    projected = project_guard_plan(revision_input, plan)
    assert projected["protected_fact_claims"] == plan.protected_fact_claims
    assert "clm_from_input" not in {
        row["claim_id"] for row in projected["protected_fact_claims"]
    }
    # The independent input baseline is still present in build_guard_base.
    assert scenario["base"]["claim_traces"]


def test_05_plan_dropping_a_protected_fact_is_caught_before_generation():
    """Input has three protected facts, plan only two -> BASE_CLAIM_SET."""
    from api.revision_fact_guard import check_base

    scenario = _scenario()
    base = deepcopy(scenario["base"])
    plan = deepcopy(scenario["plan"])
    anchors = scenario["anchors"]
    plan["protected_fact_claims"] = plan["protected_fact_claims"][:2]
    with pytest.raises(FactReviewRequired) as excinfo:
        check_base(base, plan, anchors)
    assert str(excinfo.value) == "BASE_CLAIM_SET"


# --- 3. interactional question cannot preserve a fact -----------------------
def test_06_interactional_question_cannot_be_a_preservation_basis():
    scenario = _scenario()
    question = "Curious?"
    row = deepcopy(scenario["part"]["claims"][0])
    claim_id = "clm_" + _sha(question)
    row.update(claim_id=claim_id, claim_text=question)
    row["claim_class"] = "NON_FACTUAL_EXPRESSION"
    row["question_classification"] = "NON_FACTUAL_EXPRESSION"
    row["semantic_support_status"] = "NOT_APPLICABLE"
    row["structural_flags"] = ["QUESTION_FORM"]
    row["claim_gate_status"] = "NON_FACTUAL_EXPRESSION"
    row["blocking_reasons"] = []
    row["semantic_support_detail"] = {
        "claim_class": "NON_FACTUAL_EXPRESSION",
        "contradictions": [], "unsupported_aspects": [], "missing_information": [],
        "evidence_ids": [],
    }
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = _sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["non_factual_claim_ids"] = [claim_id]
    scenario["part"]["claims"].append(row)
    protected = scenario["part"]["protected_fact_checks"][0]
    protected["matched_new_claim_ids"] = [claim_id]
    protected["matched_new_claim_texts"] = [question]
    with pytest.raises(FactReviewRequired) as excinfo:
        check_result(
            scenario["base"], scenario["plan"], scenario["anchors"],
            scenario["post"], scenario["part"],
        )
    assert str(excinfo.value) == "PRESERVATION_NOT_BOUND"


def test_07_normal_interactional_question_can_still_be_added():
    scenario = _scenario()
    question = "Curious?"
    row = deepcopy(scenario["part"]["claims"][0])
    claim_id = "clm_" + _sha(question)
    row.update(claim_id=claim_id, claim_text=question)
    row["claim_class"] = "NON_FACTUAL_EXPRESSION"
    row["question_classification"] = "NON_FACTUAL_EXPRESSION"
    row["semantic_support_status"] = "NOT_APPLICABLE"
    row["structural_flags"] = ["QUESTION_FORM"]
    row["claim_gate_status"] = "NON_FACTUAL_EXPRESSION"
    row["blocking_reasons"] = []
    row["semantic_support_detail"] = {
        "claim_class": "NON_FACTUAL_EXPRESSION",
        "contradictions": [], "unsupported_aspects": [], "missing_information": [],
        "evidence_ids": [],
    }
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = _sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["non_factual_claim_ids"] = [claim_id]
    scenario["part"]["claims"].append(row)
    check_result(
        scenario["base"], scenario["plan"], scenario["anchors"],
        scenario["post"], scenario["part"],
    )


# --- 4. Markdown list coverage ----------------------------------------------
@pytest.mark.parametrize("text", [
    "1. Another fact.",
    "- It did not happen.",
    "- 3.5% lost.",
    "- $12 lost.",
    "- .5% per year.",
    "1.5 million people.",
    "- 2006. 苏绣。",
    "1. First fact.\n2. Second fact.",
])
def test_08_normal_markdown_and_numbers_stay_covered(text):
    claims = list(DeterministicClaimExtractor().extract(text))
    assert claims
    check_candidate(text, build_candidate_rows(claims))


def test_09_pure_hashtag_line_is_still_uncovered():
    """The extractor skips pure hashtag lines; they must not be silently passed."""
    from api.revision_fact_guard import FactReviewRequired

    with pytest.raises(FactReviewRequired) as excinfo:
        check_candidate("#Suzhou #Embroidery", [])
    assert str(excinfo.value) == "TEXT_NOT_COVERED"


def test_10_claim_ids_unchanged_by_coverage_fix():
    """The Markdown fix must not change any claim identity."""
    for text in ["- A craft.\r\n1. Another.", "Growth was .5%. Next.", "- .5% per year."]:
        for claim in DeterministicClaimExtractor().extract(text):
            assert claim.claim_id == "clm_" + _sha(claim.text)
