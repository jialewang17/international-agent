"""Host adapter between the canonical stores and the fact-review guard.

Every projection produced here is built from canonical server-side data:

* the saved body, its approved Part 1 audit and the canonical EvidencePack are
  read from the stores that own them;
* the plan under review is never copied back into the base projection, and the
  generator's self-reported ``evidence_map`` is never used as a candidate list.

The module performs no model call, writes no store and grants no permission.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from hashlib import sha256
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from api.claim_extraction import DeterministicClaimExtractor
from api.revision_fact_guard import (
    NON_FACTUAL_EXPRESSION,
    trusted_fragments,
)

#: Minimum length (characters) of an evaluation-feedback fragment that may be
#: treated as a leak marker. Shorter wording is too generic to be decisive.
LEAK_FRAGMENT_MIN_CHARS = 24
#: Minimum length (characters) of a trusted-corpus-independent n-gram.
LEAK_NGRAM_MIN_WORDS = 4
LEAK_NGRAM_MAX_WORDS = 8
#: Hard cap so that the outbound check stays bounded.
LEAK_FRAGMENT_LIMIT = 200

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*")


class FactBindingError(ValueError):
    """Fail-closed host-side fact binding error with a stable code."""

    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def _sha(text: str) -> str:
    return sha256((text or "").encode("utf-8")).hexdigest()


def _norm(text: str) -> str:
    return " ".join((text or "").split())


# --------------------------------------------------------------------------- #
# Base / plan / anchor projections
# --------------------------------------------------------------------------- #
def build_guard_base(revision_input: Any) -> Dict[str, Any]:
    """Build the trusted base projection of the revision input.

    ``verified_evidence`` is rebuilt from the approved Part 1 audit rows (the
    evidence the semantic judge actually cited), not from the plan under
    review. ``claim_traces`` is rebuilt from the source EvaluationResult.
    """
    part1_rows: Dict[str, Dict[str, Any]] = {}
    for row in revision_input.part1.get("claims") or []:
        if not isinstance(row, Mapping):
            continue
        claim_id = str(row.get("claim_id") or "")
        if not claim_id:
            continue
        part1_rows[claim_id] = dict(row)

    protected_ids = {str(row["claim_id"]) for row in revision_input.protected_fact_claims}
    traces: List[Dict[str, Any]] = []
    verified: Dict[str, List[str]] = {}
    for trace in revision_input.evaluation.claim_traces:
        claim_id = str(trace.claim_id)
        if claim_id not in protected_ids:
            continue
        row = part1_rows.get(claim_id)
        if row is None:
            raise FactBindingError(
                "PART1_ROW_MISSING",
                f"approved Part 1 has no row for protected claim {claim_id}",
            )
        detail = row.get("semantic_support_detail")
        selected = []
        if isinstance(detail, Mapping):
            for eid in detail.get("evidence_ids") or []:
                if isinstance(eid, str) and eid.strip() and eid not in selected:
                    selected.append(eid)
        if not selected:
            raise FactBindingError(
                "VERIFIED_EVIDENCE_MISSING",
                f"protected claim {claim_id} has no cited canonical evidence",
            )
        verified[claim_id] = list(selected)
        traces.append(
            {
                "claim_id": claim_id,
                "status": str(trace.status),
                "detail": str(trace.detail or ""),
            }
        )

    non_factual: List[Dict[str, Any]] = []
    for claim_id, row in sorted(part1_rows.items()):
        if str(row.get("claim_class") or "") != NON_FACTUAL_EXPRESSION:
            continue
        non_factual.append(
            {
                "claim_id": claim_id,
                "claim_text": str(row.get("claim_text") or ""),
                "claim_class": NON_FACTUAL_EXPRESSION,
                "content_version_id": revision_input.base_version_id,
            }
        )

    return {
        "body": revision_input.base_content,
        "content_sha256": revision_input.base_content_sha256,
        "content_version_id": revision_input.base_version_id,
        "task_id": revision_input.task_id,
        "evaluation_id": revision_input.evaluation_id,
        "evidence_pack_id": revision_input.evidence_pack_id,
        "claim_traces": traces,
        "verified_evidence": verified,
        "non_factual_claims": non_factual,
    }


def build_guard_anchors(revision_input: Any) -> Dict[str, Any]:
    """Build one canonical anchor per evidence item, with all original spans."""
    pack = revision_input.evidence_pack
    anchors: Dict[str, Any] = {}
    for item in pack.items:
        spans = [s for s in item.spans if s.source_id == item.source_id and s.text]
        if not spans:
            continue
        anchors[item.evidence_id] = {
            "evidence_id": item.evidence_id,
            "evidence_pack_id": pack.evidence_pack_id,
            "span_id": spans[0].span_id,
            "text": spans[0].text,
            "quote_sha256": _sha(spans[0].text),
            "spans": [
                {
                    "span_id": s.span_id,
                    "text": s.text,
                    "quote_sha256": _sha(s.text),
                }
                for s in spans
            ],
        }
    return anchors


def project_guard_plan(revision_input: Any, plan: Any) -> Dict[str, Any]:
    """Project the compiled plan into the guard's plan contract.

    ``protected_fact_claims`` comes from the *compiled plan*, because that is
    the set the generation actually executes. The original input's protected
    set is kept as an independent baseline by ``build_guard_base`` (its
    ``claim_traces`` are built from ``revision_input.protected_fact_claims``),
    so a plan that silently drops a protected fact is caught by
    ``check_base``'s BASE_CLAIM_SET before any model request.
    """
    return {
        "plan_id": plan.plan_id,
        "execution_snapshot_sha256": plan.execution_snapshot_sha256,
        "base_version_id": plan.base_version_id,
        "source_evaluation_id": plan.source_evaluation_id,
        "base_content_sha256": plan.base_content_sha256,
        "evidence_pack_id": plan.evidence_pack_id,
        "task_id": plan.task_id,
        "protected_fact_claims": [dict(row) for row in plan.protected_fact_claims],
    }


def project_guard_post(
    revision_input: Any,
    *,
    content_version_id: str,
    content: str,
    claim_ids: Sequence[str],
) -> Dict[str, Any]:
    """Project the newly persisted candidate version into the guard contract."""
    return {
        "task_id": revision_input.task_id,
        "evidence_pack_id": revision_input.evidence_pack_id,
        "parent_version_id": revision_input.base_version_id,
        "revision_of_evaluation_id": revision_input.evaluation_id,
        "content_version_id": content_version_id,
        "content": content,
        "claim_ids": list(claim_ids),
    }


def project_guard_part(part1: Any) -> Dict[str, Any]:
    """Project the backend Part 1 result into the guard contract."""
    data = asdict(part1) if is_dataclass(part1) else dict(part1)
    return {
        "task_id": str(data.get("task_id") or ""),
        "evidence_pack_id": str(data.get("evidence_pack_id") or ""),
        "content_version_id": str(data.get("content_version_id") or ""),
        "content_sha256": str(data.get("content_sha256") or ""),
        "status": str(data.get("status") or ""),
        "blocking_claim_ids": list(data.get("blocking_claim_ids") or []),
        "semantic_judge": dict(data.get("semantic_judge") or {}),
        "protected_fact_status": str(data.get("protected_fact_status") or ""),
        "non_factual_claim_ids": list(data.get("non_factual_claim_ids") or []),
        "claims": [dict(row) for row in (data.get("claims") or [])],
        "passed_claim_ids": list(data.get("passed_claim_ids") or []),
        "protected_fact_checks": [dict(row) for row in (data.get("protected_fact_checks") or [])],
    }


def build_candidate_rows(claims: Iterable[Any]) -> List[Dict[str, str]]:
    """Build the backend candidate rows for the coverage check."""
    rows: List[Dict[str, str]] = []
    for claim in claims:
        rows.append({"claim_id": str(claim.claim_id), "claim_text": str(claim.text)})
    return rows


def build_candidate_rows_from_text(text: str) -> List[Dict[str, str]]:
    """Extract the backend candidate rows directly from a saved body."""
    return build_candidate_rows(DeterministicClaimExtractor().extract(text))


# --------------------------------------------------------------------------- #
# Outbound expectations
# --------------------------------------------------------------------------- #
def trusted_prompt_corpus(parts: Sequence[str]) -> str:
    """Concatenate every legitimately forwarded prompt block."""
    return "\n".join(p for p in parts if isinstance(p, str) and p)


def feedback_leak_fragments(feedback_text: str, *, corpus: str) -> List[str]:
    """Derive evaluation-feedback fragments that must never reach the model.

    A fragment qualifies only when it contains a word that occurs nowhere in
    the trusted corpus. Wording that the corpus already contains (for example
    the task audience profile or the fixed action templates) is not a leak
    marker and is therefore not blocked.
    """
    corpus_words = {w.lower() for w in _WORD_RE.findall(corpus or "")}
    lowered_corpus = (corpus or "").lower()
    words = [w for w in _WORD_RE.findall(feedback_text or "")]
    found: List[str] = []
    for size in range(LEAK_NGRAM_MIN_WORDS, LEAK_NGRAM_MAX_WORDS + 1):
        for start in range(0, max(0, len(words) - size + 1)):
            chunk = words[start:start + size]
            text = " ".join(chunk)
            if len(text) < LEAK_FRAGMENT_MIN_CHARS:
                continue
            if text.lower() in lowered_corpus:
                continue
            if not any(w.lower() not in corpus_words for w in chunk):
                continue
            found.append(text)
    if not found:
        return []
    # Keep only maximal fragments: a shorter fragment contained in a longer one
    # adds no detection power.
    found.sort(key=len, reverse=True)
    kept: List[str] = []
    for text in found:
        if any(text in other for other in kept):
            continue
        kept.append(text)
        if len(kept) >= LEAK_FRAGMENT_LIMIT:
            break
    return kept


def _flatten_strings(value: Any, out: Optional[List[str]] = None) -> List[str]:
    """Collect every string that appears anywhere inside a nested structure."""
    if out is None:
        out = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            out.append(str(key))
            _flatten_strings(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _flatten_strings(item, out)
    return out


def revision_required_fragments(
    revision_input: Any,
    *,
    actions_fragment: str,
    evidence_text: str,
) -> List[str]:
    """Trusted blocks the revision user message has to contain verbatim.

    They are recomputed from the canonical stores, so a renderer that silently
    drops trusted material is detected.
    """
    return trusted_fragments(
        revision_input.base_content,
        task_context=revision_input.task_context,
        narrative_plan=revision_input.narrative_plan,
        actions_json=actions_fragment,
        evidence_text=evidence_text,
        master_content=revision_input.master_content,
    )


def revision_prompt_corpus(
    revision_input: Any,
    *,
    evidence_text: str,
    skill_text: str = "",
) -> str:
    """Every block that may legitimately appear in the revision user message."""
    return trusted_prompt_corpus(
        [
            revision_input.base_content,
            revision_input.master_content,
            evidence_text,
            skill_text,
            json_text(revision_input.task_context),
            json_text(revision_input.narrative_plan),
            json.dumps(revision_input.task_context, ensure_ascii=False),
            json.dumps(revision_input.narrative_plan, ensure_ascii=False),
        ]
        + _flatten_strings(revision_input.task_context)
        + _flatten_strings(revision_input.narrative_plan)
    )


def revision_forbidden_fragments(revision_input: Any, *, corpus: str) -> List[str]:
    """Evaluation-feedback wording that must never reach the revision model."""
    from api.revision_plan import collect_evaluation_feedback_text

    feedback = collect_evaluation_feedback_text(revision_input)
    return feedback_leak_fragments(feedback, corpus=corpus)


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


#: Companion fields that the genre contract prepends into the saved body.
#: They are displayed next to the body and therefore have to be part of it.
GENRE_DISPLAY_FIELDS = {
    "post": ("title_or_hook", "hashtags"),
    "news": ("headline", "dateline", "title_or_hook", "hashtags"),
    "feature": ("title_or_hook", "hashtags"),
    "indepth": ("title_or_hook", "hashtags"),
    "script": ("title_or_hook", "hashtags"),
    "faq": ("title_or_hook", "hashtags"),
}


def genre_display_fields(genre: str) -> Tuple[str, ...]:
    """The companion fields that are displayed with the saved body."""
    return GENRE_DISPLAY_FIELDS.get(str(genre or "").strip().lower(),
                                    ("title_or_hook", "hashtags"))


def create_prompt_required_fragments(ctx: Any, *, extra: Sequence[str] = ()) -> List[str]:
    """Trusted blocks the formal Create prompts have to contain verbatim."""
    from tools.content_master_gen import _evidence_projection, _task_projection

    parts = [
        json.dumps(_task_projection(ctx), ensure_ascii=False),
        json.dumps(ctx.narrative_plan.model_dump(mode="json"), ensure_ascii=False),
        json.dumps(_evidence_projection(ctx), ensure_ascii=False),
    ]
    parts.extend(str(item) for item in extra)
    return [part for part in parts if isinstance(part, str) and part.strip()]


def create_trusted_corpus(ctx: Any) -> str:
    """Every trusted block that may legitimately appear in a Create prompt.

    The corpus is built from the canonical store objects, never from the
    rendered prompt, so it can be used to decide whether a piece of material
    is already trusted or an untrusted leak.
    """
    from tools.content_master_gen import _evidence_projection, _task_projection

    return "\n".join(
        [
            json.dumps(_task_projection(ctx), ensure_ascii=False),
            json.dumps(ctx.narrative_plan.model_dump(mode="json"), ensure_ascii=False),
            json.dumps(_evidence_projection(ctx), ensure_ascii=False),
        ]
    )


def create_forbidden_fragments(ctx: Any, *, corpus: str) -> List[str]:
    """Raw user material that must never reach the model.

    The confirmed task excludes the raw user text from the prompt on purpose:
    the user's own wording is a creative requirement, not a factual source.
    The fragment is blocked only when the trusted corpus does not already
    contain it verbatim, so a Plan that legitimately quotes the material stays
    legal and the check never fires on trusted content.
    """
    raw = str(getattr(ctx.task_context, "user_materials", "") or "").strip()
    if len(raw) < LEAK_FRAGMENT_MIN_CHARS:
        return []
    if raw in (corpus or ""):
        return []
    return [raw]
