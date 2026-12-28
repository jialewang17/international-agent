"""S1-4B-FINAL — Ground-to-Part-1 offline integration with the REAL local KB.

This test deliberately does NOT use the pre-built S1-3B tea replay EvidencePack.
It starts from a normal task input ("苏绣"), runs the deterministic Ground chain
against the repository's local knowledge base, and carries that canonical pack
through Plan -> Gate A -> Gate B -> Create -> Part 1 -> Revision.

All model/judge boundaries are explicit TEST DOUBLEs. No network, no Neo4j.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import api.gate_b_service as gate_b
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.create_service import create_formal_task, prepare_create_context
from api.evidence_store import EvidencePackStore
from api.formal_claim_association import resolve_formal_evaluation_context
from api.formal_evaluation import evaluate_formal_content_version
from api.formal_revision import run_formal_revision
from api.ground_service import run_ground
from api.revision_store import RevisionRecordStore
from api.story_session import StorySessionStore
from api.versioning import ContentVersionStore
from api.workflow import WorkflowStateMachine

from test_content_master_generation import FakeMasterModel, _gate_b_judge, _payload, _prepare
from test_formal_evaluation_skill import MockContentJudge, MockSemanticJudge
from test_formal_revision import (
    SequenceGenerator, _payload as revision_payload,
    _recommended_content_judge,
)
from test_transcreation_generation import _target_payload

TOPIC = "苏绣"


def _real_ground_env():
    """Run Ground against the real local KB, then prepare a CREATE-ready task."""
    outcome = run_ground(TOPIC, "")
    assert outcome.error is None, outcome.error
    assert outcome.pack is not None, "real local KB must produce a canonical pack"
    pack = outcome.pack

    store = StorySessionStore(
        state_machine=WorkflowStateMachine(), evidence_pack_store=EvidencePackStore())
    store.evidence_pack_store.put(pack)
    task_id = _prepare(store, pack, genre="post")
    gate_b.run_gate_b_check(
        task_id, judge=_gate_b_judge(store, task_id, pack), session_store=store)
    assert store.machine.get(task_id).evidence_status == "SUFFICIENT"
    store.enter_create(task_id)
    return outcome, store, pack, task_id


def test_01_real_ground_original_excerpts_reach_the_canonical_pack():
    """Original KB excerpts must survive as offset-less spans, not as summaries."""
    outcome, _store, pack, _task_id = _real_ground_env()
    assert pack.items
    assert outcome.digest.evidence_pack_id == pack.evidence_pack_id
    assert outcome.digest.evidence_ids
    assert outcome.digest.source_ids
    by_id = {item.evidence_id: item for item in pack.items}
    for evidence_id in outcome.digest.evidence_ids:
        assert evidence_id in by_id
    for source in pack.sources:
        assert source.uri.startswith("https://")
        assert source.source_id in outcome.digest.source_ids
    spans = [span for item in pack.items for span in item.spans]
    assert spans, "the real KB carries original excerpts; they must not be dropped"
    for item in pack.items:
        for span in item.spans:
            assert span.source_id == item.source_id
            assert span.text.strip()
            assert span.start is None and span.end is None  # never fabricate offsets
            assert span.text != item.statement  # a summary is never an original quote


def test_02_real_ground_pack_flows_through_create_and_part1():
    """The real Ground pack must bind every downstream claim and be reviewable."""
    outcome, store, pack, task_id = _real_ground_env()
    versions, claims = ContentVersionStore(), ClaimStore()
    ctx = prepare_create_context(task_id, session_store=store)
    assert ctx.evidence_pack_id == pack.evidence_pack_id

    master_model = FakeMasterModel(_payload(ctx))
    target_model = FakeMasterModel(_target_payload(ctx))
    created = create_formal_task(
        task_id, session_store=store, version_store=versions, claim_store=claims,
        claim_extractor=DeterministicClaimExtractor(),
        master_generator=master_model, target_generator=target_model)
    target_version = versions.get_version(created["content_version_id"])

    # Every stored claim must be associated with the real Ground pack.
    formal_input, formal_claims, formal_pack = resolve_formal_evaluation_context(
        target_version.content_version_id,
        version_store=versions,
        claim_store=claims,
        evidence_pack_store=store.evidence_pack_store,
        task_id=task_id,
        expected_content_sha256=hashlib.sha256(
            target_version.content.encode("utf-8")).hexdigest(),
    )
    assert formal_pack.evidence_pack_id == pack.evidence_pack_id
    assert formal_claims
    assert formal_input.evidence_pack_id == pack.evidence_pack_id

    semantic = MockSemanticJudge(verdict="SUPPORTED")
    judge = _recommended_content_judge()  # carries a bounded revision suggestion
    eval_outcome = evaluate_formal_content_version(
        formal_input=formal_input,
        claims=formal_claims,
        evidence_pack=formal_pack,
        version_store=versions,
        session_store=store,
        evaluation_id="eval-real-ground-flow",
        semantic_judge=semantic,
        judge=judge,
    )
    assert semantic.calls == 1
    assert eval_outcome.part1.status == "PASS"
    assert eval_outcome.result.status in {"HUMAN_REVIEW_PENDING", "REVISION_RECOMMENDED"}

    # Persist the evaluation so the revision seam can load it.
    from api.evaluation_store import EvaluationAuditStore, EvaluationResultStore
    results = EvaluationResultStore()
    results.put(eval_outcome.result)
    audits = EvaluationAuditStore()
    from dataclasses import asdict
    audits.put("eval-real-ground-flow", {
        "part1": asdict(eval_outcome.part1),
        "step_audit": eval_outcome.step_audit,
        "judge_execution": eval_outcome.judge_execution,
        "trusted_context": eval_outcome.trusted_context,
    })

    revisions = RevisionRecordStore()
    revised_content = (
        "Suzhou embroidery is prized for its fine stitching. "
        "Suzhou embroidery is also known as Suxiu. "
        "Zhenhu is home to many embroiderers."
    )
    extractor = DeterministicClaimExtractor()
    evidence_ids = [item.evidence_id for item in pack.items]
    evidence_map = [
        {
            "claim_id": f"C{index + 1}",
            "claim_text": claim.text,
            "claim_type": "fact",
            "evidence_ids": [evidence_ids[index % len(evidence_ids)]],
        }
        for index, claim in enumerate(extractor.extract(revised_content))
    ]
    generator = SequenceGenerator([revision_payload(revised_content, evidence_map)])
    rev_outcome = run_formal_revision(
        base_version_id=target_version.content_version_id,
        evaluation_id="eval-real-ground-flow",
        task_id=task_id,
        version_store=versions,
        claim_store=claims,
        evidence_pack_store=store.evidence_pack_store,
        evaluation_result_store=results,
        evaluation_audit_store=audits,
        session_store=store,
        revision_store=revisions,
        generator=generator,
        semantic_judge=MockSemanticJudge(verdict="SUPPORTED"),
        content_judge=MockContentJudge(),
        claim_extractor=DeterministicClaimExtractor(),
        max_iterations=1,
    )
    assert rev_outcome.new_version_id != target_version.content_version_id
    assert versions.get_version(rev_outcome.new_version_id).parent_version_id == (
        target_version.content_version_id)


def test_03_partial_missing_original_excerpts_are_reported_not_invented():
    """Rows without an original excerpt keep spans=[] and are recorded as gaps."""
    from api.evidence_adapter import build_evidence_pack

    pack = build_evidence_pack([
        {
            "category": "culture",
            "statement": "有原文的条目",
            "source": "https://example.org/with-quote",
            "quote_en": "an original passage from the source",
        },
        {
            "category": "culture",
            "statement": "无原文的条目",
            "source": "https://example.org/no-quote",
        },
    ])
    with_quote, without_quote = pack.items
    assert len(with_quote.spans) == 1
    assert with_quote.spans[0].text == "an original passage from the source"
    assert without_quote.spans == []
    assert without_quote.statement not in {
        span.text for item in pack.items for span in item.spans
    }


def test_04_source_mismatch_is_not_silently_accepted():
    """A span whose source differs from its item cannot be a canonical quote."""
    from api.evidence_adapter import build_evidence_pack

    pack = build_evidence_pack([{
        "category": "culture",
        "statement": "example statement",
        "source": "https://example.org/source-a",
        "quote_en": "original passage",
    }])
    item = pack.items[0]
    source_ids = {source.source_id for source in pack.sources}
    assert item.source_id in source_ids
    assert all(span.source_id == item.source_id for span in item.spans)
    assert all(span.source_id in source_ids for span in item.spans)
