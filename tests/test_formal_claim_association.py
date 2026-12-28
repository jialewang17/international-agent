"""S1-2: formal Claim <-> candidate evidence_map association and input tests.

All data is offline. The "live replay" fixtures copy the real Suzhou master /
target content, candidate evidence_map rows, canonical EvidencePack and Claim
IDs saved by the S1-1E final LIVE run. No model or Neo4j call is made.
"""
from __future__ import annotations

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

import api.formal_claim_association as fca
from api import main as api_main
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore
from api.evaluation_store import EvaluationResultStore
from api.evidence_store import EvidencePackStore
from api.formal_claim_association import (
    CANDIDATE_LINKED,
    NOT_EVALUATED,
    NOT_VERIFIED,
    PENDING_REVIEW,
    FormalClaimAssociationError,
    build_claim_evidence_association,
    prepare_formal_evaluation_input,
    read_formal_claim_association,
    resolve_formal_evaluation_context,
)
from api.schemas import (
    Claim,
    ContentVersion,
    EvidenceItem,
    EvidencePack,
    EvidenceSpan,
    Source,
)
from api.versioning import ContentVersionStore
from tools.generation_support import _claim_text_locates

LIVE_PACK_ID = "ep_a6c04f7cc3563be348633677"
LIVE_TASK_ID = "cf53d9c0-f6f6-4aa2-b4f9-79279ec1c3fc"
LIVE_MASTER_CONTENT = (
    "四大名绣之一：苏绣的工艺与非遗身份\n\n"
    "苏绣为苏州刺绣之简称，以产生之地命名，历史上曾广泛存在于苏州城乡，"
    "是苏州地区最具代表性的工艺美术。\n\n"
    "苏州刺绣简称苏绣，在我国工艺美术发展史上占有重要地位，"
    "与粤绣、湘绣、蜀绣合称为中国“四大名绣”。\n\n"
    "苏绣已列入国家级非物质文化遗产代表性项目名录，项目编号Ⅶ-18，"
    "类别传统美术，申报地区江苏省苏州市，公布时间2006年第一批。"
)
LIVE_TARGET_CONTENT = (
    "Ever heard of Su Embroidery (苏绣)? It's short for Suzhou embroidery — "
    "named after Suzhou, the city where it originated. Historically practiced "
    "across both urban and rural Suzhou, it's the most representative craft "
    "art of the region.\n\n"
    "Su Embroidery holds an important place in China's craft art history. "
    "Along with Yue, Xiang, and Shu embroidery, the four are collectively "
    "known as China's \"Four Great Embroideries\" (四大名绣).\n\n"
    "In 2006, Su Embroidery was listed in China's National Representative "
    "List of Intangible Cultural Heritage — first batch, category: traditional "
    "arts, project number Ⅶ-18, submitted by Suzhou, Jiangsu Province."
)
LIVE_MASTER_CLAIM_IDS = [
    "clm_1a0a86ec6dd014133748faa5b9d7a2c93523a87357955d7b41677ce64dc076aa",
    "clm_3342ba98513eed18089c9215591ca0f8ad4365326baa66cd87b074bd666e48f6",
    "clm_3c6b1e442d3467449db868cd4348746c563b8f6cd8b805866dafb32f27fe1ba6",
    "clm_09f01c02488b85e5219432bb1b65034d8c617e08c635fdb6e73ea2f6bc7b0595",
]
LIVE_TARGET_CLAIM_IDS = [
    "clm_d0badcd848c398597951fe931887480454830ce79cefc94cd32a511621e11c93",
    "clm_b32266c0b6a508391d4ae4116e8f7f14b5073f964e396a6719c796ad1b0d83db",
    "clm_a17c1d733e62a87774742d4f3670d6b22e6af438da4be2517de2ee0d7374676c",
    "clm_eb8f273843cb0639529169f8600a5126c1ce50812b6a7f5fd790f7a18a51bcdf",
    "clm_05a9ffcbaec2cf0e241289d1e6f3aa5899cfd6d4b2e7ddf18fb53cf9c17baebe",
    "clm_7fae3eba2a08fc83186fa8777331943928489134c1f48f3a112200205a770e3e",
]
LIVE_MASTER_EVIDENCE_MAP = [
    {
        "claim_id": "C1",
        "claim_text": "苏绣为苏州刺绣之简称，以产生之地命名，历史上曾广泛存在于苏州城乡，"
        "是苏州地区最具代表性的工艺美术。",
        "claim_type": "fact",
        "evidence_ids": ["ev_4be9e13cbe96577ccfa80fcc"],
        "support_status": "NOT_EVALUATED",
    },
    {
        "claim_id": "C2",
        "claim_text": "苏州刺绣简称苏绣，在我国工艺美术发展史上占有重要地位，"
        "与粤绣、湘绣、蜀绣合称为中国“四大名绣”。",
        "claim_type": "fact",
        "evidence_ids": ["ev_0182bb9eed73d06bdc1c4189"],
        "support_status": "NOT_EVALUATED",
    },
    {
        "claim_id": "C3",
        "claim_text": "苏绣已列入国家级非物质文化遗产代表性项目名录，项目编号Ⅶ-18，"
        "类别传统美术，申报地区江苏省苏州市，公布时间2006年第一批。",
        "claim_type": "fact",
        "evidence_ids": ["ev_88d8830c302777d6054a5363"],
        "support_status": "NOT_EVALUATED",
    },
]
LIVE_TARGET_EVIDENCE_MAP = [
    {
        "claim_id": "C1",
        "claim_text": "It's short for Suzhou embroidery — named after Suzhou, "
        "the city where it originated. Historically practiced across both urban "
        "and rural Suzhou, it's the most representative craft art of the region.",
        "claim_type": "fact",
        "evidence_ids": ["ev_4be9e13cbe96577ccfa80fcc"],
        "support_status": "NOT_EVALUATED",
    },
    {
        "claim_id": "C2",
        "claim_text": "Su Embroidery holds an important place in China's craft "
        "art history. Along with Yue, Xiang, and Shu embroidery, the four are "
        "collectively known as China's \"Four Great Embroideries\" (四大名绣).",
        "claim_type": "fact",
        "evidence_ids": ["ev_0182bb9eed73d06bdc1c4189"],
        "support_status": "NOT_EVALUATED",
    },
    {
        "claim_id": "C3",
        "claim_text": "In 2006, Su Embroidery was listed in China's National "
        "Representative List of Intangible Cultural Heritage — first batch, "
        "category: traditional arts, project number Ⅶ-18, submitted by Suzhou, "
        "Jiangsu Province.",
        "claim_type": "fact",
        "evidence_ids": ["ev_88d8830c302777d6054a5363"],
        "support_status": "NOT_EVALUATED",
    },
]


def _live_pack() -> EvidencePack:
    return EvidencePack(
        evidence_pack_id=LIVE_PACK_ID,
        items=[
            EvidenceItem(
                evidence_id="ev_4be9e13cbe96577ccfa80fcc",
                source_id="src_23064deac47dd5250fd60df6",
                statement="苏绣为苏州刺绣之简称，以产生之地命名，历史上曾广泛存在于苏州城乡，"
                "是苏州地区最具代表性的工艺美术。",
                spans=[],
                category="culture",
            ),
            EvidenceItem(
                evidence_id="ev_0182bb9eed73d06bdc1c4189",
                source_id="src_59e35d25b31ba8f7a64281f0",
                statement="苏州刺绣简称苏绣，在我国工艺美术发展史上占有重要地位，"
                "与粤绣、湘绣、蜀绣合称为中国“四大名绣”。",
                spans=[],
                category="culture",
            ),
            EvidenceItem(
                evidence_id="ev_88d8830c302777d6054a5363",
                source_id="src_23064deac47dd5250fd60df6",
                statement="苏绣已列入国家级非物质文化遗产代表性项目名录，项目编号Ⅶ-18，"
                "类别传统美术，申报地区江苏省苏州市，公布时间2006年第一批。",
                spans=[],
                category="culture",
            ),
        ],
        sources=[
            Source(
                source_id="src_23064deac47dd5250fd60df6",
                uri="https://www.ihchina.cn/project_details/13978/",
                title="",
                source_type="本地库",
            ),
            Source(
                source_id="src_59e35d25b31ba8f7a64281f0",
                uri="https://dfzb.suzhou.gov.cn/dfzb/szdq/201506/"
                "33cc064585a649d78d76af7e2ac86766.shtml",
                title="",
                source_type="本地库",
            ),
        ],
        status="ready",
    )


def _make_live_env(*, with_target=True):
    versions = ContentVersionStore()
    claims = ClaimStore()
    packs = EvidencePackStore()
    pack = _live_pack()
    packs.put(pack)
    extractor = DeterministicClaimExtractor()
    master_claims = extractor.extract(LIVE_MASTER_CONTENT)
    target_claims = extractor.extract(LIVE_TARGET_CONTENT)
    claims.put_many(LIVE_PACK_ID, master_claims)
    claims.put_many(LIVE_PACK_ID, target_claims)
    master = versions.create_initial_version(
        LIVE_TASK_ID,
        LIVE_MASTER_CONTENT,
        evidence_pack_id=LIVE_PACK_ID,
        claim_ids=[c.claim_id for c in master_claims],
        content_role="master",
        language="zh-CN",
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=deepcopy(LIVE_MASTER_EVIDENCE_MAP),
    )
    target = None
    if with_target:
        target = versions.create_initial_version(
            LIVE_TASK_ID,
            LIVE_TARGET_CONTENT,
            evidence_pack_id=LIVE_PACK_ID,
            claim_ids=[c.claim_id for c in target_claims],
            content_role="target",
            language="English",
            master_ref=master.content_version_id,
            plan_revision=1,
            genre="post",
            format="social_post",
            genre_output={},
            evidence_map=deepcopy(LIVE_TARGET_EVIDENCE_MAP),
        )
    return {
        "versions": versions,
        "claims": claims,
        "packs": packs,
        "pack": pack,
        "master": master,
        "target": target,
        "master_claims": master_claims,
        "target_claims": target_claims,
        "extractor": extractor,
    }


def _simple_pack(*, with_span=False):
    return EvidencePack(
        evidence_pack_id="ep_assoc_fixture",
        items=[
            EvidenceItem(
                evidence_id="ev_a",
                source_id="src_a",
                statement="Evidence A summary.",
                spans=(
                    [
                        EvidenceSpan(
                            span_id="span_a",
                            source_id="src_a",
                            text="Evidence A original sentence.",
                            start=0,
                            end=28,
                        )
                    ]
                    if with_span
                    else []
                ),
                category="test",
            ),
            EvidenceItem(
                evidence_id="ev_b",
                source_id="src_b",
                statement="Evidence B summary.",
                spans=[],
                category="test",
            ),
        ],
        sources=[
            Source(
                source_id="src_a",
                uri="https://example.org/a",
                title="Source A",
                source_type="test",
            ),
            Source(
                source_id="src_b",
                uri="https://example.org/b",
                title="",
                source_type="",
            ),
        ],
    )


def _make_simple(
    *,
    content="Alpha started in 2020. Beta grew fast. Is it real?",
    rows=None,
    content_role="target",
    extra_pack=None,
    pack=None,
    task_id="task-assoc-fixture",
    master=None,
    claim_ids=None,
):
    versions = ContentVersionStore()
    claims_store = ClaimStore()
    packs = EvidencePackStore()
    pack = pack or _simple_pack()
    packs.put(pack)
    if extra_pack is not None:
        packs.put(extra_pack)
    extracted = DeterministicClaimExtractor().extract(content)
    claims_store.put_many(pack.evidence_pack_id, extracted)
    version = versions.create_initial_version(
        task_id,
        content,
        evidence_pack_id=pack.evidence_pack_id,
        claim_ids=claim_ids
        if claim_ids is not None
        else [c.claim_id for c in extracted],
        content_role=content_role,
        language="English" if content_role == "target" else "zh-CN",
        master_ref=master.content_version_id if master is not None else None,
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=rows,
    )
    return {
        "versions": versions,
        "claims": claims_store,
        "packs": packs,
        "pack": pack,
        "version": version,
        "extracted": extracted,
    }


def _api_client(monkeypatch, env):
    evaluations = EvaluationResultStore()
    monkeypatch.setattr(api_main, "content_version_store", env["versions"])
    monkeypatch.setattr(api_main, "claim_store", env["claims"])
    monkeypatch.setattr(api_main, "evidence_pack_store", env["packs"])
    monkeypatch.setattr(api_main, "evaluation_result_store", evaluations)
    return TestClient(api_main.app), evaluations


# --------------------------------------------------------------------------- #
# 1. Live Suzhou replay
# --------------------------------------------------------------------------- #

def test_01_live_fixture_claim_ids_match_saved_run():
    ext = DeterministicClaimExtractor()
    assert [c.claim_id for c in ext.extract(LIVE_MASTER_CONTENT)] == LIVE_MASTER_CLAIM_IDS
    assert [c.claim_id for c in ext.extract(LIVE_TARGET_CONTENT)] == LIVE_TARGET_CLAIM_IDS


def test_02_live_master_association_keeps_title_pending_and_links_three_claims():
    env = _make_live_env()
    master_claims = env["claims"].get_many(
        LIVE_PACK_ID, env["master"].claim_ids
    )
    assoc = build_claim_evidence_association(
        env["master"], master_claims, env["pack"]
    )
    assert assoc.formal_claim_ids == tuple(LIVE_MASTER_CLAIM_IDS)
    assert len(assoc.claims) == 4 and len(assoc.candidate_references) == 3
    assert len(assoc.edges) == 3
    assert assoc.linked_claim_ids == tuple(LIVE_MASTER_CLAIM_IDS[1:])
    assert assoc.unlinked_claim_ids == (LIVE_MASTER_CLAIM_IDS[0],)
    title = assoc.claims[0]
    assert title["candidate_link_status"] == PENDING_REVIEW
    assert "LEADING_TITLE_LINE" in title["structural_flags"]
    assert "NO_CANDIDATE_REFERENCE" in title["pending_reasons"]
    assert title["candidate_evidence_ids"] == []
    for claim in assoc.claims[1:]:
        assert claim["candidate_link_status"] == CANDIDATE_LINKED
        assert len(claim["candidate_evidence_ids"]) == 1
        assert claim["claim_store_evidence_ids"] == []
        assert claim["semantic_support_status"] == NOT_EVALUATED
    for row in assoc.candidate_references:
        assert row["row_status"] == CANDIDATE_LINKED
        assert len(row["mapped_formal_claim_ids"]) == 1
        assert row["candidate_claim_id"].startswith("C")
        assert row["support_status"] == NOT_EVALUATED
    assert assoc.claim_evidence_association_status == NOT_EVALUATED
    assert assoc.semantic_support_status == NOT_EVALUATED
    assert assoc.original_source_verification_status == NOT_VERIFIED
    assert assoc.human_review == "PENDING"


def test_03_live_target_association_is_many_to_many_and_question_pending():
    env = _make_live_env()
    target_claims = env["claims"].get_many(
        LIVE_PACK_ID, env["target"].claim_ids
    )
    assoc = build_claim_evidence_association(
        env["target"], target_claims, env["pack"]
    )
    assert assoc.formal_claim_ids == tuple(LIVE_TARGET_CLAIM_IDS)
    assert len(assoc.claims) == 6 and len(assoc.edges) == 5
    assert assoc.linked_claim_ids == tuple(LIVE_TARGET_CLAIM_IDS[1:])
    assert assoc.unlinked_claim_ids == (LIVE_TARGET_CLAIM_IDS[0],)
    question = assoc.claims[0]
    assert "QUESTION_FORM" in question["structural_flags"]
    assert question["candidate_link_status"] == PENDING_REVIEW
    by_candidate: dict[str, list[str]] = {}
    for row in assoc.candidate_references:
        by_candidate[row["candidate_claim_id"]] = row["mapped_formal_claim_ids"]
    assert by_candidate["C1"] == LIVE_TARGET_CLAIM_IDS[1:3]
    assert by_candidate["C2"] == LIVE_TARGET_CLAIM_IDS[3:5]
    assert by_candidate["C3"] == LIVE_TARGET_CLAIM_IDS[5:6]
    for claim in assoc.claims[1:]:
        assert claim["candidate_link_status"] == CANDIDATE_LINKED
        assert len(claim["candidate_evidence_ids"]) == 1
        assert claim["candidate_evidence_ids"][0].startswith("ev_")
        assert claim["semantic_support_status"] == NOT_EVALUATED
    # Candidate row local IDs remain candidate IDs, never clm_ IDs.
    assert {r["candidate_claim_id"] for r in assoc.candidate_references} == {
        "C1", "C2", "C3"
    }
    for edge in assoc.edges:
        assert edge["formal_claim_id"] in LIVE_TARGET_CLAIM_IDS
        assert edge["candidate_claim_id"] in {"C1", "C2", "C3"}
        assert edge["support_status"] == NOT_EVALUATED
        assert edge["link_basis"] == "SOURCE_SPAN_OVERLAP"


def test_04_live_original_spans_missing_never_fabricated_from_statement():
    env = _make_live_env()
    for version, role in (
        (env["master"], "master"),
        (env["target"], "target"),
    ):
        claims = env["claims"].get_many(LIVE_PACK_ID, version.claim_ids)
        assoc = build_claim_evidence_association(version, claims, env["pack"])
        assert len(assoc.evidence_provenance) == 3
        for entry in assoc.evidence_provenance:
            assert entry["original_span_available"] is False
            assert entry["original_span_status"] == "ORIGINAL_SPAN_MISSING"
            assert entry["original_spans"] == []
            assert entry["evidence_statement_present"] is True
            assert entry["evidence_statement_role"] == (
                "EVIDENCE_SUMMARY_NOT_ORIGINAL_QUOTE"
            )
            assert "quote_original" not in entry
            assert entry["evidence_existence_status"] == "IN_CANONICAL_PACK"
            assert entry["source_binding_status"] == "SOURCE_PRESENT"
            assert entry["source_locator"]
            assert entry["semantic_support_status"] == NOT_EVALUATED
            assert entry["original_source_verification"] == NOT_VERIFIED


def test_05_live_chinese_and_english_claims_never_mix_across_versions():
    env = _make_live_env()
    master_assoc = build_claim_evidence_association(
        env["master"],
        env["claims"].get_many(LIVE_PACK_ID, env["master"].claim_ids),
        env["pack"],
    )
    target_assoc = build_claim_evidence_association(
        env["target"],
        env["claims"].get_many(LIVE_PACK_ID, env["target"].claim_ids),
        env["pack"],
    )
    assert not set(master_assoc.formal_claim_ids) & set(target_assoc.formal_claim_ids)
    assert set(master_assoc.formal_claim_ids) == set(LIVE_MASTER_CLAIM_IDS)
    assert set(target_assoc.formal_claim_ids) == set(LIVE_TARGET_CLAIM_IDS)
    for assoc, version_ids in (
        (master_assoc, LIVE_MASTER_CLAIM_IDS),
        (target_assoc, LIVE_TARGET_CLAIM_IDS),
    ):
        assert {c["claim_id"] for c in assoc.claims} == set(version_ids)
        assert {e["formal_claim_id"] for e in assoc.edges} <= set(version_ids)
        # Candidate IDs are not formal Claim IDs.
        assert not {r["candidate_claim_id"] for r in assoc.candidate_references} & set(
            version_ids
        )
        assert all(
            eid
            in {i.evidence_id for i in env["pack"].items}
            for c in assoc.claims
            for eid in c["candidate_evidence_ids"]
        )


# --------------------------------------------------------------------------- #
# 2. Associations: many-to-many, pending, boundaries
# --------------------------------------------------------------------------- #

def test_06_one_candidate_row_maps_multiple_claims_and_multiple_evidence():
    rows = [
        {
            "claim_id": "C1",
            "claim_text": "Alpha started in 2020. Beta grew fast.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a", "ev_b"],
        },
        {
            "claim_id": "C2",
            "claim_text": "Alpha started in 2020.",
            "claim_type": "fact",
            "evidence_ids": ["ev_b"],
        },
    ]
    env = _make_simple(rows=rows)
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    assert len(assoc.claims) == 3  # third sentence "Is it real?" has no row
    row0 = assoc.candidate_references[0]
    assert row0["row_status"] == CANDIDATE_LINKED
    assert len(row0["mapped_formal_claim_ids"]) == 2
    assert row0["valid_evidence_ids"] == ["ev_a", "ev_b"]
    claim_a = assoc.claims[0]
    assert claim_a["candidate_link_status"] == CANDIDATE_LINKED
    assert claim_a["candidate_evidence_ids"] == ["ev_a", "ev_b"]
    assert len(claim_a["linked_candidate_refs"]) == 2  # C1 + C2 rows
    claim_b = assoc.claims[1]
    assert claim_b["candidate_evidence_ids"] == ["ev_a", "ev_b"]
    # one candidate ref -> 2 claim edges; second row also links claim A
    assert len(assoc.edges) == 3
    assert len({e["edge_id"] for e in assoc.edges}) == 3
    # third sentence: question, no candidate row -> pending with all preserved
    assert assoc.claims[2]["candidate_link_status"] == PENDING_REVIEW
    assert "NO_CANDIDATE_REFERENCE" in assoc.claims[2]["pending_reasons"]
    assert len(assoc.unlinked_claim_ids) == 1


def test_07_unknown_or_other_pack_evidence_is_not_linked():
    foreign_pack = EvidencePack(
        evidence_pack_id="ep_other_task",
        items=[
            EvidenceItem(
                evidence_id="ev_foreign",
                source_id="src_foreign",
                statement="Other task evidence.",
                spans=[],
            )
        ],
        sources=[Source(source_id="src_foreign", uri="https://example.org/f")],
    )
    rows = [
        {
            "claim_id": "C1",
            "claim_text": "Alpha started in 2020.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a", "ev_foreign"],
        }
    ]
    env = _make_simple(rows=rows, extra_pack=foreign_pack)
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    row = assoc.candidate_references[0]
    assert row["row_status"] == PENDING_REVIEW
    assert "EVIDENCE_ID_OUTSIDE_CANONICAL_PACK" in row["pending_reasons"]
    assert row["valid_evidence_ids"] == ["ev_a"]
    assert row["unresolved_evidence_ids"] == ["ev_foreign"]
    assert row["mapped_formal_claim_ids"] == [env["extracted"][0].claim_id]
    claim = assoc.claims[0]
    assert claim["candidate_link_status"] == PENDING_REVIEW
    assert "CANDIDATE_REFERENCE_PENDING_REVIEW" in claim["pending_reasons"]
    assert claim["candidate_evidence_ids"] == []
    assert assoc.edges == ()
    assert len(assoc.out_of_pack_evidence_refs) == 1
    assert assoc.out_of_pack_evidence_refs[0]["evidence_id"] == "ev_foreign"
    assert all(
        p["evidence_id"] != "ev_foreign" for p in assoc.evidence_provenance
    )
    assert len(assoc.evidence_provenance) == 2  # only canonical pack items


def test_08_candidate_row_boundary_and_unlocated_are_pending_not_dropped():
    rows = [
        {
            "claim_id": "C1",
            "claim_text": "2020",  # exact substring exists, valid token boundary
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        },
        {
            "claim_id": "C2",
            "claim_text": "fast. Alpha",  # spans sentence boundary? check locator
            "claim_type": "fact",
            "evidence_ids": ["ev_b"],
        },
        {
            "claim_id": "C3",
            "claim_text": "not present text",
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        },
    ]
    env = _make_simple(rows=rows)
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    assert len(assoc.claims) == len(env["version"].claim_ids)
    assert len(assoc.candidate_references) == 3
    # "2020" is only a partial fragment of a formal sentence: retained, but
    # never force-linked as a reliable candidate association.
    row_fragment = assoc.candidate_references[0]
    assert row_fragment["row_status"] == PENDING_REVIEW
    assert "PARTIAL_CLAIM_SPAN_OVERLAP" in row_fragment["pending_reasons"]
    assert row_fragment["mapped_formal_claim_ids"] == []
    assert row_fragment["partial_overlap_claim_ids"] == [env["extracted"][0].claim_id]
    claim0 = assoc.claims[0]
    assert claim0["candidate_link_status"] == PENDING_REVIEW
    assert "PARTIAL_CANDIDATE_SPAN_ONLY" in claim0["pending_reasons"]
    assert claim0["candidate_evidence_ids"] == []
    assert assoc.edges == ()
    row_unlocated = assoc.candidate_references[2]
    assert row_unlocated["row_status"] == PENDING_REVIEW
    assert "CLAIM_TEXT_UNLOCATED" in row_unlocated["pending_reasons"]
    assert row_unlocated["mapped_formal_claim_ids"] == []
    assert {r["row_index"] for r in assoc.unresolved_candidate_rows} == {0, 1, 2}
    assert len(assoc.claims) == 3 and all(
        c["semantic_support_status"] == NOT_EVALUATED for c in assoc.claims
    )
    assert all(c["candidate_link_status"] == PENDING_REVIEW for c in assoc.claims)


def test_08b_re_punctuated_compound_quote_is_pending_not_force_linked():
    env = _make_simple(
        content="Alpha started in 2020, and beta grew fast. Is it real?",
        rows=[
            {
                "claim_id": "C1",
                "claim_text": "Alpha started in 2020.",
                "claim_type": "fact",
                "evidence_ids": ["ev_a"],
            }
        ],
    )
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    row = assoc.candidate_references[0]
    assert row["row_status"] == PENDING_REVIEW
    assert "PARTIAL_CLAIM_SPAN_OVERLAP" in row["pending_reasons"]
    assert row["mapped_formal_claim_ids"] == []
    assert assoc.edges == ()
    assert assoc.claims[0]["candidate_link_status"] == PENDING_REVIEW


def test_09_punctuation_tolerance_is_boundary_safe_for_numbers_and_latin():
    # "6." must not locate inside "2006.". "art." must not locate inside "start".
    assert not _claim_text_locates("registered in 2006.", "6.")
    assert not _claim_text_locates("start here", "art.")
    rows = [
        {
            "claim_id": "C1",
            "claim_text": "registered in 6.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        },
        {
            "claim_id": "C2",
            "claim_text": "art.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        },
    ]
    env = _make_simple(
        content="It registered in 2006. The start is here. Is it real?",
        rows=rows,
    )
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    assert all(
        r["row_status"] == PENDING_REVIEW
        and "CLAIM_TEXT_UNLOCATED" in r["pending_reasons"]
        for r in assoc.candidate_references
    )
    # Sentence-final punctuation tolerance still links a real sentence prefix.
    rows_ok = [
        {
            "claim_id": "C1",
            "claim_text": "It registered in 2006.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        }
    ]
    env2 = _make_simple(
        content="It registered in 2006. The start is here. Is it real?",
        rows=rows_ok,
    )
    assoc2 = build_claim_evidence_association(
        env2["version"], env2["extracted"], env2["pack"]
    )
    assert assoc2.candidate_references[0]["row_status"] == CANDIDATE_LINKED
    assert assoc2.claims[0]["candidate_link_status"] == CANDIDATE_LINKED


def test_10_duplicate_candidate_claim_ids_become_pending():
    rows = [
        {
            "claim_id": "C1",
            "claim_text": "Alpha started in 2020.",
            "claim_type": "fact",
            "evidence_ids": ["ev_a"],
        },
        {
            "claim_id": "C1",
            "claim_text": "Beta grew fast.",
            "claim_type": "fact",
            "evidence_ids": ["ev_b"],
        },
    ]
    env = _make_simple(rows=rows)
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    assert assoc.candidate_references[0]["row_status"] == CANDIDATE_LINKED
    dup = assoc.candidate_references[1]
    assert dup["row_status"] == PENDING_REVIEW
    assert "DUPLICATE_CANDIDATE_CLAIM_ID" in dup["pending_reasons"]
    assert assoc.claims[1]["candidate_link_status"] == PENDING_REVIEW
    assert assoc.edges and all(
        e["candidate_claim_id"] == "C1" for e in assoc.edges
    )


def test_11_span_fixture_original_span_available_but_never_verified():
    pack = _simple_pack(with_span=True)
    # Wrong-source span must be ignored, not treated as original evidence.
    pack.items[1].spans = [
        EvidenceSpan(
            span_id="span_wrong",
            source_id="src_a",
            text="Cross-source text must not match item source src_b.",
            start=0,
            end=10,
        )
    ]
    env = _make_simple(
        rows=[
            {
                "claim_id": "C1",
                "claim_text": "Alpha started in 2020.",
                "claim_type": "fact",
                "evidence_ids": ["ev_a"],
            }
        ],
        pack=pack,
    )
    assoc = build_claim_evidence_association(
        env["version"], env["extracted"], env["pack"]
    )
    prov = {p["evidence_id"]: p for p in assoc.evidence_provenance}
    ev_a = prov["ev_a"]
    assert ev_a["original_span_available"] is True
    assert ev_a["original_span_status"] == "ORIGINAL_SPAN_AVAILABLE"
    assert ev_a["original_spans"][0]["text"] == "Evidence A original sentence."
    assert ev_a["source_binding_status"] == "SOURCE_PRESENT"
    assert ev_a["source_locator"] == "https://example.org/a"
    # Even with an actual span, semantic/source status stays unevaluated.
    assert ev_a["semantic_support_status"] == NOT_EVALUATED
    assert ev_a["original_source_verification"] == NOT_VERIFIED
    ev_b = prov["ev_b"]
    assert ev_b["original_span_available"] is False
    assert ev_b["original_spans"] == []
    assert assoc.claims[0]["semantic_support_status"] == NOT_EVALUATED


def test_12_pack_identity_mismatch_fails_closed():
    env = _make_simple(rows=[])
    other = _simple_pack()
    other = other.model_copy(update={"evidence_pack_id": "ep_different"})
    with pytest.raises(FormalClaimAssociationError) as exc:
        build_claim_evidence_association(
            env["version"], env["extracted"], other
        )
    assert exc.value.code == "EVIDENCE_PACK_MISMATCH"


def test_13_association_is_deterministic_on_replay():
    env = _make_live_env()
    claims = env["claims"].get_many(LIVE_PACK_ID, env["target"].claim_ids)
    first = build_claim_evidence_association(env["target"], claims, env["pack"])
    second = build_claim_evidence_association(env["target"], claims, env["pack"])
    assert first == second
    assert first == second
    # No new version or Claim snapshot was created by association.
    assert len(env["claims"]) == 10
    assert len(env["versions"].get_history(LIVE_TASK_ID)) == 2


# --------------------------------------------------------------------------- #
# 3. Trusted evaluation input resolver
# --------------------------------------------------------------------------- #

def test_14_evaluation_input_for_live_master_and_target():
    env = _make_live_env()
    master_input, master_claims, master_pack = resolve_formal_evaluation_context(
        env["master"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=LIVE_TASK_ID,
    )
    assert master_input.input_status == "ASSEMBLED_NOT_EVALUATED"
    assert master_input.content_role == "master"
    assert master_input.plan_revision == 1
    assert master_input.evidence_pack_id == LIVE_PACK_ID
    assert master_input.master_target_link_status == "MASTER_LINKED_TO_TARGET"
    assert master_input.linked_target_version_ids == (
        env["target"].content_version_id,
    )
    assert len(master_claims) == 4 and master_pack.evidence_pack_id == LIVE_PACK_ID
    assert master_input.canonical_evidence_pack["evidence_pack_id"] == LIVE_PACK_ID
    assert len(master_input.claim_association.claims) == 4
    assert master_input.human_review == "PENDING"
    assert master_input.semantic_support_status == NOT_EVALUATED

    target_input = prepare_formal_evaluation_input(
        env["target"].content_version_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
        task_id=LIVE_TASK_ID,
    )
    assert target_input.content_role == "target"
    assert target_input.language == "English"
    assert target_input.master_ref == env["master"].content_version_id
    assert target_input.master_target_link_status == "TARGET_LINKED_TO_MASTER"
    assert target_input.master_version_id == env["master"].content_version_id
    assert target_input.linked_target_version_ids == ()
    assert len(target_input.claim_association.claims) == 6
    assert all(
        p["original_span_available"] is False
        for p in target_input.claim_association.evidence_provenance
    )
    assert target_input.claim_association.unlinked_claim_ids == (
        LIVE_TARGET_CLAIM_IDS[0],
    )


def test_15_resolver_rejects_wrong_task_wrong_digest_and_missing_pack():
    env = _make_live_env()
    target_id = env["target"].content_version_id

    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            target_id,
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
            task_id="other-task",
        )
    assert exc.value.code == "TASK_MISMATCH"

    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            target_id,
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
            expected_content_sha256="0" * 64,
        )
    assert exc.value.code == "CONTENT_SHA_MISMATCH"

    empty_packs = EvidencePackStore()
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            target_id,
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=empty_packs,
        )
    assert exc.value.code == "EVIDENCE_PACK_MISSING"

    missing_claims = ClaimStore()
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            target_id,
            version_store=env["versions"],
            claim_store=missing_claims,
            evidence_pack_store=env["packs"],
        )
    assert exc.value.code == "CLAIMS_UNAVAILABLE"

    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            "unknown-version",
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
        )
    assert exc.value.code == "VERSION_NOT_FOUND"

    # Resolver is read-only on success as well.
    before = (
        len(env["versions"].get_history(LIVE_TASK_ID)),
        len(env["claims"]),
        len(env["packs"]),
    )
    prepare_formal_evaluation_input(
        target_id,
        version_store=env["versions"],
        claim_store=env["claims"],
        evidence_pack_store=env["packs"],
    )
    assert before == (
        len(env["versions"].get_history(LIVE_TASK_ID)),
        len(env["claims"]),
        len(env["packs"]),
    )


def test_16_resolver_rejects_mixed_language_claims_on_wrong_version():
    env = _make_live_env()
    versions = env["versions"]
    claims = env["claims"]
    # A version whose Claim IDs were swapped to the other language's Claim set.
    mixed = versions.create_initial_version(
        LIVE_TASK_ID,
        LIVE_TARGET_CONTENT,
        evidence_pack_id=LIVE_PACK_ID,
        claim_ids=list(LIVE_MASTER_CLAIM_IDS),
        content_role="target",
        language="English",
        master_ref=env["master"].content_version_id,
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=deepcopy(LIVE_TARGET_EVIDENCE_MAP),
    )
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            mixed.content_version_id,
            version_store=versions,
            claim_store=claims,
            evidence_pack_store=env["packs"],
        )
    assert exc.value.code == "CLAIM_VERSION_MISMATCH"
    # Coverage path for formal versions fails closed the same way.
    with pytest.raises(FormalClaimAssociationError) as exc2:
        read_formal_claim_association(
            content_version_id=mixed.content_version_id,
            version_store=versions,
            claim_store=claims,
            evidence_pack_store=env["packs"],
        )
    assert exc2.value.code == "CLAIM_VERSION_MISMATCH"


def test_17_resolver_checks_master_target_link_integrity():
    versions = ContentVersionStore()
    claims = ClaimStore()
    packs = EvidencePackStore()
    pack = _simple_pack()
    packs.put(pack)
    ext = DeterministicClaimExtractor()
    extracted = ext.extract("Alpha started in 2020. Beta grew fast. Is it real?")
    claims.put_many(pack.evidence_pack_id, extracted)
    ids = [c.claim_id for c in extracted]

    # target without master_ref
    orphan = versions.create_initial_version(
        "task-link", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="target", language="English", master_ref=None,
        plan_revision=1,
    )
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            orphan.content_version_id, version_store=versions,
            claim_store=claims, evidence_pack_store=packs,
        )
    assert exc.value.code == "MASTER_LINK_MISSING"

    # target pointing at an unknown master
    dangling = versions.create_initial_version(
        "task-link", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="target", language="English", master_ref="no-such-master",
        plan_revision=1,
    )
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            dangling.content_version_id, version_store=versions,
            claim_store=claims, evidence_pack_store=packs,
        )
    assert exc.value.code == "MASTER_LINK_INVALID"

    # master with mismatched plan revision referenced by target
    master_rev2 = versions.create_initial_version(
        "task-link", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="master", language="zh-CN", plan_revision=2,
    )
    target_rev1 = versions.create_initial_version(
        "task-link", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="target", language="English",
        master_ref=master_rev2.content_version_id,
        plan_revision=1,
    )
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            target_rev1.content_version_id, version_store=versions,
            claim_store=claims, evidence_pack_store=packs,
        )
    assert exc.value.code == "MASTER_LINK_INVALID"

    # master whose recorded target has a different plan revision
    master_rev1 = versions.create_initial_version(
        "task-link-2", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="master", language="zh-CN", plan_revision=1,
    )
    versions.create_initial_version(
        "task-link-2", "Alpha started in 2020. Beta grew fast. Is it real?",
        evidence_pack_id=pack.evidence_pack_id, claim_ids=ids,
        content_role="target", language="English",
        master_ref=master_rev1.content_version_id,
        plan_revision=9,
    )
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            master_rev1.content_version_id, version_store=versions,
            claim_store=claims, evidence_pack_store=packs,
        )
    assert exc.value.code == "MASTER_TARGET_LINK_INVALID"


def test_18_resolver_detects_change_during_association(monkeypatch):
    env = _make_live_env()
    original = fca.build_claim_evidence_association
    state = {"done": False}

    def mutate_after(*args, **kwargs):
        result = original(*args, **kwargs)
        if not state["done"]:
            state["done"] = True
            env["target"].content += "\n\nLate mutation."
        return result

    monkeypatch.setattr(fca, "build_claim_evidence_association", mutate_after)
    with pytest.raises(FormalClaimAssociationError) as exc:
        prepare_formal_evaluation_input(
            env["target"].content_version_id,
            version_store=env["versions"],
            claim_store=env["claims"],
            evidence_pack_store=env["packs"],
        )
    assert exc.value.code == "CONTENT_STALE"


# --------------------------------------------------------------------------- #
# 4. Existing HTTP evaluation / coverage integration
# --------------------------------------------------------------------------- #

def test_19_evaluation_run_formal_returns_input_and_keeps_part1_blocked(monkeypatch):
    env = _make_live_env()
    client, evaluations = _api_client(monkeypatch, env)

    response = client.post(
        "/api/evaluations/run",
        json={
            "content_version_id": env["target"].content_version_id,
            "task_id": LIVE_TASK_ID,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    data = body["data"]
    # Candidate associations must never turn Part 1 into a PASS: formal Claims
    # have no verified ClaimStore evidence bindings, so Part 1 stays blocked.
    assert data["status"] == "RETURN_TO_PART1"
    assert data["return_to_part1"] is True
    assert data["dimensions"] == []
    assert data["scores"] == {}
    assert data["overall_score"] is None
    assert data["human_review"] == "PENDING"
    assert len(data["claim_traces"]) == 6
    # S1-3A/S1-3B: formal Part 1 consumes candidate association + provenance.
    # QUESTION_FORM is only a structural flag. Without a semantic judge it
    # cannot be classified, so it stays pending verification instead of being
    # auto-exempted; the five factual claims remain pending because original
    # EvidenceSpan text is missing (never auto-verified).
    assert data["claim_traces"][0]["status"] in {
        "pending_verification",
        "missing_evidence",
    }
    assert all(
        t["status"] == "pending_verification"
        for t in data["claim_traces"][1:]
    )
    assert "ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION" in " ".join(data["issues"])
    assert "QUESTION_CLASSIFICATION_PENDING" in " ".join(data["issues"])
    assert body["part1"]["status"] == "BLOCKED"
    assert body["part1"]["non_factual_claim_ids"] == []
    question_claim = body["part1"]["claims"][0]
    assert question_claim["claim_id"] == LIVE_TARGET_CLAIM_IDS[0]
    assert question_claim["claim_class"] == "FACTUAL_CLAIM"
    assert question_claim["question_classification"] == "PENDING_VERIFICATION"
    assert question_claim["claim_gate_status"] == "BLOCKED"
    assert "QUESTION_CLASSIFICATION_PENDING" in question_claim["blocking_reasons"]
    assert all(
        c["original_span_status"] == "ORIGINAL_SPAN_MISSING"
        for c in body["part1"]["claims"][1:]
    )
    assert all(
        c["semantic_support_status"] == "NOT_EVALUATED"
        for c in body["part1"]["claims"]
    )
    assert body["step_audit"]["verdict"] == "BLOCKED"
    assert body["step_audit"]["steps"][0]["status"] == "BLOCKED"
    assert body["step_audit"]["not_run"] == ["E01", "E02", "E03", "E04", "E05"]
    assert body["judge_execution"]["judge_called"] is False
    assert body["judge_execution"]["model_calls"] == 0

    inp = body["evaluation_input"]
    assert inp["input_status"] == "ASSEMBLED_NOT_EVALUATED"
    assert inp["task_id"] == LIVE_TASK_ID
    assert inp["content_version_id"] == env["target"].content_version_id
    assert inp["content_role"] == "target"
    assert inp["language"] == "English"
    assert inp["plan_revision"] == 1
    assert inp["master_target_link_status"] == "TARGET_LINKED_TO_MASTER"
    assert inp["master_version_id"] == env["master"].content_version_id
    assert inp["evidence_pack_id"] == LIVE_PACK_ID
    assert inp["canonical_evidence_pack"]["evidence_pack_id"] == LIVE_PACK_ID
    assoc = inp["claim_association"]
    assert len(assoc["claims"]) == 6
    assert len(assoc["edges"]) == 5
    assert assoc["unlinked_claim_ids"] == [LIVE_TARGET_CLAIM_IDS[0]]
    assert all(
        p["original_span_available"] is False
        for p in assoc["evidence_provenance"]
    )
    assert len(evaluations) == 1
    # Re-reading stores must not have mutated versions/claims/packs.
    assert len(env["versions"].get_history(LIVE_TASK_ID)) == 2


def test_20_evaluation_run_formal_rejects_stale_and_cross_task(monkeypatch):
    env = _make_live_env()
    client, evaluations = _api_client(monkeypatch, env)
    target_id = env["target"].content_version_id

    wrong_task = client.post(
        "/api/evaluations/run",
        json={"content_version_id": target_id, "task_id": "other-task"},
    )
    assert wrong_task.status_code == 409

    wrong_sha = client.post(
        "/api/evaluations/run",
        json={"content_version_id": target_id, "expected_content_sha256": "f" * 64},
    )
    assert wrong_sha.status_code == 409
    assert "CONTENT_SHA_MISMATCH" in wrong_sha.text

    mixed = env["versions"].create_initial_version(
        LIVE_TASK_ID,
        LIVE_TARGET_CONTENT,
        evidence_pack_id=LIVE_PACK_ID,
        claim_ids=list(LIVE_MASTER_CLAIM_IDS),
        content_role="target",
        language="English",
        master_ref=env["master"].content_version_id,
        plan_revision=1,
        genre="post",
        format="social_post",
        evidence_map=deepcopy(LIVE_TARGET_EVIDENCE_MAP),
    )
    mixed_resp = client.post(
        "/api/evaluations/run",
        json={"content_version_id": mixed.content_version_id},
    )
    assert mixed_resp.status_code == 409
    assert "CLAIM_VERSION_MISMATCH" in mixed_resp.text
    assert len(evaluations) == 0


def test_21_coverage_inspect_formal_exposes_association_read_only(monkeypatch):
    env = _make_live_env()
    client, evaluations = _api_client(monkeypatch, env)
    target_id = env["target"].content_version_id

    response = client.post(
        "/api/coverage/inspect",
        json={"content_version_id": target_id, "task_id": LIVE_TASK_ID},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["coverage_review_status"] == "NOT_EVALUATED"
    assert data["review_required"] is True
    index = data["index"]
    assert set(index["unique_claim_ids"]) == set(LIVE_TARGET_CLAIM_IDS)
    assert not set(index["unique_claim_ids"]) & set(LIVE_MASTER_CLAIM_IDS)
    assoc = data["claim_association"]
    assert assoc is not None
    assert assoc["content_version_id"] == target_id
    assert set(assoc["formal_claim_ids"]) == set(LIVE_TARGET_CLAIM_IDS)
    assert not set(assoc["formal_claim_ids"]) & set(LIVE_MASTER_CLAIM_IDS)
    assert assoc["semantic_support_status"] == NOT_EVALUATED
    assert all(
        p["original_span_available"] is False
        for p in assoc["evidence_provenance"]
    )
    assert len(evaluations) == 0

    again = client.post(
        "/api/coverage/inspect",
        json={"content_version_id": target_id, "task_id": LIVE_TASK_ID},
    )
    assert again.status_code == 200
    assert again.json()["data"]["claim_association"] == assoc


def test_22_coverage_inspect_formal_rejects_mixed_claims_and_legacy_unchanged(monkeypatch):
    env = _make_live_env()
    client, _ = _api_client(monkeypatch, env)
    mixed = env["versions"].create_initial_version(
        LIVE_TASK_ID,
        LIVE_TARGET_CONTENT,
        evidence_pack_id=LIVE_PACK_ID,
        claim_ids=list(LIVE_MASTER_CLAIM_IDS),
        content_role="target",
        language="English",
        master_ref=env["master"].content_version_id,
        plan_revision=1,
    )
    resp = client.post(
        "/api/coverage/inspect",
        json={"content_version_id": mixed.content_version_id},
    )
    assert resp.status_code == 409
    assert "CLAIM_VERSION_MISMATCH" in resp.text

    legacy = env["versions"].create_initial_version(
        "legacy-task",
        "Alpha started in 2020. Beta grew fast.",
        evidence_pack_id=LIVE_PACK_ID,
        claim_ids=[
            c.claim_id
            for c in env["extractor"].extract("Alpha started in 2020. Beta grew fast.")
        ],
        evidence_map=None,
    )
    env["claims"].put_many(
        LIVE_PACK_ID,
        env["extractor"].extract("Alpha started in 2020. Beta grew fast."),
    )
    legacy_resp = client.post(
        "/api/coverage/inspect",
        json={"content_version_id": legacy.content_version_id},
    )
    assert legacy_resp.status_code == 200
    assert legacy_resp.json()["data"]["claim_association"] is None

    # Legacy evaluation path also keeps its original contract (no input block).
    legacy_eval = client.post(
        "/api/evaluations/run",
        json={"content_version_id": legacy.content_version_id},
    )
    assert legacy_eval.status_code == 200
    assert "evaluation_input" not in legacy_eval.json()
    assert legacy_eval.json()["data"]["status"] in {
        "RETURN_TO_PART1", "INSUFFICIENT_CONTEXT"
    }


def test_23_repeated_evaluation_does_not_mutate_version_claim_or_pack(monkeypatch):
    env = _make_live_env()
    client, evaluations = _api_client(monkeypatch, env)
    target_id = env["target"].content_version_id
    before = (
        dict(env["versions"]._versions),
        dict(env["packs"]._packs),
        len(env["claims"]),
    )
    first = client.post(
        "/api/evaluations/run", json={"content_version_id": target_id}
    )
    second = client.post(
        "/api/evaluations/run", json={"content_version_id": target_id}
    )
    assert first.status_code == second.status_code == 200
    a = first.json()
    b = second.json()
    assert a["data"]["evaluation_id"] != b["data"]["evaluation_id"]
    assert a["evaluation_input"]["claim_association"] == b["evaluation_input"]["claim_association"]
    assert len(evaluations) == 2
    assert env["versions"]._versions == before[0]
    assert env["packs"]._packs == before[1]
    assert len(env["claims"]) == before[2]
