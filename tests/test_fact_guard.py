"""Fact-review guard unit tests (S1-4B-FACT-AUDIT-FIX1).

Ported from the delivered package ``S1-4B-FACT-AUDIT-FIX1/tests/test_fact_guard.py``
(42 checks) and extended with the local-contract cases this repository adds:
non-factual expressions, multi-span evidence anchors, question-form claims
with a factual presupposition and the displayed companion fields.

The fixture is the synthetic controlled-tea scenario from the delivered
package. It contains no production data and no secrets.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from api.claim_extraction import DeterministicClaimExtractor
from api.revision_fact_guard import (
    NON_FACTUAL_EXPRESSION,
    FactReviewRequired,
    check_candidate,
    check_display_fields,
    check_outbound,
    check_result,
    check_structured_fields,
    checked_actions,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "s1_4b_fact_guard_tea.json"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Claim extraction (patch/api/claim_extraction.py)
# --------------------------------------------------------------------------- #
def _sentences(text: str) -> list:
    claims = DeterministicClaimExtractor().extract(text)
    for claim in claims:
        assert claim.evidence_ids == []
        assert claim.claim_id == "clm_" + sha(claim.text)
    return [claim.text for claim in claims]


def test_extraction_signed_leading_point():
    assert _sentences("- .5% per year.") == ["- .5% per year."]


def test_extraction_signed_fullwidth():
    assert _sentences("- ３.５% per year.") == ["- ３.５% per year."]


def test_extraction_fraction():
    assert _sentences("Growth was .5%. Next.") == ["Growth was .5%.", "Next."]


def test_extraction_cjk_hash_prose():
    assert _sentences("#苏绣于2006年列入名录。") == ["#苏绣于2006年列入名录。"]


def test_extraction_pure_tags():
    assert _sentences("#Suzhou #Embroidery") == []


def test_extraction_original_behaviour():
    for text in ["- 3.5% lost.", "- $12 lost.", "2006. 苏绣。", "It did not happen."]:
        assert _sentences(text) == [text]
    assert _sentences("- A craft.\r\n1. Another.") == ["A craft.", "Another."]


# --------------------------------------------------------------------------- #
# Guard audit scenarios
# --------------------------------------------------------------------------- #
@pytest.fixture()
def scenario():
    """A fresh, mutable copy of the controlled-tea guard scenario."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    view = data.pop("view")
    data["view"] = view
    return data


def _run_gate(scenario) -> None:
    check_result(
        scenario["base"], scenario["plan"], scenario["anchors"],
        scenario["post"], scenario["part"],
    )


def _render(scenario) -> str:
    return checked_actions(
        scenario["base"], scenario["plan"], scenario["anchors"], scenario["view"])


def _blocked(code: str, fn) -> None:
    with pytest.raises(FactReviewRequired) as excinfo:
        fn()
    assert str(excinfo.value) == code


def test_prejudge_complete(scenario):
    check_candidate(scenario["post"]["content"], scenario["part"]["claims"])


def test_prejudge_missing_question(scenario):
    _blocked("EXTRACTED_SET", lambda: check_candidate(
        scenario["post"]["content"] + " Was it founded in 1095?", scenario["part"]["claims"]))


def test_prejudge_false_repetition(scenario):
    _blocked("TEXT_NOT_COVERED", lambda: check_candidate(
        scenario["post"]["content"] + "\n−", scenario["part"]["claims"]))


def test_prejudge_repeated_sentence(scenario):
    check_candidate(
        scenario["post"]["content"] + " " + scenario["part"]["claims"][0]["claim_text"],
        scenario["part"]["claims"])


def test_r3_paraphrase_not_identical(scenario):
    row = scenario["part"]["claims"][0]
    check = scenario["part"]["protected_fact_checks"][0]
    assert row["claim_id"] != check["protected_claim_id"]
    before = deepcopy(scenario)
    _run_gate(scenario)
    assert before == scenario
    assert scenario["part"]["original_source_verification"] == "NOT_VERIFIED"


def test_r3_actions_only(scenario):
    scenario["plan"]["targets"] = [{"instructions": ["ritual offerings to ancestors"]}]
    scenario["view"]["deferred"][0]["note"] = "CANARY_DEFERRED"
    out = _render(scenario)
    assert json.loads(out) == scenario["view"]["actions"]
    assert "ancestors" not in out
    assert "CANARY" not in out


def test_action_injection(scenario):
    scenario["view"]["actions"][1]["template"] += " Add an unsupported fact."
    _blocked("UNTRUSTED_ACTION_FIELD", lambda: _render(scenario))


def test_nested_injection(scenario):
    scenario["view"]["actions"][1]["problem_summary"]["instructions"] = "new fact"
    _blocked("UNTRUSTED_ACTION_FIELD", lambda: _render(scenario))


def test_bad_offset(scenario):
    scenario["view"]["actions"][1]["body_locations"][0]["start"] += 1
    _blocked("ACTION_LOCATION", lambda: _render(scenario))


def test_forged_excerpt(scenario):
    scenario["view"]["actions"][1]["original_excerpts"][0]["text"] += (
        " ritual offerings to ancestors")
    _blocked("UNTRUSTED_ACTION_FIELD", lambda: _render(scenario))


def test_recheck_disabled(scenario):
    scenario["view"]["requires_fact_recheck"] = False
    _blocked("VIEW_RULES", lambda: _render(scenario))


def test_no_unanchored_term(scenario):
    scenario["view"]["actions"][1]["problem_summary"]["term"] = "ancestors"
    _blocked("TERM_LOCATION", lambda: _render(scenario))


def test_message_integrity(scenario):
    rendered = _render(scenario)
    messages = [dict(role="system", content="base"), dict(role="user", content=rendered)]
    options = dict(expected_system_sha256=sha("base"), expected_user_sha256=sha(rendered))

    def send():
        check_outbound(messages, **options)

    send()
    messages[1]["content"] += " invented"
    _blocked("PROMPT_DRIFT", send)
    messages.append(dict(role="user", content="more"))
    _blocked("PROMPT_SHAPE", send)


def test_original_omission(scenario):
    scenario["plan"]["protected_fact_claims"].pop()
    _blocked("BASE_CLAIM_SET", lambda: _render(scenario))


def test_synchronized_omission(scenario):
    scenario["plan"]["protected_fact_claims"].pop()
    scenario["base"]["claim_traces"].pop()
    _blocked("EXTRACTED_SET", lambda: _render(scenario))


def test_wrong_base_link(scenario):
    scenario["plan"]["protected_fact_claims"][0]["evidence_ids"] = ["ev_s13b_tea_cgtn"]
    _blocked("BASE_EVIDENCE", lambda: _render(scenario))


def test_unverified_old(scenario):
    scenario["base"]["claim_traces"][0]["status"] = "unknown"
    _blocked("BASE_SUPPORT", lambda: _render(scenario))


def test_old_digest_stale(scenario):
    scenario["base"]["body"] += " fact"
    _blocked("BASE_BINDING", lambda: _render(scenario))


def test_old_pack(scenario):
    next(iter(scenario["anchors"].values()))["evidence_pack_id"] = "other"
    _blocked("SPAN_MISMATCH", lambda: _run_gate(scenario))


def test_stale_result(scenario):
    scenario["part"]["content_version_id"] = scenario["base"]["content_version_id"]
    _blocked("NEW_BINDING", lambda: _run_gate(scenario))


def test_unmapped_new_sentence(scenario):
    scenario["post"]["content"] += " It began in 1095."
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    _blocked("EXTRACTED_SET", lambda: _run_gate(scenario))


def test_extractor_skipped_text(scenario):
    scenario["post"]["content"] += "\n#InventedFact"
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    _blocked("TEXT_NOT_COVERED", lambda: _run_gate(scenario))


def test_negation(scenario):
    scenario["post"]["content"] = scenario["post"]["content"].replace("Tea is", "Tea is not")
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    _blocked("EXTRACTED_SET", lambda: _run_gate(scenario))


def test_unsupported_half_sentence(scenario):
    scenario["part"]["claims"][0]["semantic_support_detail"]["unsupported_aspects"] = [
        "annual ritual"]
    _blocked("CLAIM_NOT_SUPPORTED", lambda: _run_gate(scenario))


def test_conflicting(scenario):
    scenario["part"]["claims"][0]["semantic_support_detail"]["contradictions"] = ["year"]
    _blocked("CLAIM_NOT_SUPPORTED", lambda: _run_gate(scenario))


def test_changed_claim(scenario):
    scenario["part"]["claims"][0]["claim_text"] += " worldwide"
    _blocked("CLAIM_IDENTITY", lambda: _run_gate(scenario))


def test_missing_part1_row(scenario):
    scenario["part"]["claims"].pop()
    _blocked("NEW_CLAIM_SET", lambda: _run_gate(scenario))


def test_duplicate_row(scenario):
    scenario["part"]["claims"].append(scenario["part"]["claims"][0])
    _blocked("BAD_ID_LIST", lambda: _run_gate(scenario))


def test_wrong_evidence_even_in_pack(scenario):
    scenario["part"]["claims"][0]["semantic_support_detail"]["evidence_ids"] = [
        "ev_s13b_tea_cgtn"]
    _blocked("EVIDENCE_NOT_BOUND", lambda: _run_gate(scenario))


def test_missing_trace(scenario):
    scenario["part"]["claims"][0]["original_span_detail"]["available_evidence_ids"] = []
    _blocked("BAD_ID_LIST", lambda: _run_gate(scenario))


def test_omitted_check(scenario):
    scenario["part"]["protected_fact_checks"].pop()
    _blocked("INCOMPLETE_PRESERVATION", lambda: _run_gate(scenario))


def test_partial_preservation(scenario):
    scenario["part"]["protected_fact_checks"][0]["preservation_status"] = "PARTIAL"
    _blocked("PRESERVATION_NOT_BOUND", lambda: _run_gate(scenario))


def test_inconsistent_match(scenario):
    scenario["part"]["protected_fact_checks"][0]["matched_new_claim_ids"] = [
        scenario["post"]["claim_ids"][-1]]
    _blocked("PRESERVATION_NOT_BOUND", lambda: _run_gate(scenario))


def test_uncertain(scenario):
    scenario["part"]["status"] = "INCONCLUSIVE"
    _blocked("PART1_NOT_CLEAR", lambda: _run_gate(scenario))


def test_missing_details(scenario):
    del scenario["part"]["claims"][0]["semantic_support_detail"]
    _blocked("INVALID_FACT_RECORD", lambda: _run_gate(scenario))


def test_supported_addition_with_separate_verdict(scenario):
    """A new, independently evidenced sentence may pass on its own verdict."""
    extra = deepcopy(scenario["part"]["claims"][-1])
    text = "Tea producers have developed six categories of tea."
    assert "six categories of tea" in scenario["anchors"]["ev_s13b_tea_cgtn"]["text"]
    claim_id = "clm_" + sha(text)
    extra.update(claim_id=claim_id, claim_text=text)
    scenario["post"]["content"] += " " + text
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["passed_claim_ids"].append(claim_id)
    scenario["part"]["claims"].append(extra)
    scenario["part"]["semantic_judge"]["qualified_new_claim_count"] += 1
    _run_gate(scenario)
    extra["semantic_support_status"] = "UNSUPPORTED"
    _blocked("CLAIM_NOT_SUPPORTED", lambda: _run_gate(scenario))


# --------------------------------------------------------------------------- #
# Local contract: non-factual expressions
# --------------------------------------------------------------------------- #
def _non_factual_row(claim_text: str) -> dict:
    claim_id = "clm_" + sha(claim_text)
    return {
        "claim_id": claim_id,
        "claim_text": claim_text,
        "claim_class": NON_FACTUAL_EXPRESSION,
        "question_classification": NON_FACTUAL_EXPRESSION,
        "structural_flags": ["QUESTION_FORM"],
        "claim_gate_status": NON_FACTUAL_EXPRESSION,
        "claim_trace_status": "not_applicable",
        "blocking_reasons": [],
        "candidate_evidence_ids": [],
        "evidence_traceability_status": "NOT_APPLICABLE",
        "evidence_traceability_detail": {
            "candidate_evidence_ids": [],
            "missing_from_pack_evidence_ids": [],
            "missing_source_evidence_ids": [],
            "status": "NOT_APPLICABLE",
            "traceable_evidence_ids": [],
        },
        "original_span_status": "NOT_APPLICABLE",
        "original_span_detail": {
            "available_evidence_ids": [],
            "missing_span_evidence_ids": [],
            "original_source_verification": "NOT_VERIFIED",
            "status": "NOT_APPLICABLE",
        },
        "semantic_support_status": "NOT_APPLICABLE",
        "semantic_support_detail": {
            "claim_class": NON_FACTUAL_EXPRESSION,
            "contradictions": [],
            "unsupported_aspects": [],
            "missing_information": [],
            "evidence_ids": [],
        },
    }


def test_non_factual_expression_is_exempt_but_still_covered(scenario):
    """A pure interactional question needs no evidence but must be covered."""
    question = "Have you ever tasted Suzhou embroidery?"
    row = _non_factual_row(question)
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(row["claim_id"])
    scenario["part"]["passed_claim_ids"].remove(row["claim_id"]) if (
        row["claim_id"] in scenario["part"]["passed_claim_ids"]) else None
    scenario["part"]["non_factual_claim_ids"] = [row["claim_id"]]
    scenario["part"]["claims"].append(row)
    _run_gate(scenario)


def test_non_factual_expression_with_evidence_is_rejected(scenario):
    """An exempt row that carries evidence is no longer an exemption."""
    question = "Have you ever tasted Suzhou embroidery?"
    row = _non_factual_row(question)
    row["semantic_support_detail"]["evidence_ids"] = ["ev_s13b_tea_unesco"]
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(row["claim_id"])
    scenario["part"]["non_factual_claim_ids"] = [row["claim_id"]]
    scenario["part"]["claims"].append(row)
    _blocked("NON_FACTUAL_NOT_EXEMPT", lambda: _run_gate(scenario))


def test_non_factual_expression_must_stay_covered(scenario):
    """Dropping an exempt sentence from the reviewed set is refused."""
    question = "Have you ever tasted Suzhou embroidery?"
    row = _non_factual_row(question)
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(row["claim_id"])
    scenario["part"]["non_factual_claim_ids"] = [row["claim_id"]]
    scenario["part"]["claims"].append(row)
    scenario["post"]["claim_ids"].remove(row["claim_id"])
    _blocked("NEW_CLAIM_SET", lambda: _run_gate(scenario))


# --------------------------------------------------------------------------- #
# Local contract: multi-span anchors and question presuppositions
# --------------------------------------------------------------------------- #
def test_multi_span_anchor_keeps_every_span(scenario):
    """An anchor with several original spans validates each span separately."""
    anchor = scenario["anchors"]["ev_s13b_tea_unesco"]
    anchor["spans"] = [
        {
            "span_id": anchor.get("span_id", ""),
            "text": anchor["text"],
            "quote_sha256": anchor["quote_sha256"],
        },
        {
            "span_id": "span_s13b_tea_unesco_2",
            "text": anchor["text"] + " Extra span.",
            "quote_sha256": sha(anchor["text"] + " Extra span."),
        },
    ]
    _run_gate(scenario)


def test_multi_span_anchor_rejects_tampered_span(scenario):
    anchor = scenario["anchors"]["ev_s13b_tea_unesco"]
    anchor["spans"] = [{
        "span_id": anchor.get("span_id", ""),
        "text": anchor["text"],
        "quote_sha256": anchor["quote_sha256"],
    }, {
        "span_id": "span_s13b_tea_unesco_2",
        "text": anchor["text"] + " tampered",
        "quote_sha256": anchor["quote_sha256"],
    }]
    _blocked("SPAN_MISMATCH", lambda: _run_gate(scenario))


def test_question_form_with_presupposition_stays_factual(scenario):
    """A question that asserts a fact keeps the ordinary evidence duty."""
    question = "Was the tea inscribed on the UNESCO list in 2006?"
    row = deepcopy(scenario["part"]["claims"][0])
    claim_id = "clm_" + sha(question)
    row.update(claim_id=claim_id, claim_text=question)
    row["question_classification"] = "FACTUAL_PRESUPPOSITION"
    row["semantic_support_detail"]["claim_class"] = "FACTUAL_PRESUPPOSITION"
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["passed_claim_ids"].append(claim_id)
    scenario["part"]["claims"].append(row)
    scenario["part"]["semantic_judge"]["qualified_new_claim_count"] += 1
    _run_gate(scenario)


def test_question_form_misclassified_as_non_factual_is_refused(scenario):
    """A presupposing question cannot be passed off as a plain expression."""
    question = "Was the tea inscribed on the UNESCO list in 2006?"
    row = deepcopy(scenario["part"]["claims"][0])
    claim_id = "clm_" + sha(question)
    row.update(claim_id=claim_id, claim_text=question)
    row["question_classification"] = "FACTUAL_PRESUPPOSITION"
    row["semantic_support_detail"]["claim_class"] = NON_FACTUAL_EXPRESSION
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["passed_claim_ids"].append(claim_id)
    scenario["part"]["claims"].append(row)
    scenario["part"]["semantic_judge"]["qualified_new_claim_count"] += 1
    _blocked("CLAIM_NOT_SUPPORTED", lambda: _run_gate(scenario))


# --------------------------------------------------------------------------- #
# Local contract: displayed companion fields
# --------------------------------------------------------------------------- #
def test_display_field_present_in_body_passes():
    body = "A stitch\n\nSuzhou embroidery is prized for its fine stitching."
    check_display_fields(body, {"title_or_hook": "A stitch", "hashtags": []},
                          ("title_or_hook", "hashtags"))


def test_display_field_missing_from_body_is_refused():
    body = "Suzhou embroidery is prized for its fine stitching."
    _blocked("UNSUPPORTED_NEW_FACT", lambda: check_display_fields(
        body, {"title_or_hook": "A stitch"}, ("title_or_hook",)))


def test_display_field_ignores_non_display_companion_fields():
    """5W / wire plan / used quotes are not part of the displayed body."""
    body = "Suzhou embroidery is prized for its fine stitching."
    check_display_fields(
        body,
        {"five_w": {"who": "绣娘"}, "quotes_used": ["Fine stitching"]},
        ("title_or_hook", "hashtags"),
    )


def test_structured_field_must_mirror_a_body_statement():
    body = "Who: local residents."
    check_structured_fields(body, {"five_w": {"Who": "local residents."}})
    _blocked("UNSUPPORTED_NEW_FACT", lambda: check_structured_fields(
        body, {"five_w": {"Who": "an invented account."}}))


# --------------------------------------------------------------------------- #
# Local contract: pure greeting, ordinary question and coverage
# --------------------------------------------------------------------------- #
def test_pure_greeting_plus_fact_must_stay_covered(scenario):
    """A greeting sentence is a candidate too and may not be dropped."""
    greeting = "Hello, tea lovers!"
    row = deepcopy(scenario["part"]["claims"][0])
    claim_id = "clm_" + sha(greeting)
    row.update(claim_id=claim_id, claim_text=greeting)
    scenario["post"]["content"] += " " + greeting
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(claim_id)
    scenario["part"]["passed_claim_ids"].append(claim_id)
    scenario["part"]["claims"].append(row)
    scenario["part"]["semantic_judge"]["qualified_new_claim_count"] += 1
    _run_gate(scenario)
    # Dropping the greeting from the reviewed set is refused.
    scenario["post"]["claim_ids"].remove(claim_id)
    _blocked("NEW_CLAIM_SET", lambda: _run_gate(scenario))


def test_ordinary_question_is_covered_without_evidence(scenario):
    """A question without a factual presupposition is exempt but covered."""
    question = "Is tea popular in China?"
    row = _non_factual_row(question)
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    scenario["post"]["claim_ids"].append(row["claim_id"])
    scenario["part"]["non_factual_claim_ids"] = [row["claim_id"]]
    scenario["part"]["claims"].append(row)
    _run_gate(scenario)


def test_ordinary_question_without_a_row_is_refused(scenario):
    """A question that nobody reviewed leaves the body uncovered."""
    question = "Is tea popular in China?"
    scenario["post"]["content"] += " " + question
    scenario["part"]["content_sha256"] = sha(scenario["post"]["content"])
    _blocked("EXTRACTED_SET", lambda: _run_gate(scenario))


def test_non_factual_expression_must_bind_the_same_version(scenario):
    """An exempt row from another content version is refused."""
    question = "Have you ever tasted Suzhou embroidery?"
    row = _non_factual_row(question)
    row["content_version_id"] = "cv_from_another_version"
    scenario["base"]["non_factual_claims"] = [row]
    _blocked("NON_FACTUAL_NOT_BOUND", lambda: _run_gate(scenario))


def test_clarification_without_anchor_support_is_refused(scenario):
    """A clarification term that no canonical excerpt supports is refused."""
    action = scenario["view"]["actions"][1]
    action["problem_summary"]["term"] = "procession"
    _blocked("TERM_LOCATION", lambda: _render(scenario))


def test_clarification_with_unknown_evidence_is_refused(scenario):
    action = scenario["view"]["actions"][1]
    action["evidence_ids"] = ["ev_not_in_the_pack"]
    _blocked("UNKNOWN_EVIDENCE", lambda: _render(scenario))


def test_clarification_template_requires_keeping_the_original_wording(scenario):
    """The clarification template may never authorise a new fact."""
    rendered = json.loads(_render(scenario))
    clarify = next(a for a in rendered if a["type"] == "CLARIFY_TERM_FROM_EVIDENCE")
    template = clarify["template"].lower()
    assert "leave the term unchanged" in template
    assert "record a research gap" in template
    assert "do not add" in template
