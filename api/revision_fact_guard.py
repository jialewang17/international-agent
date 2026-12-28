"""Additional fact-safety checks for server-owned, sentence-level formal records.

Local adaptation of the S1-4B-FACT-AUDIT-FIX1 reference module
``patch/api/revision_fact_guard.py`` (package SHA-256
6fccd1f64bbd728793ed0d4347c4104b985c3323e19ab5413262b0d5a375a47d) to the
real local contract of this repository.

Why the reference module could not be used unchanged
----------------------------------------------------
The reference module implements an all-factual sample contract. The real
pipeline additionally produces:

* non-factual expressions (server-classified question forms without a factual
  presupposition). They may be exempt from evidence, but they must still be
  bound to the exact saved body and still count towards text coverage;
* evidence items that carry several original spans ("multi-span quotes");
* question-form claims that do carry a factual presupposition. They stay
  factual claims and must be evidence-bound like any other fact;
* structured companion fields (title, subtitle, 5W, hashtags, ...). They are
  verified field by field against the body.

Every one of those adaptations keeps the original fail-closed behaviour: an
unsupported path is refused, never marked as passed.

Inputs must be independently loaded by the host. This layer never authenticates
a client-supplied verdict, proves entailment, or grants permission to publish.
No I/O. Exceptions contain stable codes, never prompts or model answers.
"""
import hashlib
import json
import re
from functools import wraps
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple


class FactReviewRequired(ValueError):
    """Stop this transition and keep the previous version intact."""


def _need(ok, code):
    if not ok:
        raise FactReviewRequired(code)


def _checked(fn):
    @wraps(fn)
    def check(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FactReviewRequired:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
            raise FactReviewRequired("INVALID_FACT_RECORD") from None
    return check


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm(text):
    return " ".join(text.split())


def _ids(items, allow_empty=False):
    _need(type(items) is list and (items or allow_empty)
          and all(type(x) is str and x.strip() for x in items)
          and len(items) == len(set(items)), "BAD_ID_LIST")
    return set(items)


def _index(rows, key="claim_id"):
    _need(type(rows) is list, "BAD_ROWS")
    _ids([r[key] for r in rows], allow_empty=True)
    return {r[key]: r for r in rows}


#: Local contract constants. A factual claim always needs canonical evidence;
#: a non-factual expression never does, but it still has to be covered.
FACTUAL_CLAIM = "FACTUAL_CLAIM"
NON_FACTUAL_EXPRESSION = "NON_FACTUAL_EXPRESSION"
QUESTION_FORM = "QUESTION_FORM"
FACTUAL_PRESUPPOSITION = "FACTUAL_PRESUPPOSITION"


def _row_class(row: Mapping[str, Any]) -> str:
    value = str(row.get("claim_class") or "").strip().upper()
    if value == NON_FACTUAL_EXPRESSION:
        return NON_FACTUAL_EXPRESSION
    if value in (FACTUAL_CLAIM, FACTUAL_PRESUPPOSITION):
        return FACTUAL_CLAIM
    return FACTUAL_CLAIM


def _expected_units(body: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Every reviewable unit of a body: prose sentences and pure tag lines.

    The general prose extractor skips a pure hashtag line, but the local
    pipeline still submits such a line to Part 1. Both sources are kept
    apart: a missing prose sentence is a dropped candidate, while a missing
    tag line is body text that nothing covers.
    """
    from api.claim_extraction import DeterministicClaimExtractor
    from api.source_text_index import revision_tag_lines

    prose: Dict[str, str] = {}
    for claim in DeterministicClaimExtractor().extract(body):
        prose[claim.claim_id] = claim.text
    tags: Dict[str, str] = {}
    for _start, _end, _line, normalized in revision_tag_lines(body):
        tags["clm_" + _sha(normalized)] = normalized
    return prose, tags


def _cover(body, rows):
    """Every non-space character must be accounted for in plain prose.

    Accept repeats of an already reviewed sentence (the extractor deduplicates).
    Do not globally strip punctuation, numbers, negation, tags or list signs.
    ``rows`` may mix factual claims and non-factual expressions; both have to
    be present in the body, and the set of extracted sentences has to match the
    submitted rows exactly so that no candidate can be dropped silently.
    """
    from api.claim_extraction import _clean_markdown_prefix

    # The extractor strips line-leading Markdown structure markers (headings,
    # bullets, ordered lists) before it fingerprints a sentence. Compare the
    # body in that same representation, otherwise a normal list item such as
    # "1. Another fact." cannot be covered by its own extracted claim.
    # _clean_markdown_prefix is shared with the extractor, so signs, decimals,
    # digits, negation and factual wording are never removed here; claim_id is
    # untouched because extraction itself is unchanged.
    normalized_lines = [
        _clean_markdown_prefix(line.strip())
        for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    text = _norm(" ".join(normalized_lines))
    keys = {}
    for cid, r in rows.items():
        sentence = _norm(r["claim_text"])
        _need(sentence and cid == "clm_" + _sha(sentence), "CLAIM_IDENTITY")
        keys[sentence] = cid
    # A separate comparison prevents a list of arbitrary small fragments
    # from being used in place of complete reviewed sentences.
    prose_units, tag_units = _expected_units(body)
    prose_texts = set(prose_units.values())
    tag_texts = set(tag_units.values())
    prose_rows = {cid: s for s, cid in keys.items() if s in prose_texts}
    tag_rows = {cid: s for s, cid in keys.items() if s in tag_texts}
    _need(len(prose_rows) + len(tag_rows) == len(keys), "EXTRACTED_SET")
    _need(prose_texts == set(prose_rows.values()), "EXTRACTED_SET")
    _need(not (set(tag_rows.values()) - tag_texts), "EXTRACTED_SET")
    _need(not (tag_texts - set(tag_rows.values())), "TEXT_NOT_COVERED")
    pos, seen = 0, set()
    ordered = sorted(keys, key=len, reverse=True)
    while pos < len(text):
        hit = next((s for s in ordered if text.startswith(s, pos)), None)
        _need(hit is not None, "TEXT_NOT_COVERED")
        seen.add(keys[hit])
        pos += len(hit)
        if pos < len(text):
            _need(text[pos] == " " or hit.endswith((".", "。", "?", "？", "!", "！")),
                  "PARTIAL_TOKEN")
            pos += int(text[pos] == " ")
    _need(seen == set(rows) and seen, "CLAIM_NOT_IN_BODY")


@_checked
def check_candidate(body, rows):
    """Before judging, compare server-extracted rows with the whole plain body.

    Pass all candidates including questions and unclassified sentences. Do
    not infer factuality from this result or use the generator's evidence_map
    as the list of candidates.
    """
    _cover(body, _index(rows))


def _registry(anchors, pack_id):
    """Validate the canonical evidence anchors.

    One anchor per canonical evidence id. An anchor may carry several
    original spans; the first span is the anchor text and every span keeps
    its own hash, so a substituted excerpt cannot pass. An anchor without an
    explicit span list is treated as a single-span anchor.
    """
    _need(type(anchors) is dict and anchors, "NO_CANONICAL_PACK")
    for eid, a in anchors.items():
        _need(type(eid) is str and eid.strip(), "BAD_ID_LIST")
        _need(a["evidence_pack_id"] == pack_id and a["text"].strip()
              and _sha(a["text"]) == a["quote_sha256"], "SPAN_MISMATCH")
        spans = a.get("spans")
        if spans is None:
            spans = [
                {
                    "span_id": a.get("span_id", ""),
                    "text": a["text"],
                    "quote_sha256": a["quote_sha256"],
                }
            ]
        _need(type(spans) is list and spans, "SPAN_MISMATCH")
        for span in spans:
            _need(type(span) is dict and span["text"].strip()
                  and _sha(span["text"]) == span["quote_sha256"], "SPAN_MISMATCH")
        _need(spans[0]["text"] == a["text"], "SPAN_MISMATCH")


def _anchor_spans(anchor: Mapping[str, Any]) -> List[Dict[str, Any]]:
    spans = anchor.get("spans")
    if isinstance(spans, list) and spans:
        return [dict(s) for s in spans]
    return [
        {
            "span_id": anchor.get("span_id", ""),
            "text": anchor.get("text", ""),
            "quote_sha256": anchor.get("quote_sha256", ""),
        }
    ]


def _non_factual_rows(base: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    rows = base.get("non_factual_claims") or []
    _need(type(rows) is list, "BAD_ROWS")
    indexed = _index(rows)
    for cid, row in indexed.items():
        _need(_row_class(row) == NON_FACTUAL_EXPRESSION, "NON_FACTUAL_NOT_EXEMPT")
        _need(str(row.get("content_version_id") or "") == str(base.get("content_version_id") or ""),
              "NON_FACTUAL_NOT_BOUND")
    return indexed


@_checked
def check_base(base, plan, anchors):
    """Before generation. Requires the host's already approved base Part 1.

    ``base.verified_evidence`` and the anchors must be built by the host from
    the canonical stores, never copied back from the plan under review.
    """
    _registry(anchors, base["evidence_pack_id"])
    for field in ("task_id", "evidence_pack_id"):
        _need(base[field] and base[field] == plan[field], "BASE_SCOPE")
    _need(base["content_version_id"] and base["evaluation_id"]
          and base["content_version_id"] == plan["base_version_id"]
          and base["evaluation_id"] == plan["source_evaluation_id"]
          and _sha(base["body"]) == base["content_sha256"] == plan["base_content_sha256"],
          "BASE_BINDING")
    traces = _index(base["claim_traces"])
    protected = _index(plan["protected_fact_claims"])
    _need(traces.keys() == protected.keys(), "BASE_CLAIM_SET")
    non_factual = _non_factual_rows(base)
    covered = dict(protected)
    for cid, row in non_factual.items():
        _need(cid not in covered, "BASE_CLAIM_SET")
        covered[cid] = row
    _cover(base["body"], covered)
    for cid, r in protected.items():
        _need(_ids(r["evidence_ids"]) == _ids(base["verified_evidence"][cid]), "BASE_EVIDENCE")
        _need(traces[cid]["status"] == "supported" and r["claim_class"] == FACTUAL_CLAIM
              and r["semantic_support_status"] == "SUPPORTED"
              and r["original_span_status"] == "ORIGINAL_SPAN_AVAILABLE"
              and _ids(r["evidence_ids"]) <= anchors.keys(), "BASE_SUPPORT")


DIMS = frozenset(("genre_platform_fit", "cross_cultural_comprehensibility",
                  "audience_fit", "narrative_engagement_potential",
                  "naturalness_non_sloganeering", "cultural_expression_quality"))
STYLE = ("Adjust structure, tone, rhythm or platform expression only. Do not add, "
         "delete, broaden, narrow or reinterpret any factual claim.")
CLARIFY = ("At the first occurrence of the term in the saved body, add a short "
           "clarification only if the listed original excerpts explicitly support it; "
           "otherwise leave the term unchanged and record a research gap. Do not add "
           "people, dates, numbers, causal claims or cultural details.")


@_checked
def checked_actions(base, plan, anchors, view):
    """Return fresh JSON for the action slot only. Never serialize plan/targets.

    Unknown action forms require a reviewed adapter. The host binds all other
    slots (e.g. task context, fixed system text) independently.
    """
    check_base(base, plan, anchors)
    for key in ("plan_id", "execution_snapshot_sha256", "base_version_id",
                "source_evaluation_id", "base_content_sha256", "evidence_pack_id"):
        _need(view[key] and view[key] == plan[key], "VIEW_BINDING")
    _need(view["view_version"] == "s1-4b-execution-view-v1"
          and view["requires_fact_recheck"] is True and view["actionable"] is True
          and view["preserve_rules"] == ["verified_facts", "confirmed_task_context",
                                         "target_language", "evidence_scope_only"],
          "VIEW_RULES")
    body, safe = base["body"], []
    for a in view["actions"]:
        dim, kind = a["dimension_id"], a["type"]
        _need(dim in DIMS and type(a["body_locations"]) is list, "ACTION_LOCATION")
        locs = []
        for loc in a["body_locations"]:
            lo, hi = loc["start"], loc["end"]
            _need(type(lo) is int and type(hi) is int and 0 <= lo < hi <= len(body)
                  and loc["role"] == "body_location_only" and body[lo:hi] == loc["text"],
                  "ACTION_LOCATION")
            locs.append(dict(start=lo, end=hi, text=body[lo:hi], role="body_location_only"))
        item = dict(dimension_id=dim, type=kind, body_locations=locs)
        if kind == "STYLE_ONLY":
            item.update(template=STYLE, problem_summary=dict(kind="EXPRESSION_REVIEW",
                        message="Review expression quality for this dimension without changing facts."))
        elif kind == "CLARIFY_TERM_FROM_EVIDENCE":
            term = a["problem_summary"]["term"]
            _need(re.fullmatch(r"[\w’'-]+(?: [\w’'-]+){0,5}", term), "TERM_FORM")
            token = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)")
            _need(any(token.search(x["text"]) for x in locs), "TERM_LOCATION")
            excerpts = []
            ids = _ids(a["evidence_ids"])
            _need(ids <= anchors.keys(), "UNKNOWN_EVIDENCE")
            for eid in a["evidence_ids"]:
                src = anchors[eid]
                spans = _anchor_spans(src)
                _need(src.get("span_id") and any(token.search(s["text"]) for s in spans),
                      "TERM_SOURCE")
                for span in spans:
                    excerpts.append(
                        dict(evidence_id=eid, span_id=span["span_id"], text=span["text"])
                    )
            item.update(template=CLARIFY, evidence_ids=list(a["evidence_ids"]),
                        original_excerpts=excerpts, problem_summary=dict(
                            kind="POTENTIAL_AMBIGUITY", term=term,
                            message=f"The term '{term}' may be ambiguous for the target audience."))
        else:
            raise FactReviewRequired("UNKNOWN_ACTION")
        _need(item == a, "UNTRUSTED_ACTION_FIELD")
        safe.append(item)
    _need(safe, "NO_SAFE_ACTION")
    return json.dumps(safe, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@_checked
def check_outbound(
    messages,
    *,
    expected_system_sha256,
    expected_user_sha256,
    required_user_fragments: Sequence[str] = (),
    forbidden_user_fragments: Sequence[str] = (),
):
    """Bind final text-only SDK messages to an independent trusted rendering.

    ``expected_*_sha256`` come from a trusted rendering that is built from the
    fixed template, the confirmed context, the saved body and the already
    verified action slot. They are never computed from the message that is
    being checked.

    ``required_user_fragments`` are recomputed by the host from the canonical
    stores (not from the rendered message) and must appear verbatim in the
    user message. ``forbidden_user_fragments`` are advisory evaluation wording
    or other untrusted material that must not appear at all.
    """
    _need(type(messages) is list and len(messages) == 2, "PROMPT_SHAPE")
    for msg, role, digest in zip(messages, ("system", "user"),
                                 (expected_system_sha256, expected_user_sha256)):
        _need(type(msg) is dict and set(msg) == {"role", "content"}
              and msg["role"] == role and isinstance(msg["content"], str)
              and msg["content"].strip() and _sha(msg["content"]) == digest, "PROMPT_DRIFT")
    user = messages[1]["content"]
    for fragment in required_user_fragments:
        _need(isinstance(fragment, str) and fragment and fragment in user,
              "PROMPT_MISSING_TRUSTED_BLOCK")
    for fragment in forbidden_user_fragments:
        _need(isinstance(fragment, str) and fragment not in user, "PROMPT_LEAK")


def _support(row, anchors):
    sem = row["semantic_support_detail"]
    tr, sp = row["evidence_traceability_detail"], row["original_span_detail"]
    question = str(row.get("question_classification") or "NOT_QUESTION_FORM")
    expected_class = FACTUAL_PRESUPPOSITION if question == FACTUAL_PRESUPPOSITION else FACTUAL_CLAIM
    _need(row["claim_class"] == FACTUAL_CLAIM and sem.get("claim_class", "") == expected_class
          and row["claim_gate_status"] == "PASSED" and row["blocking_reasons"] == []
          and row["semantic_support_status"] == "SUPPORTED"
          and row["claim_trace_status"] == "supported"
          and all(sem.get(k) == [] for k in
                  ("unsupported_aspects", "contradictions", "missing_information")),
          "CLAIM_NOT_SUPPORTED")
    linked = _ids(row["candidate_evidence_ids"])
    _need(row["evidence_traceability_status"] == tr["status"] == "TRACEABLE_TO_CANONICAL_PACK"
          and row["original_span_status"] == sp["status"] == "ORIGINAL_SPAN_AVAILABLE"
          and tr["missing_from_pack_evidence_ids"] == tr["missing_source_evidence_ids"] == []
          and sp["missing_span_evidence_ids"] == []
          and _ids(sem["evidence_ids"]) <= linked <= anchors.keys()
          and linked == _ids(tr["candidate_evidence_ids"]) == _ids(tr["traceable_evidence_ids"])
          == _ids(sp["available_evidence_ids"]), "EVIDENCE_NOT_BOUND")


def _exempt(row):
    """A server-classified non-factual expression stays coverage-bound only."""
    sem = row["semantic_support_detail"]
    _need(row["claim_class"] == NON_FACTUAL_EXPRESSION
          and row.get("question_classification") == NON_FACTUAL_EXPRESSION
          and QUESTION_FORM in list(row.get("structural_flags") or [])
          and row["claim_gate_status"] == NON_FACTUAL_EXPRESSION
          and row["blocking_reasons"] == []
          and row["semantic_support_status"] == "NOT_APPLICABLE"
          and sem.get("evidence_ids", []) == []
          and sem.get("claim_class", "") in ("", NON_FACTUAL_EXPRESSION),
          "NON_FACTUAL_NOT_EXEMPT")


@_checked
def check_result(base, plan, anchors, post, part):
    """After Part 1, before Part 3. Success means consistency only."""
    check_base(base, plan, anchors)
    for field in ("task_id", "evidence_pack_id"):
        _need(base[field] == post[field] == part[field], "NEW_SCOPE")
    _need(post["parent_version_id"] == base["content_version_id"]
          and post["revision_of_evaluation_id"] == base["evaluation_id"]
          and post["content_version_id"] and post["content_version_id"] != base["content_version_id"]
          and post["content_version_id"] == part["content_version_id"]
          and _sha(post["content"]) == part["content_sha256"], "NEW_BINDING")
    judge = part["semantic_judge"]
    _need(part["status"] == "PASS" and part["blocking_claim_ids"] == []
          and judge["status"] == "APPLIED"
          and judge["preservation_status"] == part["protected_fact_status"] == "FULLY_PRESERVED",
          "PART1_NOT_CLEAR")
    claims = _index(part["claims"])
    factual = {cid for cid, row in claims.items() if _row_class(row) == FACTUAL_CLAIM}
    non_factual = set(claims) - factual
    _need(_ids(post["claim_ids"]) == set(claims), "NEW_CLAIM_SET")
    _need(set(part["passed_claim_ids"]) == factual, "NEW_CLAIM_SET")
    _need(set(part["non_factual_claim_ids"]) == non_factual, "NEW_CLAIM_SET")
    _need(int(judge["qualified_new_claim_count"]) == len(factual), "NEW_CLAIM_SET")
    _cover(post["content"], claims)
    for row in claims.values():
        if _row_class(row) == FACTUAL_CLAIM:
            _support(row, anchors)
        else:
            _exempt(row)
    old = _index(plan["protected_fact_claims"])
    checks = _index(part["protected_fact_checks"], "protected_claim_id")
    _need(checks.keys() == old.keys() and judge["protected_fact_check_count"] == len(old),
          "INCOMPLETE_PRESERVATION")
    for cid, r in checks.items():
        ids = r["matched_new_claim_ids"]
        _need(r["protected_claim_text"] == old[cid]["claim_text"]
              and r["preservation_status"] == "FULLY_PRESERVED"
              and r["traceable"] is True and r["unqualified_matched_new_claim_ids"] == []
              # A pure interactional question must never be cited as the
              # preservation basis for a deleted protected fact. Only factual
              # rows can carry protected factual content.
              and _ids(ids) <= factual
              and [claims[i]["claim_text"] for i in ids] == r["matched_new_claim_texts"],
              "PRESERVATION_NOT_BOUND")


@_checked
def check_structured_fields(body, fields):
    """Verify structured companion fields against the saved body.

    A companion field may only mirror a statement that is already part of the
    reviewed body. Labels are kept so that a ``when`` value and a ``who``
    value are never treated as the same assertion.
    """
    from api.claim_extraction import DeterministicClaimExtractor
    from api.source_text_index import revision_tag_lines

    texts = {c.text for c in DeterministicClaimExtractor().extract(body)}
    texts.update(row[3] for row in revision_tag_lines(body))
    normalized = {" ".join(t.split()) for t in texts}

    def fail(field: str) -> None:
        raise FactReviewRequired("UNSUPPORTED_NEW_FACT")

    def mirror(field: str, value: Any, labels: Iterable[str] = ()) -> None:
        if isinstance(value, Mapping):
            for k, v in value.items():
                if not isinstance(k, str) or not k.strip() or v in (None, "", [], {}):
                    fail(field)
                mirror(field, v, list(labels) + [k])
        elif isinstance(value, list):
            for item in value:
                mirror(field, item, labels)
        elif isinstance(value, str):
            statement = ": ".join((*labels, value))
            if " ".join(statement.split()) not in normalized:
                fail(field)
        else:
            fail(field)

    for field, value in (fields or {}).items():
        if value in (None, "", [], {}):
            continue
        if field == "hashtags":
            for tag in value:
                if not re.fullmatch(r"#\w+", tag) or not any(tag in t.split() for t in texts):
                    fail(field)
        else:
            mirror(field, value)


@_checked
def check_display_fields(body: str, fields: Mapping[str, Any], plain_fields: Sequence[str]):
    """Verify the companion fields that are displayed next to the body.

    Only the fields listed in ``plain_fields`` are checked: those are the
    ones the genre contract prepends into the saved body, so their text has
    to be present verbatim there. A field that carries a statement the body
    does not contain would be public copy that no candidate review ever sees.

    Structured companion fields that are *not* part of the body (5W, wire
    plan, used quotes) are verified by :func:`check_structured_fields`
    against their own label mirror and are not covered here.
    """
    from api.claim_extraction import DeterministicClaimExtractor
    from api.source_text_index import revision_tag_lines

    texts = {c.text for c in DeterministicClaimExtractor().extract(body)}
    texts.update(row[3] for row in revision_tag_lines(body))
    normalized = {" ".join(t.split()) for t in texts}

    def fail(field: str) -> None:
        raise FactReviewRequired("UNSUPPORTED_NEW_FACT")

    for field in list(plain_fields or ()):
        if not isinstance(field, str) or field not in (fields or {}):
            continue
        value = fields[field]
        if value in (None, "", [], {}):
            continue
        if field == "hashtags":
            for tag in value:
                if not re.fullmatch(r"#\w+", tag) or not any(tag in t.split() for t in texts):
                    fail(field)
            continue
        if isinstance(value, str):
            if " ".join(value.split()) not in normalized:
                fail(field)
            continue
        check_structured_fields(body, {field: value})


def message_payload(messages: Sequence[Any]) -> List[Dict[str, str]]:
    """Normalize SDK messages into the dict shape the outbound review expects.

    The whole list is kept, so an additional message is detected by the
    message-shape check instead of being silently dropped. Only the first
    two messages may carry the system and user roles.
    """
    payload: List[Dict[str, str]] = []
    for index, message in enumerate(messages):
        if isinstance(message, Mapping):
            content = message.get("content", "")
        else:
            content = getattr(message, "content", "")
        payload.append({
            "role": "system" if index == 0 else "user",
            "content": content if isinstance(content, str) else "",
        })
    return payload


def check_untrusted_delimiter(content: str) -> None:
    """The reviewed content must not be able to close its own delimiter.

    The untrusted body is wrapped in ``<untrusted_content>`` so that it can
    never pose as an instruction. A body that carries the delimiter itself
    could break out of that block, so it is refused instead of being
    silently re-wrapped.
    """
    _need(isinstance(content, str), "PROMPT_SHAPE")
    _need("<untrusted_content>" not in content and "</untrusted_content>" not in content,
          "PROMPT_SHAPE")


#: Companion fields that carry factual assertions even though they are not
#: prepended into the reviewed body. ``wire_plan`` is editorial strategy and
#: therefore not a factual claim.
FACTUAL_COMPANION_FIELDS = ("five_w", "quotes_used")


@_checked
def check_companion_facts(
    body: str,
    fields: Mapping[str, Any],
    *,
    evidence_statements: Sequence[str] = (),
) -> None:
    """Verify factual companion fields against the reviewed body or canonical evidence.

    A displayed companion field that asserts a fact must be grounded in
    something the server actually reviewed: either the saved body or a
    statement from the canonical EvidencePack. Being outside the body is not
    an exemption. Structured editorial strategy (``wire_plan``) is not a
    factual claim and is left to the existing field contracts.
    """
    from api.claim_extraction import DeterministicClaimExtractor
    from api.source_text_index import revision_tag_lines

    texts = {c.text for c in DeterministicClaimExtractor().extract(body)}
    texts.update(row[3] for row in revision_tag_lines(body))
    body_normalized = [" ".join(t.split()) for t in texts]
    evidence_normalized = [
        " ".join(str(item).split())
        for item in (evidence_statements or ()) if str(item).strip()
    ]

    def fail(field: str) -> None:
        raise FactReviewRequired("UNSUPPORTED_NEW_FACT")

    def in_body(statement: str) -> bool:
        return statement in body_normalized

    def in_evidence(value: str) -> bool:
        needle = value.lower()
        return any(needle in statement.lower() for statement in evidence_normalized)

    for field in FACTUAL_COMPANION_FIELDS:
        value = (fields or {}).get(field)
        if value in (None, "", [], {}):
            continue
        if field == "quotes_used":
            if not isinstance(value, list):
                fail(field)
            for quote in value:
                if not isinstance(quote, str) or not quote.strip():
                    fail(field)
                needle = " ".join(quote.split())
                # A quote is a continuous passage, not a whole sentence.
                # Case may differ between the model's quote and the body.
                if not (any(needle.lower() in passage.lower() for passage in body_normalized)
                        or in_evidence(needle)):
                    fail(field)
            continue
        if not isinstance(value, Mapping):
            fail(field)
        for label, item in value.items():
            if not isinstance(label, str) or not label.strip():
                fail(field)
            stack = [(label, item)]
            while stack:
                key, current = stack.pop()
                if current in (None, "", [], {}):
                    fail(field)
                if isinstance(current, Mapping):
                    for sub_key, sub_value in current.items():
                        if not isinstance(sub_key, str) or not sub_key.strip():
                            fail(field)
                        stack.append((key + ": " + sub_key, sub_value))
                elif isinstance(current, (list, tuple)):
                    for sub_value in current:
                        stack.append((key, sub_value))
                elif isinstance(current, str):
                    plain = " ".join(current.split())
                    statement = " ".join((key + ": " + current).split())
                    # Mirror a reviewed body statement with its label, or
                    # ground the plain value in a canonical evidence statement.
                    if not (in_body(statement) or in_evidence(plain)):
                        fail(field)
                else:
                    fail(field)


def trusted_fragments(body: str, *, task_context: Mapping[str, Any],
                      narrative_plan: Mapping[str, Any], actions_json: str,
                      evidence_text: str, master_content: str) -> List[str]:
    """Recompute the trusted blocks the outbound user message must contain.

    The fragments are derived from the canonical stores, not from the rendered
    prompt, so a renderer that silently drops trusted material is detected.
    """
    fragments = [
        json.dumps(task_context, ensure_ascii=False),
        json.dumps(narrative_plan, ensure_ascii=False),
        actions_json,
        body,
        master_content,
        evidence_text,
    ]
    return [f for f in fragments if isinstance(f, str) and f.strip()]
