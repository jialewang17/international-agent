"""S1-3A formal Part 1 fact/evidence evaluation.

Consumes the trusted :class:`api.formal_claim_association.FormalEvaluationInput`
(version identity, canonical EvidencePack provenance, formal Claim snapshots,
candidate evidence_map association). It keeps five layers distinct:

1. candidate evidence association (S1-2 structural link);
2. evidence traceability (evidence exists in canonical pack + source present);
3. semantic support (pluggable semantic judge; default NOT_EVALUATED);
4. original source verification (original EvidenceSpan availability; never
   fabricated from ``statement``; external verification stays NOT_VERIFIED);
5. human confirmation (always PENDING).

The gate is fail-closed: a factual Claim passes only when it has a reliable
candidate link to traceable canonical evidence, a semantic judge says
SUPPORTED, and an original EvidenceSpan is available. Titles are factual
Claims and are never exempt; question-form Claims are non-factual expressions
and are not automatically treated as factual errors. No store is mutated and
Claim snapshots are never rewritten.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence

from api.evaluation_part3 import Part3Error
from api.formal_claim_association import FormalEvaluationInput
from api.schemas import EvaluationClaimTrace

PART1_PASS = "PASS"
PART1_BLOCKED = "BLOCKED"

CLAIM_FACTUAL = "FACTUAL_CLAIM"
CLAIM_NON_FACTUAL = "NON_FACTUAL_EXPRESSION"

SEMANTIC_SUPPORTED = "SUPPORTED"
SEMANTIC_PARTIAL = "PARTIAL_SUPPORT"
SEMANTIC_UNSUPPORTED = "UNSUPPORTED"
SEMANTIC_CONTRADICTED = "CONTRADICTED"
SEMANTIC_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
SEMANTIC_NOT_EVALUATED = "NOT_EVALUATED"
SEMANTIC_NOT_APPLICABLE = "NOT_APPLICABLE"

SEMANTIC_VERDICTS = frozenset(
    {
        SEMANTIC_SUPPORTED,
        SEMANTIC_PARTIAL,
        SEMANTIC_UNSUPPORTED,
        SEMANTIC_CONTRADICTED,
        SEMANTIC_INSUFFICIENT,
    }
)

TRACEABLE = "TRACEABLE_TO_CANONICAL_PACK"
NOT_TRACEABLE = "NOT_TRACEABLE"
ORIGINAL_AVAILABLE = "ORIGINAL_SPAN_AVAILABLE"
ORIGINAL_MISSING = "ORIGINAL_SPAN_MISSING"
ORIGINAL_NOT_APPLICABLE = "NOT_APPLICABLE"

SOURCE_VERIFICATION_NOT_VERIFIED = "NOT_VERIFIED"
HUMAN_CONFIRMATION_PENDING = "PENDING"

# S1-4B protected-fact preservation statuses (old fact -> revised content).
PRESERVATION_FULLY = "FULLY_PRESERVED"
PRESERVATION_PARTIAL = "PARTIALLY_OMITTED"
PRESERVATION_DELETED = "FACT_DELETED"
PRESERVATION_DRIFTED = "FACT_DRIFTED"
PRESERVATION_UNCONFIRMED = "UNCONFIRMED"
PRESERVATION_NOT_APPLICABLE = "NOT_APPLICABLE"
PRESERVATION_STATUSES = frozenset(
    {
        PRESERVATION_FULLY,
        PRESERVATION_PARTIAL,
        PRESERVATION_DELETED,
        PRESERVATION_DRIFTED,
        PRESERVATION_UNCONFIRMED,
    }
)
_PRESERVATION_ORDER = (
    PRESERVATION_DRIFTED,
    PRESERVATION_DELETED,
    PRESERVATION_PARTIAL,
    PRESERVATION_UNCONFIRMED,
)


@dataclass
class SemanticSupportJudgment:
    """Structured semantic-support verdict for one factual Claim."""

    claim_id: str
    verdict: str
    rationale: str = ""
    supported_aspects: List[str] = field(default_factory=list)
    unsupported_aspects: List[str] = field(default_factory=list)
    contradictions: List[str] = field(default_factory=list)
    missing_information: List[str] = field(default_factory=list)
    evidence_ids: List[str] = field(default_factory=list)
    #: For QUESTION_FORM claims only: FACTUAL_CLAIM / NON_FACTUAL_EXPRESSION.
    #: Empty for regular factual claims or when classification was not supplied.
    claim_class: str = ""


class Part1SemanticJudge(Protocol):
    """Pluggable semantic-support judge for Part 1 (no scoring authority)."""

    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def evaluate_claims(
        self,
        *,
        content: str,
        content_version_id: str,
        claims: List[Dict[str, Any]],
        evidence: List[Dict[str, Any]],
    ) -> Sequence[Any]: ...


@dataclass
class FormalPart1Result:
    content_version_id: str
    task_id: str
    evidence_pack_id: str
    content_sha256: str
    content_role: str
    status: str
    claims: List[Dict[str, Any]]
    issues: List[str]
    blocking_claim_ids: List[str]
    passed_claim_ids: List[str]
    non_factual_claim_ids: List[str]
    evidence_summary: Dict[str, Any]
    semantic_judge: Dict[str, Any]
    original_source_verification: str = SOURCE_VERIFICATION_NOT_VERIFIED
    human_confirmation: str = HUMAN_CONFIRMATION_PENDING
    human_review: str = "PENDING"
    # S1-4B protected-fact preservation trace (empty for non-revision runs).
    protected_fact_checks: List[Dict[str, Any]] = field(default_factory=list)
    protected_fact_status: str = PRESERVATION_NOT_APPLICABLE
    fact_preservation_summary: Dict[str, Any] = field(default_factory=dict)

    def to_claim_traces(self) -> List[EvaluationClaimTrace]:
        return [
            EvaluationClaimTrace(
                claim_id=claim["claim_id"],
                status=claim["claim_trace_status"],
                detail=claim["claim_trace_detail"],
            )
            for claim in self.claims
        ]


def _string_list(value: Any, field_name: str, *, fail: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise fail(f"{field_name} must be a list of strings")
    return [item.strip() for item in value if item.strip()]


def _normalize_protected_claims(
    raw: Optional[Sequence[Mapping[str, Any]]],
) -> List[Dict[str, str]]:
    if raw is None:
        return []
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise Part3Error("protected_fact_claims must be a sequence of objects")
    out: List[Dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise Part3Error(f"protected_fact_claims[{index}] must be an object")
        claim_id = item.get("claim_id")
        claim_text = item.get("claim_text")
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise Part3Error(f"protected_fact_claims[{index}].claim_id must be non-empty")
        if not isinstance(claim_text, str) or not claim_text.strip():
            raise Part3Error(f"protected_fact_claims[{index}].claim_text must be non-empty")
        claim_id = claim_id.strip()
        if claim_id in seen:
            raise Part3Error(f"duplicate protected claim_id: {claim_id}")
        seen.add(claim_id)
        out.append({"claim_id": claim_id, "claim_text": claim_text.strip()})
    return out


def _unconfirmed_check(claim: Mapping[str, str], reason: str) -> Dict[str, Any]:
    return {
        "protected_claim_id": claim["claim_id"],
        "protected_claim_text": claim["claim_text"],
        "preservation_status": PRESERVATION_UNCONFIRMED,
        "matched_new_claim_ids": [],
        "matched_new_claim_texts": [],
        "unqualified_matched_new_claim_ids": [],
        "rationale": reason,
        "traceable": False,
    }


def _normalize_protected_checks(
    raw_checks: Any,
    *,
    protected_claims: Sequence[Mapping[str, str]],
    new_claim_texts: Mapping[str, str],
    qualified_new_claim_ids: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Validate one preservation check per protected old fact (fail-closed)."""

    def fail(reason: str) -> Part3Error:
        return Part3Error(f"protected fact check invalid: {reason}")

    if raw_checks is None:
        raw_checks = []
    if not isinstance(raw_checks, (list, tuple)):
        raise fail("protected_fact_checks must be a list")
    by_id = {claim["claim_id"]: claim for claim in protected_claims}
    seen: set[str] = set()
    normalized: Dict[str, Dict[str, Any]] = {}
    allowed_new_ids = set(new_claim_texts)
    for index, item in enumerate(raw_checks):
        if not isinstance(item, Mapping):
            raise fail(f"protected_fact_checks[{index}] must be an object")
        old_id = item.get("protected_claim_id") or item.get("claim_id")
        if not isinstance(old_id, str) or not old_id.strip():
            raise fail(f"protected_fact_checks[{index}] lacks protected_claim_id")
        old_id = old_id.strip()
        if old_id not in by_id:
            raise fail(f"unknown protected_claim_id: {old_id}")
        if old_id in seen:
            raise fail(f"duplicate protected_claim_id: {old_id}")
        seen.add(old_id)
        raw_status = item.get("preservation_status") or item.get("status")
        if not isinstance(raw_status, str):
            raise fail(f"{old_id}: preservation_status must be a string")
        status = raw_status.strip().upper()
        if status not in PRESERVATION_STATUSES:
            raise fail(f"{old_id}: unsupported preservation_status: {raw_status!r}")
        matched_raw = item.get("matched_new_claim_ids")
        if matched_raw is None:
            matched_raw = []
        if not isinstance(matched_raw, list) or any(
            not isinstance(x, str) or not x.strip() for x in matched_raw
        ):
            raise fail(f"{old_id}: matched_new_claim_ids must be a list of strings")
        matched_ids: List[str] = []
        for mid in matched_raw:
            mid = mid.strip()
            if mid not in allowed_new_ids:
                raise fail(f"{old_id}: unknown matched_new_claim_id: {mid}")
            if mid not in matched_ids:
                matched_ids.append(mid)
        rationale = item.get("rationale", "")
        if rationale is not None and not isinstance(rationale, str):
            raise fail(f"{old_id}: rationale must be a string")
        rationale_text = (rationale or "").strip()
        qualified_ids = set(qualified_new_claim_ids or ())
        unqualified_ids = [mid for mid in matched_ids if mid not in qualified_ids]
        if status == PRESERVATION_FULLY and not matched_ids:
            # A "fully preserved" verdict without any new-claim anchor is not
            # traceable; keep it pending verification instead of accepting it.
            status = PRESERVATION_UNCONFIRMED
            rationale_text = (
                rationale_text
                + ("; " if rationale_text else "")
                + "FULLY_PRESERVED lacked matched_new_claim_ids; traceability unconfirmed"
            )
        elif status == PRESERVATION_FULLY and unqualified_ids:
            # A valid ID alone is not proof of semantic equivalence. Every
            # matched claim must itself be a fully supported, traceable fact.
            status = PRESERVATION_UNCONFIRMED
            rationale_text = (
                rationale_text
                + ("; " if rationale_text else "")
                + "unqualified matched_new_claim_ids: "
                + ", ".join(unqualified_ids)
            )
        normalized[old_id] = {
            "protected_claim_id": old_id,
            "protected_claim_text": by_id[old_id]["claim_text"],
            "preservation_status": status,
            "matched_new_claim_ids": matched_ids,
            "matched_new_claim_texts": [new_claim_texts[mid] for mid in matched_ids],
            "unqualified_matched_new_claim_ids": list(unqualified_ids),
            "rationale": rationale_text,
            "traceable": bool(matched_ids),
        }
    checks: List[Dict[str, Any]] = []
    for claim in protected_claims:
        old_id = claim["claim_id"]
        if old_id in normalized:
            checks.append(normalized[old_id])
        else:
            checks.append(
                _unconfirmed_check(
                    claim, "protected fact preservation check omitted by judge"
                )
            )
    return checks


def _preservation_summary(
    protected_claims: Sequence[Mapping[str, str]],
    checks: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    if not protected_claims:
        return {
            "applicable": False,
            "all_preserved": False,
            "status": PRESERVATION_NOT_APPLICABLE,
            "counts": {},
            "protected_claim_count": 0,
            "blocking_protected_claim_ids": [],
            "trace": [],
        }
    counts: Dict[str, int] = {}
    for check in checks:
        status = str(check.get("preservation_status", PRESERVATION_UNCONFIRMED))
        counts[status] = counts.get(status, 0) + 1
    overall = PRESERVATION_FULLY
    for candidate in _PRESERVATION_ORDER:
        if counts.get(candidate):
            overall = candidate
            break
    blocking = [
        check["protected_claim_id"]
        for check in checks
        if check.get("preservation_status") != PRESERVATION_FULLY
    ]
    return {
        "applicable": True,
        "all_preserved": overall == PRESERVATION_FULLY,
        "status": overall,
        "counts": counts,
        "protected_claim_count": len(protected_claims),
        "blocking_protected_claim_ids": blocking,
        "trace": [
            {
                "protected_claim_id": check.get("protected_claim_id", ""),
                "preservation_status": check.get("preservation_status", ""),
                "matched_new_claim_ids": list(check.get("matched_new_claim_ids") or []),
                "rationale": check.get("rationale", ""),
            }
            for check in checks
        ],
    }


def _normalize_judgments(
    raw: Any,
    *,
    eligible_claim_ids: Sequence[str],
    question_claim_ids: Sequence[str] = (),
) -> List[SemanticSupportJudgment]:
    def fail(reason: str) -> Part3Error:
        return Part3Error(f"semantic judge output invalid: {reason}")

    if isinstance(raw, Mapping):
        if "verdicts" not in raw:
            raise fail("missing verdicts")
        raw = raw["verdicts"]
    if not isinstance(raw, (list, tuple)):
        raise fail("verdicts must be a list")
    factual_ids = set(eligible_claim_ids)
    question_ids = set(question_claim_ids)
    allowed_ids = factual_ids | question_ids
    seen: set[str] = set()
    judgments: List[SemanticSupportJudgment] = []
    for index, item in enumerate(raw):
        if isinstance(item, SemanticSupportJudgment):
            payload: Mapping[str, Any] = {
                "claim_id": item.claim_id,
                "claim_class": item.claim_class,
                "verdict": item.verdict,
                "rationale": item.rationale,
                "supported_aspects": item.supported_aspects,
                "unsupported_aspects": item.unsupported_aspects,
                "contradictions": item.contradictions,
                "missing_information": item.missing_information,
                "evidence_ids": item.evidence_ids,
            }
        elif isinstance(item, Mapping):
            payload = item
        else:
            raise fail(f"verdicts[{index}] must be an object")
        claim_id = payload.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise fail(f"verdicts[{index}].claim_id must be a non-empty string")
        claim_id = claim_id.strip()
        if claim_id not in allowed_ids:
            raise fail(f"unknown claim_id: {claim_id}")
        if claim_id in seen:
            raise fail(f"duplicate claim_id: {claim_id}")
        seen.add(claim_id)

        raw_class = payload.get("claim_class")
        if raw_class is None:
            raw_class = ""
        if not isinstance(raw_class, str):
            raise fail(f"{claim_id}: claim_class must be a string")
        claim_class = raw_class.strip().upper()
        if claim_class not in {"", CLAIM_FACTUAL, CLAIM_NON_FACTUAL}:
            raise fail(f"{claim_id}: unsupported claim_class: {raw_class!r}")

        verdict = payload.get("verdict")
        if not isinstance(verdict, str):
            raise fail(f"{claim_id}: unsupported verdict: {verdict!r}")
        verdict = verdict.strip().upper()
        is_question = claim_id in question_ids
        if verdict == SEMANTIC_NOT_APPLICABLE:
            if not is_question:
                raise fail(f"{claim_id}: NOT_APPLICABLE verdict is only valid for a question-form claim")
            if claim_class == CLAIM_FACTUAL:
                raise fail(f"{claim_id}: NOT_APPLICABLE verdict conflicts with claim_class {claim_class}")
            # S1-3B contract fix: NOT_APPLICABLE alone (without explicit
            # claim_class=NON_FACTUAL_EXPRESSION) is an incomplete
            # classification. Never auto-classify it as non-factual; leave
            # claim_class empty so Pass 2 keeps it PENDING_VERIFICATION.
        elif verdict not in SEMANTIC_VERDICTS:
            raise fail(f"{claim_id}: unsupported verdict: {verdict!r}")
        if not is_question and claim_class == CLAIM_NON_FACTUAL:
            raise fail(f"{claim_id}: a non-question factual claim cannot be reclassified as non-factual")
        if is_question:
            if claim_class == CLAIM_NON_FACTUAL and verdict != SEMANTIC_NOT_APPLICABLE:
                raise fail(
                    f"{claim_id}: NON_FACTUAL_EXPRESSION requires NOT_APPLICABLE verdict, got {verdict}"
                )
            if claim_class == CLAIM_FACTUAL and verdict == SEMANTIC_NOT_APPLICABLE:
                raise fail(
                    f"{claim_id}: FACTUAL_CLAIM requires a semantic verdict, not NOT_APPLICABLE"
                )

        rationale = payload.get("rationale", "")
        if rationale is not None and not isinstance(rationale, str):
            raise fail(f"{claim_id}: rationale must be a string")
        judgment = SemanticSupportJudgment(
            claim_id=claim_id,
            verdict=verdict,
            rationale=(rationale or "").strip(),
            supported_aspects=_string_list(
                payload.get("supported_aspects"), f"{claim_id}.supported_aspects", fail=fail
            ),
            unsupported_aspects=_string_list(
                payload.get("unsupported_aspects"), f"{claim_id}.unsupported_aspects", fail=fail
            ),
            contradictions=_string_list(
                payload.get("contradictions"), f"{claim_id}.contradictions", fail=fail
            ),
            missing_information=_string_list(
                payload.get("missing_information"), f"{claim_id}.missing_information", fail=fail
            ),
            evidence_ids=_string_list(
                payload.get("evidence_ids"), f"{claim_id}.evidence_ids", fail=fail
            ),
            claim_class=claim_class,
        )
        # A SUPPORTED verdict must be internally consistent: explicit supporting
        # evidence is required and no contradiction/unsupported aspect/missing
        # information may coexist with it. A pending question classification is
        # not accepted as factual support either.
        effective_factual = (not is_question) or claim_class == CLAIM_FACTUAL
        if effective_factual and verdict == SEMANTIC_SUPPORTED:
            if not judgment.evidence_ids:
                raise fail(
                    f"{claim_id}: SUPPORTED requires non-empty evidence_ids from the claim's candidate evidence"
                )
            if judgment.contradictions:
                raise fail(f"{claim_id}: SUPPORTED conflicts with non-empty contradictions")
            if judgment.unsupported_aspects:
                raise fail(f"{claim_id}: SUPPORTED conflicts with non-empty unsupported_aspects")
            if judgment.missing_information:
                raise fail(f"{claim_id}: SUPPORTED conflicts with non-empty missing_information")
        judgments.append(judgment)
    return judgments

def _traceability(
    candidate_evidence_ids: Sequence[str],
    provenance: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    missing_from_pack = [
        eid for eid in candidate_evidence_ids if eid not in provenance
    ]
    present = [eid for eid in candidate_evidence_ids if eid in provenance]
    missing_source = [
        eid
        for eid in present
        if provenance[eid].get("source_binding_status") != "SOURCE_PRESENT"
    ]
    traceable_evidence = [
        eid for eid in present if eid not in missing_source
    ]
    if candidate_evidence_ids and not missing_from_pack and not missing_source:
        status = TRACEABLE
    else:
        status = NOT_TRACEABLE
    return {
        "status": status,
        "candidate_evidence_ids": list(candidate_evidence_ids),
        "traceable_evidence_ids": traceable_evidence,
        "missing_from_pack_evidence_ids": missing_from_pack,
        "missing_source_evidence_ids": missing_source,
    }


def _original_span_status(
    candidate_evidence_ids: Sequence[str],
    provenance: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    if not candidate_evidence_ids:
        return {
            "status": ORIGINAL_NOT_APPLICABLE,
            "available_evidence_ids": [],
            "missing_span_evidence_ids": [],
            "original_source_verification": SOURCE_VERIFICATION_NOT_VERIFIED,
        }
    available = []
    missing = []
    for eid in candidate_evidence_ids:
        entry = provenance.get(eid)
        if entry is not None and entry.get("original_span_available") is True:
            available.append(eid)
        else:
            missing.append(eid)
    status = ORIGINAL_MISSING if missing else ORIGINAL_AVAILABLE
    return {
        "status": status,
        "available_evidence_ids": available,
        "missing_span_evidence_ids": missing,
        "original_source_verification": SOURCE_VERIFICATION_NOT_VERIFIED,
    }


def evaluate_formal_part1(
    formal_input: FormalEvaluationInput,
    *,
    content: str = "",
    semantic_judge: Optional[Part1SemanticJudge] = None,
    evidence_pack_items: Optional[Sequence[Mapping[str, Any]]] = None,
    protected_fact_claims: Optional[Sequence[Mapping[str, Any]]] = None,
) -> FormalPart1Result:
    """Evaluate the formal Part 1 gate for one trusted FormalEvaluationInput."""
    association = formal_input.claim_association
    claims_in = list(association.claims)
    provenance = {
        entry["evidence_id"]: entry for entry in association.evidence_provenance
    }
    pack_statement = {
        item.get("evidence_id"): item.get("statement", "")
        for item in (evidence_pack_items or [])
        if isinstance(item, Mapping)
    }
    protected_norm = _normalize_protected_claims(protected_fact_claims)
    protected_checks: List[Dict[str, Any]] = (
        [
            _unconfirmed_check(
                claim, "no semantic judge executed protected fact preservation check"
            )
            for claim in protected_norm
        ]
        if protected_norm
        else []
    )

    # Pass 1: structural metadata/traceability per claim. QUESTION_FORM is only
    # a structural feature; it never exempts a claim from fact verification by
    # itself. All question-form claims are submitted to the same Part 1 judge
    # call for classification, and remain pending verification when unknown.
    working: List[Dict[str, Any]] = []
    for claim in claims_in:
        flags = list(claim.get("structural_flags") or [])
        claim_text = claim.get("claim_text", "")
        is_question = "QUESTION_FORM" in flags
        candidate_ids = list(claim.get("candidate_evidence_ids") or [])
        trace = _traceability(candidate_ids, provenance)
        origin = _original_span_status(candidate_ids, provenance)
        working.append(
            {
                "claim_id": claim.get("claim_id", ""),
                "claim_text": claim_text,
                "structural_flags": flags,
                "is_question_form": is_question,
                "candidate_association_status": claim.get("candidate_link_status", ""),
                "linked_candidate_refs": list(claim.get("linked_candidate_refs") or []),
                "candidate_evidence_ids": candidate_ids,
                "claim_store_evidence_ids": list(claim.get("claim_store_evidence_ids") or []),
                "_trace": trace,
                "_origin": origin,
            }
        )

    eligible = [
        row
        for row in working
        if not row["is_question_form"]
        and row["candidate_association_status"] == "CANDIDATE_LINKED"
        and row["candidate_evidence_ids"]
        and row["_trace"]["status"] == TRACEABLE
    ]
    question_rows = [row for row in working if row["is_question_form"]]
    judge_rows = eligible + question_rows
    semantic_judge_meta: Dict[str, Any] = {
        "name": getattr(semantic_judge, "name", "") if semantic_judge is not None else "",
        "model": getattr(semantic_judge, "model", "") if semantic_judge is not None else "",
        "called": False,
        "status": "NOT_CONFIGURED" if semantic_judge is None else "NOT_CALLED",
        "error_code": "",
        "diagnostic_id": "",
        "model_calls": 0,
        "is_test_double": bool(getattr(semantic_judge, "is_test_double", False))
        if semantic_judge is not None
        else False,
        "question_claim_ids": [row["claim_id"] for row in question_rows],
        "question_classifications": {},
    }
    judgments: Dict[str, SemanticSupportJudgment] = {}
    qualified_new_claim_ids: List[str] = []
    if semantic_judge is not None and (judge_rows or protected_norm):
        semantic_judge_meta["called"] = True
        # Build evidence payload with statements from canonical pack first;
        # original_spans remain explicit and statement never becomes a quote.
        evidence_payload: List[Dict[str, Any]] = []
        seen_eids: set[str] = set()
        for row in judge_rows:
            for eid in row["candidate_evidence_ids"]:
                if eid in seen_eids:
                    continue
                seen_eids.add(eid)
                entry = provenance.get(eid, {})
                evidence_payload.append(
                    {
                        "evidence_id": eid,
                        "source_id": entry.get("source_id", ""),
                        "source_type": entry.get("source_type", ""),
                        "source_locator": entry.get("source_locator", ""),
                        "original_span_available": bool(entry.get("original_span_available")),
                        "original_spans": list(entry.get("original_spans") or []),
                        "statement_summary": pack_statement.get(eid, ""),
                        "statement_role": entry.get(
                            "evidence_statement_role", "EVIDENCE_SUMMARY_NOT_ORIGINAL_QUOTE"
                        ),
                    }
                )
        try:
            judge_kwargs: Dict[str, Any] = {
                "content": content,
                "content_version_id": formal_input.content_version_id,
                "claims": [
                    {
                        "claim_id": row["claim_id"],
                        "claim_text": row["claim_text"],
                        "structural_flags": list(row["structural_flags"]),
                        "is_question_form": bool(row["is_question_form"]),
                        "candidate_evidence_ids": row["candidate_evidence_ids"],
                    }
                    for row in judge_rows
                ],
                "evidence": evidence_payload,
            }
            if protected_norm:
                judge_kwargs["protected_fact_claims"] = list(protected_norm)
            raw_verdicts = semantic_judge.evaluate_claims(**judge_kwargs)
            raw_protected_checks = (
                raw_verdicts.get("protected_fact_checks")
                if isinstance(raw_verdicts, Mapping)
                else None
            )
            normalized = _normalize_judgments(
                raw_verdicts,
                eligible_claim_ids=[row["claim_id"] for row in eligible],
                question_claim_ids=[row["claim_id"] for row in question_rows],
            )
            judgments = {item.claim_id: item for item in normalized}
            missing_claim_ids = [
                row["claim_id"] for row in eligible if row["claim_id"] not in judgments
            ]
            if missing_claim_ids:
                raise Part3Error(
                    "semantic judge omitted claim(s): " + ", ".join(missing_claim_ids)
                )
            # Validate evidence_ids used by the judge stay inside each claim's
            # candidate evidence set (no invented evidence ids). SUPPORTED must
            # already carry non-empty evidence; this confirms membership.
            rows_by_id = {row["claim_id"]: row for row in judge_rows}
            for item in judgments.values():
                allowed_evidence = set(
                    rows_by_id[item.claim_id]["candidate_evidence_ids"]
                )
                bad = [eid for eid in item.evidence_ids if eid not in allowed_evidence]
                if bad:
                    raise Part3Error(
                        f"semantic judge referenced evidence outside claim candidate set: {bad}"
                    )
            # Independently qualify each new claim before judging preservation.
            # A matched ID is usable only when the new claim is itself a fully
            # supported, traceable factual claim with no blocking aspect.
            evidence_original_available = {
                str(entry.get("evidence_id", "")): bool(
                    entry.get("original_span_available")
                )
                for entry in evidence_payload
            }
            qualified_new_claim_ids: List[str] = []
            for row in judge_rows:
                judgment = judgments.get(row["claim_id"])
                if judgment is None:
                    continue
                if (row["candidate_association_status"] != "CANDIDATE_LINKED"
                        or row["_trace"]["status"] != TRACEABLE
                        or row["_origin"]["status"] != ORIGINAL_AVAILABLE
                        or (row["is_question_form"] and judgment.claim_class != CLAIM_FACTUAL)):
                    continue
                if judgment.claim_class not in {"", CLAIM_FACTUAL}:
                    continue
                if judgment.verdict != SEMANTIC_SUPPORTED:
                    continue
                if (
                    judgment.unsupported_aspects
                    or judgment.contradictions
                    or judgment.missing_information
                ):
                    continue
                if not row["candidate_evidence_ids"] or not judgment.evidence_ids:
                    continue
                if any(
                    not evidence_original_available.get(eid, False)
                    for eid in judgment.evidence_ids
                ):
                    continue
                qualified_new_claim_ids.append(row["claim_id"])
            if protected_norm:
                protected_checks = _normalize_protected_checks(
                    raw_protected_checks,
                    protected_claims=protected_norm,
                    new_claim_texts={row["claim_id"]: row["claim_text"] for row in working},
                    qualified_new_claim_ids=qualified_new_claim_ids,
                )
            semantic_judge_meta["status"] = "APPLIED"
            semantic_judge_meta["question_classifications"] = {
                row["claim_id"]: (
                    judgments[row["claim_id"]].claim_class
                    if row["claim_id"] in judgments
                    else "PENDING_VERIFICATION"
                )
                for row in question_rows
            }
        except Exception as exc:
            judgments = {}
            protected_checks = (
                [
                    _unconfirmed_check(
                        claim,
                        "semantic judge failed before protected fact check: "
                        + str(getattr(exc, "reason", "") or type(exc).__name__),
                    )
                    for claim in protected_norm
                ]
                if protected_norm
                else []
            )
            semantic_judge_meta["status"] = "FAILED"
            semantic_judge_meta["error_code"] = str(
                getattr(exc, "code", "") or type(exc).__name__
            )
            semantic_judge_meta["diagnostic_id"] = str(
                getattr(exc, "diagnostic_id", "") or ""
            )
            semantic_judge_meta["error_reason"] = str(
                getattr(exc, "reason", "") or type(exc).__name__
            )
        exec_meta = getattr(semantic_judge, "last_execution", None)
        if isinstance(exec_meta, Mapping):
            semantic_judge_meta["diagnostic_id"] = semantic_judge_meta[
                "diagnostic_id"
            ] or str(exec_meta.get("diagnostic_id", ""))
            semantic_judge_meta["model"] = semantic_judge_meta["model"] or str(
                exec_meta.get("model", "")
            )
            for field_name in (
                "provider",
                "profile",
                "prompt_version",
                "elapsed_seconds",
                "prompt_chars",
                "finish_reason",
                "usage_metadata",
            ):
                if field_name in exec_meta:
                    semantic_judge_meta[field_name] = exec_meta.get(field_name)
            raw_calls = exec_meta.get("model_calls")
            if isinstance(raw_calls, int) and not isinstance(raw_calls, bool):
                semantic_judge_meta["model_calls"] = raw_calls
            else:
                semantic_judge_meta["model_calls"] = 1 if semantic_judge_meta["called"] else 0
        else:
            semantic_judge_meta["model_calls"] = 1 if semantic_judge_meta["called"] else 0
    elif semantic_judge_meta["called"] is False:
        semantic_judge_meta["model_calls"] = 0

    preservation_summary = _preservation_summary(protected_norm, protected_checks)
    preservation_failed = bool(protected_norm) and not preservation_summary["all_preserved"]
    semantic_judge_meta["protected_fact_check_count"] = len(protected_checks)
    semantic_judge_meta["qualified_new_claim_count"] = len(qualified_new_claim_ids)
    semantic_judge_meta["preservation_status"] = preservation_summary["status"]

    # Pass 2: assemble structured per-claim records.
    claims_out: List[Dict[str, Any]] = []
    blocking_ids: List[str] = []
    passed_ids: List[str] = []
    non_factual_ids: List[str] = []
    issues: List[str] = []

    for row in working:
        claim_id = row["claim_id"]
        trace = row["_trace"]
        origin = row["_origin"]
        blocking_reasons: List[str] = []
        judgment = judgments.get(claim_id)
        is_question = bool(row["is_question_form"])
        question_classification = "NOT_QUESTION_FORM"
        if is_question:
            if judgment is not None and judgment.claim_class == CLAIM_NON_FACTUAL:
                claim_class = CLAIM_NON_FACTUAL
                question_classification = "NON_FACTUAL_EXPRESSION"
                judgment = None
            elif judgment is not None and judgment.claim_class == CLAIM_FACTUAL:
                claim_class = CLAIM_FACTUAL
                question_classification = "FACTUAL_PRESUPPOSITION"
            else:
                # Unknown/unclassified question form stays pending verification;
                # it is never auto-exempted from the factual gate.
                claim_class = CLAIM_FACTUAL
                question_classification = "PENDING_VERIFICATION"
                judgment = None
        else:
            claim_class = CLAIM_FACTUAL

        if claim_class == CLAIM_NON_FACTUAL:
            semantic = SEMANTIC_NOT_APPLICABLE
            semantic_detail: Dict[str, Any] = {
                "rationale": "question-form/interactional expression classified as having no factual presupposition",
                "supported_aspects": [],
                "unsupported_aspects": [],
                "contradictions": [],
                "missing_information": [],
                "evidence_ids": [],
                "judge": semantic_judge_meta.get("name", ""),
            }
            gate_status = "NON_FACTUAL_EXPRESSION"
            trace_status = "non_factual_expression"
            non_factual_ids.append(claim_id)
        else:
            if row["claim_store_evidence_ids"]:
                # Legacy Claim.evidence_ids must never be silently ignored; formal
                # claims from generation have [] and candidate ids are separate.
                pass
            if question_classification == "PENDING_VERIFICATION":
                semantic = SEMANTIC_NOT_EVALUATED
                semantic_detail = {
                    "rationale": "question-form claim could not be classified; factual presupposition remains pending verification",
                    "supported_aspects": [],
                    "unsupported_aspects": [],
                    "contradictions": [],
                    "missing_information": [
                        "Question-form classification unavailable; factual presupposition pending verification"
                    ],
                    "evidence_ids": [],
                    "judge": semantic_judge_meta.get("name", ""),
                }
            elif judgment is not None:
                semantic = judgment.verdict
                semantic_detail = {
                    "rationale": judgment.rationale,
                    "supported_aspects": judgment.supported_aspects,
                    "unsupported_aspects": judgment.unsupported_aspects,
                    "contradictions": judgment.contradictions,
                    "missing_information": judgment.missing_information,
                    "evidence_ids": judgment.evidence_ids,
                    "judge": semantic_judge_meta.get("name", ""),
                    "claim_class": question_classification
                    if is_question
                    else CLAIM_FACTUAL,
                }
            elif not row["candidate_evidence_ids"] or trace["status"] != TRACEABLE:
                semantic = SEMANTIC_INSUFFICIENT
                semantic_detail = {
                    "rationale": "no traceable candidate canonical evidence",
                    "supported_aspects": [],
                    "unsupported_aspects": [],
                    "contradictions": [],
                    "missing_information": ["No traceable canonical evidence linked to this claim"],
                    "evidence_ids": [],
                    "judge": "",
                }
            else:
                semantic = SEMANTIC_NOT_EVALUATED
                missing_reason = (
                    "Semantic judge failed; support was not evaluated"
                    if semantic_judge_meta["status"] == "FAILED"
                    else "No semantic support judge configured or verdict missing"
                )
                semantic_detail = {
                    "rationale": missing_reason,
                    "supported_aspects": [],
                    "unsupported_aspects": [],
                    "contradictions": [],
                    "missing_information": [missing_reason],
                    "evidence_ids": [],
                    "judge": semantic_judge_meta.get("name", ""),
                }

            if preservation_failed:
                blocking_reasons.append("PROTECTED_FACT_PRESERVATION_FAILED")
            if claim_class == CLAIM_FACTUAL and is_question and question_classification == "PENDING_VERIFICATION":
                blocking_reasons.append("QUESTION_CLASSIFICATION_PENDING")
            if row["candidate_association_status"] != "CANDIDATE_LINKED":
                blocking_reasons.append("CANDIDATE_ASSOCIATION_PENDING")
            if not row["candidate_evidence_ids"]:
                blocking_reasons.append("MISSING_EVIDENCE")
            else:
                if trace["status"] != TRACEABLE:
                    blocking_reasons.append("EVIDENCE_NOT_TRACEABLE")
                if origin["status"] != ORIGINAL_AVAILABLE:
                    blocking_reasons.append("ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION")
                if semantic == SEMANTIC_NOT_EVALUATED:
                    blocking_reasons.append("SEMANTIC_SUPPORT_NOT_EVALUATED")
                    if semantic_judge_meta["status"] == "FAILED":
                        blocking_reasons.append("SEMANTIC_JUDGE_FAILED")
                elif semantic == SEMANTIC_PARTIAL:
                    blocking_reasons.append("PARTIAL_SUPPORT")
                elif semantic == SEMANTIC_UNSUPPORTED:
                    blocking_reasons.append("UNSUPPORTED_BY_EVIDENCE")
                elif semantic == SEMANTIC_CONTRADICTED:
                    blocking_reasons.append("CONTRADICTED_BY_EVIDENCE")
                elif semantic == SEMANTIC_INSUFFICIENT:
                    blocking_reasons.append("INSUFFICIENT_EVIDENCE")

            if not blocking_reasons:
                gate_status = "PASSED"
                passed_ids.append(claim_id)
            else:
                gate_status = "BLOCKED"
                blocking_ids.append(claim_id)
                issues.append(f"{claim_id}: {', '.join(blocking_reasons)}")

            if gate_status == "PASSED":
                trace_status = "supported"
            elif "CONTRADICTED_BY_EVIDENCE" in blocking_reasons:
                trace_status = "contradicted"
            elif "UNSUPPORTED_BY_EVIDENCE" in blocking_reasons:
                trace_status = "unsupported"
            elif "PARTIAL_SUPPORT" in blocking_reasons:
                trace_status = "partial_support"
            elif any(
                reason in blocking_reasons
                for reason in (
                    "MISSING_EVIDENCE",
                    "CANDIDATE_ASSOCIATION_PENDING",
                    "EVIDENCE_NOT_TRACEABLE",
                    "INSUFFICIENT_EVIDENCE",
                )
            ):
                trace_status = "missing_evidence"
            else:
                trace_status = "pending_verification"

        claims_out.append(
            {
                "claim_id": claim_id,
                "claim_text": row["claim_text"],
                "structural_flags": row["structural_flags"],
                "claim_class": claim_class,
                "question_classification": question_classification,
                "candidate_association_status": row["candidate_association_status"],
                "linked_candidate_refs": row["linked_candidate_refs"],
                "candidate_evidence_ids": row["candidate_evidence_ids"],
                "claim_store_evidence_ids": row["claim_store_evidence_ids"],
                "evidence_traceability_status": (
                    "NOT_APPLICABLE"
                    if claim_class == CLAIM_NON_FACTUAL
                    else trace["status"]
                ),
                "evidence_traceability_detail": (
                    {**trace, "status": "NOT_APPLICABLE"}
                    if claim_class == CLAIM_NON_FACTUAL
                    else trace
                ),
                "original_span_status": origin["status"],
                "original_span_detail": origin,
                "original_source_verification": SOURCE_VERIFICATION_NOT_VERIFIED,
                "human_confirmation": HUMAN_CONFIRMATION_PENDING,
                "semantic_support_status": semantic,
                "semantic_support_detail": semantic_detail,
                "claim_gate_status": gate_status,
                "blocking_reasons": blocking_reasons,
                "claim_trace_status": trace_status,
                "claim_trace_detail": "; ".join(blocking_reasons),
            }
        )

    if preservation_failed:
        for check in protected_checks:
            if check.get("preservation_status") != PRESERVATION_FULLY:
                issues.append(
                    "protected_fact "
                    + str(check.get("protected_claim_id", ""))
                    + ": "
                    + str(check.get("preservation_status", ""))
                    + (
                        ": " + str(check.get("rationale", ""))
                        if check.get("rationale")
                        else ""
                    )
                )
        issues.append("protected facts not fully preserved; new Part 1 fact PASS refused")

    factual_count = sum(1 for row in claims_out if row["claim_class"] == CLAIM_FACTUAL)
    if not claims_out:
        status = PART1_BLOCKED
        issues.append("no formal claims in evaluation input")
    elif factual_count == 0:
        status = PART1_BLOCKED
        issues.append("no factual claims; vacuous Part 1 PASS refused")
    else:
        status = (
            PART1_PASS
            if not blocking_ids and not preservation_failed
            else PART1_BLOCKED
        )
    if semantic_judge_meta["status"] == "FAILED":
        issues.append(
            "semantic judge failed: "
            + str(semantic_judge_meta.get("error_code", "SEMANTIC_JUDGE_FAILED"))
        )
    if preservation_failed:
        passed_ids = []

    return FormalPart1Result(
        content_version_id=formal_input.content_version_id,
        task_id=formal_input.task_id,
        evidence_pack_id=formal_input.evidence_pack_id,
        content_sha256=formal_input.content_sha256,
        content_role=formal_input.content_role,
        status=status,
        claims=claims_out,
        issues=issues,
        blocking_claim_ids=blocking_ids,
        passed_claim_ids=passed_ids,
        non_factual_claim_ids=non_factual_ids,
        evidence_summary={
            "evidence_count": len(association.evidence_provenance),
            "original_span_available_count": sum(
                1
                for p in association.evidence_provenance
                if p.get("original_span_available") is True
            ),
            "original_span_missing_count": sum(
                1
                for p in association.evidence_provenance
                if p.get("original_span_available") is not True
            ),
            "semantic_support_counts": _semantic_counts(claims_out),
        },
        semantic_judge=semantic_judge_meta,
        protected_fact_checks=protected_checks,
        protected_fact_status=preservation_summary["status"],
        fact_preservation_summary=preservation_summary,
    )

def _semantic_counts(claims: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for claim in claims:
        key = str(claim.get("semantic_support_status", ""))
        counts[key] = counts.get(key, 0) + 1
    return counts
