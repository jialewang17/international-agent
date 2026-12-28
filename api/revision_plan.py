"""S1-4A structured Revision Plan compiled from formal evaluation findings.

Merges dimensions[].problems, dimensions[].evidence_spans,
dimensions[].revision_suggestion, priority_issues and revision_suggestions.
It never relies on revision_suggestions alone and never fabricates evaluation
grounds: missing suggestion fields are supplemented only with the actual
dimension-level problems / spans / issues. All spans are verified exactly
against the base content (Unicode codepoint offsets).
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from api.revision_input import FormalRevisionInput

GLOBAL_PRESERVE = (
    "verified_facts",
    "confirmed_task_context",
    "target_language",
    "evidence_scope_only",
)
SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1, "": 0}
DIMENSION_ORDER = (
    "cultural_misreading",
    "cross_cultural_comprehensibility",
    "audience_fit",
    "genre_platform_fit",
    "narrative_engagement_potential",
    "naturalness_non_sloganeering",
    "cultural_expression_quality",
)


class RevisionPlanError(ValueError):
    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def _dedupe(values: Sequence[Any]) -> List[Any]:
    seen = set()
    out: List[Any] = []
    for value in values:
        key = json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(
            value, (dict, list)
        ) else value
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
    return out


def _validate_span(span: Any, content: str, label: str) -> Dict[str, Any]:
    text = getattr(span, "text", None)
    start = getattr(span, "start", None)
    end = getattr(span, "end", None)
    if (
        not isinstance(text, str)
        or not text
        or isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
    ):
        raise RevisionPlanError(
            "REVISION_SPAN_INVALID", f"{label} lacks valid text/start/end"
        )
    if start < 0 or end <= start or end > len(content):
        raise RevisionPlanError(
            "REVISION_SPAN_INVALID", f"{label} has out-of-range offsets {start}:{end}"
        )
    if content[start:end] != text:
        raise RevisionPlanError(
            "REVISION_SPAN_MISMATCH",
            f"{label} text does not match content[{start}:{end}]",
        )
    return {
        "span_id": getattr(span, "span_id", "") or "",
        "source_id": getattr(span, "source_id", "") or "",
        "text": text,
        "start": start,
        "end": end,
    }


@dataclass(frozen=True)
class RevisionTarget:
    target_id: str
    dimension_id: str
    priority: str
    priority_rank: int
    problems: Tuple[str, ...]
    instructions: Tuple[str, ...]
    preserve: Tuple[str, ...]
    evidence_spans: Tuple[Dict[str, Any], ...]
    source_issue_ids: Tuple[str, ...]
    before_score: int
    before_problem_count: int
    suggestion_problem_missing: bool
    suggestion_preserve_missing: bool
    problems_supplemented_from_dimension: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "dimension_id": self.dimension_id,
            "priority": self.priority,
            "priority_rank": self.priority_rank,
            "problems": list(self.problems),
            "instructions": list(self.instructions),
            "preserve": list(self.preserve),
            "evidence_spans": [dict(s) for s in self.evidence_spans],
            "source_issue_ids": list(self.source_issue_ids),
            "before_score": self.before_score,
            "before_problem_count": self.before_problem_count,
            "suggestion_problem_missing": self.suggestion_problem_missing,
            "suggestion_preserve_missing": self.suggestion_preserve_missing,
            "problems_supplemented_from_dimension": self.problems_supplemented_from_dimension,
        }


@dataclass(frozen=True)
class RevisionPlan:
    plan_id: str
    task_id: str
    base_version_id: str
    source_evaluation_id: str
    base_content_sha256: str
    plan_revision: int
    evidence_pack_id: str
    rubric_version: str
    targets: Tuple[RevisionTarget, ...]
    protected_fact_claims: Tuple[Dict[str, Any], ...]
    base_evidence_ids: Tuple[str, ...]
    execution_snapshot_sha256: str = ""
    global_preserve: Tuple[str, ...] = GLOBAL_PRESERVE
    unmapped_priority_issues: Tuple[Dict[str, Any], ...] = tuple()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "task_id": self.task_id,
            "base_version_id": self.base_version_id,
            "source_evaluation_id": self.source_evaluation_id,
            "base_content_sha256": self.base_content_sha256,
            "plan_revision": self.plan_revision,
            "evidence_pack_id": self.evidence_pack_id,
            "rubric_version": self.rubric_version,
            "targets": [t.to_dict() for t in self.targets],
            "protected_fact_claims": [dict(c) for c in self.protected_fact_claims],
            "base_evidence_ids": list(self.base_evidence_ids),
            "execution_snapshot_sha256": self.execution_snapshot_sha256,
            "global_preserve": list(self.global_preserve),
            "unmapped_priority_issues": [dict(i) for i in self.unmapped_priority_issues],
        }


def collect_evaluation_feedback_text(revision_input: FormalRevisionInput) -> str:
    """All evaluation wording (advisory only; never treated as fact evidence)."""
    parts: List[str] = []
    evaluation = revision_input.evaluation
    parts.extend(evaluation.issues or [])
    for dim in evaluation.dimensions:
        parts.extend([dim.rationale, dim.revision_suggestion, *dim.problems])
        parts.extend(s.text for s in dim.evidence_spans)
    for issue in evaluation.priority_issues:
        parts.extend([issue.issue_id, issue.problem, issue.reason])
        parts.extend(s.text for s in issue.evidence_spans)
    for suggestion in evaluation.revision_suggestions:
        parts.extend(
            [suggestion.target_dimension, suggestion.problem, suggestion.instruction]
            + list(suggestion.preserve)
        )
    return "\n".join(str(p) for p in parts if p)


def dimension_problems(evaluation: Any, dim_id: str) -> List[str]:
    """One definition for the plan and for both sides of the comparison."""
    values = [p for d in evaluation.dimensions if d.dimension_id == dim_id for p in (d.problems or [])]
    values.extend(i.problem for i in evaluation.priority_issues if i.dimension_id == dim_id)
    values.extend(x.problem for x in evaluation.revision_suggestions if x.target_dimension == dim_id)
    return _dedupe([str(p).strip() for p in values if p and str(p).strip()])


def compile_revision_plan(revision_input: FormalRevisionInput) -> RevisionPlan:
    content = revision_input.base_content
    evaluation = revision_input.evaluation
    dims_by_id = {d.dimension_id: d for d in evaluation.dimensions}
    issues_by_dim: Dict[str, List[Any]] = {}
    unmapped_issues: List[Dict[str, Any]] = []
    for issue in evaluation.priority_issues:
        dim_id = str(getattr(issue, "dimension_id", "") or "")
        if dim_id in dims_by_id:
            issues_by_dim.setdefault(dim_id, []).append(issue)
        elif dim_id:
            # Validate spans even on unmapped/system issues, then record them.
            for idx, span in enumerate(issue.evidence_spans or []):
                _validate_span(span, content, f"priority_issue[{issue.issue_id}].span[{idx}]")
            unmapped_issues.append(
                {
                    "issue_id": issue.issue_id,
                    "dimension_id": dim_id,
                    "severity": issue.severity,
                    "problem": issue.problem,
                    "reason": issue.reason,
                }
            )

    suggestions_by_dim: Dict[str, List[Any]] = {}
    for suggestion in evaluation.revision_suggestions:
        dim_id = str(getattr(suggestion, "target_dimension", "") or "")
        if dim_id in dims_by_id:
            suggestions_by_dim.setdefault(dim_id, []).append(suggestion)

    targets: List[RevisionTarget] = []
    for dim in evaluation.dimensions:
        dim_id = dim.dimension_id
        dim_spans: List[Dict[str, Any]] = []
        for idx, span in enumerate(dim.evidence_spans or []):
            normalized = _validate_span(span, content, f"dimension[{dim_id}].span[{idx}]")
            normalized["origin"] = "dimension"
            normalized["dimension_id"] = dim_id
            dim_spans.append(normalized)
        problems = dimension_problems(evaluation, dim_id)
        issue_details: List[Dict[str, Any]] = []
        issue_ids: List[str] = []
        severities: List[str] = []
        for issue in issues_by_dim.get(dim_id, []):
            issue_ids.append(str(issue.issue_id))
            sev = str(issue.severity or "").strip().lower()
            if sev in SEVERITY_RANK and sev:
                severities.append(sev)
            for idx, span in enumerate(issue.evidence_spans or []):
                normalized = _validate_span(
                    span, content, f"priority_issue[{issue.issue_id}].span[{idx}]"
                )
                normalized["origin"] = "priority_issue"
                normalized["dimension_id"] = dim_id
                normalized["issue_id"] = str(issue.issue_id)
                dim_spans.append(normalized)
            issue_details.append(
                {
                    "issue_id": issue.issue_id,
                    "severity": issue.severity,
                    "problem": issue.problem,
                    "reason": issue.reason,
                    "evidence_spans": [
                        dict(s) for s in dim_spans if s.get("issue_id") == issue.issue_id
                    ],
                }
            )
        instructions: List[str] = []
        if str(dim.revision_suggestion or "").strip():
            instructions.append(str(dim.revision_suggestion).strip())
        suggestion_preserve: List[str] = []
        suggestion_problem_missing = False
        suggestion_preserve_missing = False
        for suggestion in suggestions_by_dim.get(dim_id, []):
            if str(suggestion.instruction or "").strip():
                instructions.append(str(suggestion.instruction).strip())
            if not str(suggestion.problem or "").strip():
                suggestion_problem_missing = True
            preserve_values = [str(p).strip() for p in (suggestion.preserve or []) if str(p).strip()]
            if preserve_values:
                suggestion_preserve.extend(preserve_values)
            else:
                suggestion_preserve_missing = True
        instructions = _dedupe(instructions)
        if not problems and not instructions:
            continue
        priority = "unspecified"
        if severities:
            priority = max(severities, key=lambda s: SEVERITY_RANK.get(s, 0))
        rank = SEVERITY_RANK.get(priority, 0)
        target_hash = sha256(
            f"{revision_input.base_version_id}\x00{revision_input.evaluation_id}\x00{dim_id}".encode(
                "utf-8"
            )
        ).hexdigest()[:16]
        preserve = _dedupe(suggestion_preserve + list(GLOBAL_PRESERVE))
        targets.append(
            RevisionTarget(
                target_id=f"rt_{target_hash}",
                dimension_id=dim_id,
                priority=priority,
                priority_rank=rank,
                problems=tuple(problems),
                instructions=tuple(instructions),
                preserve=tuple(preserve),
                evidence_spans=tuple(_dedupe(dim_spans)),
                source_issue_ids=tuple(_dedupe(issue_ids)),
                before_score=int(dim.score),
                before_problem_count=len(problems),
                suggestion_problem_missing=bool(suggestion_problem_missing),
                suggestion_preserve_missing=bool(suggestion_preserve_missing),
                problems_supplemented_from_dimension=bool(
                    suggestion_problem_missing and dim.problems
                ),
            )
        )
    # Stable order: explicit high/medium/low priority first, then canonical order.
    order_index = {dim: idx for idx, dim in enumerate(DIMENSION_ORDER)}
    targets.sort(
        key=lambda t: (-t.priority_rank, order_index.get(t.dimension_id, 99))
    )
    if not targets:
        raise RevisionPlanError(
            "NO_EXECUTABLE_REVISION_ACTIONS",
            "evaluation contains no evidence-bound executable revision action",
        )

    protected_claims = [dict(row) for row in revision_input.protected_fact_claims]
    if not protected_claims:
        raise RevisionPlanError(
            "PROTECTED_FACTS_MISSING",
            "revision plan requires at least one traceable protected fact",
        )
    base_evidence_ids: List[str] = []
    for claim in revision_input.claims:
        for eid in claim.evidence_ids or []:
            if eid not in base_evidence_ids:
                base_evidence_ids.append(eid)
    for row in revision_input.claim_association.claims:
        for eid in row.get("candidate_evidence_ids") or []:
            if eid not in base_evidence_ids:
                base_evidence_ids.append(eid)
    payload_for_id = {
        "base_version_id": revision_input.base_version_id,
        "source_evaluation_id": revision_input.evaluation_id,
        "base_content_sha256": revision_input.base_content_sha256,
        "targets": [t.to_dict() for t in targets],
    }
    # Historical plan_id keeps its original meaning. The execution snapshot adds
    # protected facts and trusted evidence binding without changing that ID.
    plan_id = "rpl_" + sha256(
        json.dumps(payload_for_id, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:24]
    execution_payload = {
        **payload_for_id,
        "plan_id": plan_id,
        "task_id": revision_input.task_id,
        "evaluation_id": revision_input.evaluation_id,
        "plan_revision": revision_input.plan_revision,
        "evidence_pack_id": revision_input.evidence_pack_id,
        "rubric_version": revision_input.rubric_version,
        "protected_fact_claims": protected_claims,
        "protected_fact_binding_sha256": revision_input.protected_fact_binding_sha256,
        "base_evidence_ids": base_evidence_ids,
        "evidence_binding": [
            {
                "evidence_id": item.evidence_id,
                "source_id": item.source_id,
                "original_spans": [
                    {
                        "span_id": span.span_id,
                        "source_id": span.source_id,
                        "text": span.text,
                        "start": span.start,
                        "end": span.end,
                    }
                    for span in item.spans
                    if span.source_id == item.source_id and span.text
                ],
            }
            for item in revision_input.evidence_pack.items
        ],
        "executable_targets": [
            {
                "target_id": t.target_id,
                "dimension_id": t.dimension_id,
                "problems": list(t.problems),
                "instructions": list(t.instructions),
                "evidence_spans": [dict(s) for s in t.evidence_spans],
            }
            for t in targets
        ],
    }
    execution_snapshot_sha256 = sha256(
        json.dumps(execution_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return RevisionPlan(
        plan_id=plan_id,
        task_id=revision_input.task_id,
        base_version_id=revision_input.base_version_id,
        source_evaluation_id=revision_input.evaluation_id,
        base_content_sha256=revision_input.base_content_sha256,
        plan_revision=revision_input.plan_revision,
        evidence_pack_id=revision_input.evidence_pack_id,
        rubric_version=revision_input.rubric_version,
        targets=tuple(targets),
        protected_fact_claims=tuple(protected_claims),
        base_evidence_ids=tuple(base_evidence_ids),
        execution_snapshot_sha256=execution_snapshot_sha256,
        unmapped_priority_issues=tuple(unmapped_issues),
    )


_STYLE_KEYWORDS = (
    "restructure",
    "hook",
    "conversational",
    "tone",
    "scannable",
    "scene",
    "narrative",
    "engagement",
    "soften",
    "format",
)
_CLARIFY_KEYWORDS = (
    "explain",
    "gloss",
    "clarify",
    "contextual",
    "unfamiliar",
    "ambiguous",
    "explanation",
)
_QUOTED_TERM_RE = re.compile(r"'([^']{1,60})'|\"([^\"]{1,60})\"|“([^”]{1,60})”")


def _quoted_terms_into_content(text: str, content: str) -> List[str]:
    """Extract quoted terms that literally occur in the evaluated body text."""
    out: List[str] = []
    for match in _QUOTED_TERM_RE.finditer(text or ""):
        term = next((group for group in match.groups() if group), "").strip()
        if term and term in content and term not in out:
            out.append(term)
    return out


def _protected_fact_for_term(
    term: str, revision_input: FormalRevisionInput
) -> Optional[Dict[str, Any]]:
    needle = term.lower()
    for fact in revision_input.protected_fact_claims:
        if needle in str(fact.get("claim_text", "")).lower():
            return fact
    return None


def _original_excerpts_for_evidence(
    evidence_ids: Sequence[str], revision_input: FormalRevisionInput
) -> List[Dict[str, Any]]:
    items = {item.evidence_id: item for item in revision_input.evidence_pack.items}
    out: List[Dict[str, Any]] = []
    for evidence_id in evidence_ids:
        item = items.get(evidence_id)
        if item is None:
            continue
        for span in item.spans:
            if span.source_id == item.source_id and span.text:
                out.append(
                    {
                        "evidence_id": evidence_id,
                        "span_id": span.span_id,
                        "text": span.text,
                    }
                )
    return out


def build_execution_view(
    plan: RevisionPlan, revision_input: FormalRevisionInput
) -> Dict[str, Any]:
    """Build the minimal, evidence-bound view sent to the revision model.

    Raw evaluator prose, preserve strings, expected_check, reasons, examples and
    unmapped issues are never forwarded. Only restricted action templates and
    source excerpts from the canonical EvidencePack are included.
    """
    content = revision_input.base_content
    view: Dict[str, Any] = {
        "view_version": "s1-4b-execution-view-v1",
        "plan_id": plan.plan_id,
        "execution_snapshot_sha256": plan.execution_snapshot_sha256,
        "source_evaluation_id": revision_input.evaluation_id,
        "base_version_id": revision_input.base_version_id,
        "base_content_sha256": revision_input.base_content_sha256,
        "evidence_pack_id": revision_input.evidence_pack_id,
        "preserve_rules": list(plan.global_preserve),
        "requires_fact_recheck": True,
        "actions": [],
        "deferred": [],
        "actionable": False,
    }
    for target in plan.targets:
        feedback_text = " ".join(
            list(target.problems) + list(target.instructions)
        ).lower()
        terms = _quoted_terms_into_content(
            " ".join(list(target.problems) + list(target.instructions)), content
        )
        body_locations = [
            {
                "role": "body_location_only",
                "text": span.get("text", ""),
                "start": span.get("start"),
                "end": span.get("end"),
            }
            for span in target.evidence_spans
        ]
        action: Optional[Dict[str, Any]] = None
        if terms and any(keyword in feedback_text for keyword in _CLARIFY_KEYWORDS):
            term = terms[0]
            fact = _protected_fact_for_term(term, revision_input)
            evidence_ids = list(fact.get("evidence_ids") or []) if fact else []
            excerpts = _original_excerpts_for_evidence(evidence_ids, revision_input)
            if fact and evidence_ids and excerpts:
                action = {
                    "type": "CLARIFY_TERM_FROM_EVIDENCE",
                    "dimension_id": target.dimension_id,
                    "problem_summary": {
                        "kind": "POTENTIAL_AMBIGUITY",
                        "term": term,
                        "message": f"The term '{term}' may be ambiguous for the target audience.",
                    },
                    "template": (
                        "At the first occurrence of the term in the saved body, add a short "
                        "clarification only if the listed original excerpts explicitly support it; "
                        "otherwise leave the term unchanged and record a research gap. Do not add "
                        "people, dates, numbers, causal claims or cultural details."
                    ),
                    "evidence_ids": evidence_ids,
                    "original_excerpts": excerpts,
                    "body_locations": body_locations,
                }
            else:
                view["deferred"].append(
                    {
                        "dimension_id": target.dimension_id,
                        "reason": "NO_TRUSTED_EVIDENCE_BINDING_FOR_CLARIFICATION",
                    }
                )
        elif any(keyword in feedback_text for keyword in _STYLE_KEYWORDS):
            action = {
                "type": "STYLE_ONLY",
                "dimension_id": target.dimension_id,
                "problem_summary": {
                    "kind": "EXPRESSION_REVIEW",
                    "message": "Review expression quality for this dimension without changing facts.",
                },
                "template": (
                    "Adjust structure, tone, rhythm or platform expression only. Do not add, "
                    "delete, broaden, narrow or reinterpret any factual claim."
                ),
                "body_locations": body_locations,
            }
        if action is None:
            if not view["deferred"] or view["deferred"][-1].get("dimension_id") != target.dimension_id:
                view["deferred"].append(
                    {
                        "dimension_id": target.dimension_id,
                        "reason": "NO_SAFE_EXECUTABLE_ACTION",
                    }
                )
            continue
        view["actions"].append(action)
    view["actionable"] = bool(view["actions"])
    return view
