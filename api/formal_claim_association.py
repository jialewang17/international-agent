"""S1-2: formal Claim <-> candidate evidence_map association.

Deterministic, read-only structural linkage between

* formal Claims extracted from a saved ContentVersion (ClaimStore snapshots,
  stable ``clm_...`` IDs), and
* the model's candidate ``evidence_map`` rows stored on that same version
  (local ``C1``/``C2`` IDs kept in the candidate namespace only).

Candidate rows are linked to formal Claims only by anchoring their
``claim_text`` to the saved content text and intersecting that span with the
formal Claim sentence occurrences. Evidence IDs are accepted only when they
exist in the version's canonical EvidencePack. This module never mutates
ClaimStore, never rewrites Claim.text and never produces a semantic-support,
Fact Lock, verification or approval verdict: every support status stays
``NOT_EVALUATED`` and original-source verification stays ``NOT_VERIFIED``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from api.claim_store import ClaimStore, ClaimStoreError
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from api.schemas import Claim, ContentVersion, EvidencePack
from api.source_text_index import SourceTextIndex, build_source_text_index
from api.text_anchor import CLAIM_TRAILING_PUNCT, locate_claim_text_spans
from api.versioning import ContentVersionStore, VersioningError

FORMAL_CONTENT_ROLES = frozenset({"master", "target"})

NOT_EVALUATED = "NOT_EVALUATED"
NOT_VERIFIED = "NOT_VERIFIED"
HUMAN_PENDING = "PENDING"

CANDIDATE_LINKED = "CANDIDATE_LINKED"
PENDING_REVIEW = "PENDING_REVIEW"

LINK_STATUS_TARGET_LINKED = "TARGET_LINKED_TO_MASTER"
LINK_STATUS_MASTER_LINKED = "MASTER_LINKED_TO_TARGET"
LINK_STATUS_MASTER_NO_TARGET = "MASTER_WITHOUT_TARGET"
LINK_STATUS_LEGACY = "LEGACY"

INPUT_STATUS_ASSEMBLED = "ASSEMBLED_NOT_EVALUATED"

SOURCE_PRESENT = "SOURCE_PRESENT"
SOURCE_MISSING = "SOURCE_MISSING"
SPAN_AVAILABLE = "ORIGINAL_SPAN_AVAILABLE"
SPAN_MISSING = "ORIGINAL_SPAN_MISSING"


class FormalClaimAssociationError(ValueError):
    """Canonical formal association/evaluation-input integrity failure."""

    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def is_formal_content_version(version: ContentVersion) -> bool:
    return version.content_role in FORMAL_CONTENT_ROLES


@dataclass(frozen=True, slots=True)
class FormalClaimAssociation:
    """Read-only association snapshot; all semantic statuses stay unevaluated."""

    content_version_id: str
    task_id: str
    evidence_pack_id: str
    content_role: str
    language: str
    plan_revision: Optional[int]
    master_ref: Optional[str]
    content_sha256: str
    formal_claim_ids: Tuple[str, ...]
    claims: Tuple[Dict[str, Any], ...]
    candidate_references: Tuple[Dict[str, Any], ...]
    edges: Tuple[Dict[str, Any], ...]
    linked_claim_ids: Tuple[str, ...]
    unlinked_claim_ids: Tuple[str, ...]
    unlinked_claims: Tuple[Dict[str, Any], ...]
    unresolved_candidate_rows: Tuple[Dict[str, Any], ...]
    out_of_pack_evidence_refs: Tuple[Dict[str, Any], ...]
    evidence_provenance: Tuple[Dict[str, Any], ...]
    unlocated_claim_ids: Tuple[str, ...]
    claim_evidence_association_status: str = NOT_EVALUATED
    semantic_support_status: str = NOT_EVALUATED
    original_source_verification_status: str = NOT_VERIFIED
    human_review: str = HUMAN_PENDING


@dataclass(frozen=True, slots=True)
class FormalEvaluationInput:
    """Trusted evaluation input contract assembled from server-side stores."""

    input_status: str
    task_id: str
    content_version_id: str
    content_role: str
    language: str
    plan_revision: Optional[int]
    master_ref: Optional[str]
    evidence_pack_id: str
    content_sha256: str
    master_target_link_status: str
    master_version_id: str
    linked_target_version_ids: Tuple[str, ...]
    canonical_evidence_pack: Dict[str, Any]
    claim_association: FormalClaimAssociation
    semantic_support_status: str = NOT_EVALUATED
    human_review: str = HUMAN_PENDING


def _content_sha(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def _edge_id(
    content_version_id: str,
    row_index: int,
    candidate_claim_id: str,
    formal_claim_id: str,
) -> str:
    payload = "\x00".join(
        (content_version_id, str(row_index), candidate_claim_id, formal_claim_id)
    )
    return "cle_" + sha256(payload.encode("utf-8")).hexdigest()


def _safe_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _evidence_provenance(pack: EvidencePack) -> List[Dict[str, Any]]:
    """Evidence-level statuses kept separate from any semantic judgment."""
    source_by_id = {source.source_id: source for source in pack.sources}
    seen: set[str] = set()
    records: List[Dict[str, Any]] = []
    for item in pack.items:
        if item.evidence_id in seen:
            raise FormalClaimAssociationError(
                "EVIDENCE_PACK_INVALID",
                f"duplicate evidence_id in canonical pack: {item.evidence_id}",
            )
        seen.add(item.evidence_id)
        source = source_by_id.get(item.source_id)
        spans: List[Dict[str, Any]] = []
        for span in item.spans or []:
            if (
                span.source_id == item.source_id
                and isinstance(span.text, str)
                and span.text.strip()
            ):
                spans.append(
                    {
                        "span_id": span.span_id,
                        "source_id": span.source_id,
                        "text": span.text,
                        "start": span.start,
                        "end": span.end,
                    }
                )
        records.append(
            {
                "evidence_id": item.evidence_id,
                "source_id": item.source_id,
                "category": item.category,
                "evidence_existence_status": "IN_CANONICAL_PACK",
                "source_binding_status": SOURCE_PRESENT if source else SOURCE_MISSING,
                "source_type": source.source_type if source else "",
                "source_title": source.title if source else "",
                "source_locator": source.uri if source else "",
                "original_span_status": SPAN_AVAILABLE if spans else SPAN_MISSING,
                "original_span_available": bool(spans),
                "original_spans": spans,
                "evidence_statement_present": bool(
                    isinstance(item.statement, str) and item.statement.strip()
                ),
                "evidence_statement_role": "EVIDENCE_SUMMARY_NOT_ORIGINAL_QUOTE",
                "semantic_support_status": NOT_EVALUATED,
                "original_source_verification": NOT_VERIFIED,
            }
        )
    return records


def _structural_flags(
    version: ContentVersion,
    claim: Claim,
    index: SourceTextIndex,
) -> List[str]:
    flags: List[str] = []
    if claim.text.rstrip().endswith(("?", "？")):
        flags.append("QUESTION_FORM")
    if version.content_role == "master":
        occurrences = [o for o in index.occurrences if o.claim_id == claim.claim_id]
        if occurrences:
            content = version.content
            lead = len(content) - len(content.lstrip())
            first_newline = content.find("\n")
            first_line_end = first_newline if first_newline >= 0 else len(content)
            first = sorted(occurrences, key=lambda o: o.start)[0]
            if (
                first.start == lead
                and first.end <= first_line_end
                and first_line_end < len(content)
            ):
                flags.append("LEADING_TITLE_LINE")
    return flags


def build_claim_evidence_association(
    version: ContentVersion,
    claims: Sequence[Claim],
    evidence_pack: EvidencePack,
) -> FormalClaimAssociation:
    """Build deterministic candidate-reference -> formal-Claim linkage.

    Pure read-only calculation over one ContentVersion snapshot, its exact
    Claim snapshots and one canonical EvidencePack. No store access, no writes.
    """
    if not isinstance(version, ContentVersion):
        raise FormalClaimAssociationError("VERSION_INVALID", "version must be ContentVersion")
    if not isinstance(evidence_pack, EvidencePack):
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_INVALID", "evidence_pack must be EvidencePack"
        )
    if (
        not isinstance(version.evidence_pack_id, str)
        or not version.evidence_pack_id.strip()
    ):
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_MISSING", "content version has no evidence_pack_id"
        )
    if version.evidence_pack_id != evidence_pack.evidence_pack_id:
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_MISMATCH",
            f"version pack {version.evidence_pack_id!r} != canonical pack "
            f"{evidence_pack.evidence_pack_id!r}",
        )
    if not version.content_version_id.strip() or not version.task_id.strip():
        raise FormalClaimAssociationError(
            "VERSION_INVALID", "content version lacks canonical identity"
        )

    claim_list = list(claims)
    try:
        index = build_source_text_index(version, claim_list)
    except (TypeError, ValueError, RuntimeError) as exc:
        raise FormalClaimAssociationError(
            "CLAIM_SNAPSHOT_INVALID", f"canonical claim snapshots invalid: {exc}"
        ) from exc
    by_id = {claim.claim_id: claim for claim in claim_list}
    pack_by_id = {item.evidence_id: item for item in evidence_pack.items}
    provenance = _evidence_provenance(evidence_pack)

    raw_rows = version.evidence_map
    if raw_rows is None:
        rows_in: List[Any] = []
    elif isinstance(raw_rows, list):
        rows_in = list(raw_rows)
    else:
        raise FormalClaimAssociationError(
            "EVIDENCE_MAP_INVALID", "content version evidence_map must be a list or null"
        )

    candidate_records: List[Dict[str, Any]] = []
    out_of_pack_refs: List[Dict[str, Any]] = []
    seen_candidate_ids: set[str] = set()
    occurrences = tuple(index.occurrences)

    for row_index, raw in enumerate(rows_in):
        reasons: List[str] = []
        if not isinstance(raw, Mapping):
            candidate_records.append(
                {
                    "row_index": row_index,
                    "candidate_claim_id": "",
                    "claim_text": "",
                    "candidate_claim_type": "",
                    "candidate_evidence_ids": [],
                    "valid_evidence_ids": [],
                    "unresolved_evidence_ids": [],
                    "located_spans": [],
                    "mapped_formal_claim_ids": [],
                    "partial_overlap_claim_ids": [],
                    "row_status": PENDING_REVIEW,
                    "pending_reasons": ["CANDIDATE_ROW_MALFORMED"],
                    "support_status": NOT_EVALUATED,
                }
            )
            continue

        raw_claim_id = raw.get("claim_id")
        candidate_claim_id = raw_claim_id.strip() if isinstance(raw_claim_id, str) else ""
        if not candidate_claim_id:
            reasons.append("CANDIDATE_CLAIM_ID_INVALID")
        elif candidate_claim_id in seen_candidate_ids:
            reasons.append("DUPLICATE_CANDIDATE_CLAIM_ID")
        if candidate_claim_id:
            seen_candidate_ids.add(candidate_claim_id)

        raw_text = raw.get("claim_text")
        claim_text = raw_text if isinstance(raw_text, str) else ""
        if not claim_text.strip():
            reasons.append("CANDIDATE_CLAIM_TEXT_INVALID")

        raw_ids = raw.get("evidence_ids")
        declared_ids: List[str] = []
        if not isinstance(raw_ids, list) or not raw_ids:
            reasons.append("CANDIDATE_EVIDENCE_IDS_INVALID")
        else:
            if any(not isinstance(e, str) or not e.strip() for e in raw_ids):
                reasons.append("CANDIDATE_EVIDENCE_IDS_INVALID")
            declared_ids = [e.strip() for e in raw_ids if isinstance(e, str) and e.strip()]
            if len(set(declared_ids)) != len(declared_ids):
                reasons.append("DUPLICATE_EVIDENCE_ID")

        valid_ids: List[str] = []
        unresolved_ids: List[str] = []
        for eid in declared_ids:
            if eid in pack_by_id:
                if eid not in valid_ids:
                    valid_ids.append(eid)
            else:
                if eid not in unresolved_ids:
                    unresolved_ids.append(eid)
                out_of_pack_refs.append(
                    {
                        "row_index": row_index,
                        "candidate_claim_id": candidate_claim_id,
                        "evidence_id": eid,
                        "reason": "EVIDENCE_ID_OUTSIDE_CANONICAL_PACK",
                    }
                )
        if unresolved_ids:
            reasons.append("EVIDENCE_ID_OUTSIDE_CANONICAL_PACK")
        if not valid_ids and not unresolved_ids:
            reasons.append("NO_EVIDENCE_ID")

        spans: List[tuple[int, int]] = []
        if claim_text.strip():
            spans = locate_claim_text_spans(version.content, claim_text)
            if not spans:
                reasons.append("CLAIM_TEXT_UNLOCATED")

        mapped_claim_ids: List[str] = []
        partial_claim_ids: List[str] = []
        if spans:
            for occurrence in occurrences:
                overlapping = [
                    (span_start, span_end)
                    for span_start, span_end in spans
                    if occurrence.start < span_end and span_start < occurrence.end
                ]
                if not overlapping:
                    continue
                occurrence_raw = version.content[occurrence.start:occurrence.end]
                occurrence_core = occurrence_raw.rstrip(CLAIM_TRAILING_PUNCT).rstrip()
                covered = any(
                    (span_start <= occurrence.start and occurrence.end <= span_end)
                    or version.content[span_start:span_end] == occurrence_core
                    for span_start, span_end in overlapping
                )
                if covered:
                    if occurrence.claim_id not in mapped_claim_ids:
                        mapped_claim_ids.append(occurrence.claim_id)
                else:
                    if occurrence.claim_id not in partial_claim_ids:
                        partial_claim_ids.append(occurrence.claim_id)
            if not mapped_claim_ids and not partial_claim_ids:
                reasons.append("NO_FORMAL_CLAIM_OVERLAP")
            elif partial_claim_ids:
                reasons.append("PARTIAL_CLAIM_SPAN_OVERLAP")

        row_status = CANDIDATE_LINKED if not reasons else PENDING_REVIEW
        candidate_records.append(
            {
                "row_index": row_index,
                "candidate_claim_id": candidate_claim_id,
                "claim_text": claim_text,
                "candidate_claim_type": raw.get("claim_type")
                if isinstance(raw.get("claim_type"), str)
                else "",
                "candidate_evidence_ids": declared_ids,
                "valid_evidence_ids": valid_ids,
                "unresolved_evidence_ids": unresolved_ids,
                "located_spans": [
                    {"start": start, "end": end} for start, end in spans
                ],
                "mapped_formal_claim_ids": mapped_claim_ids,
                "partial_overlap_claim_ids": partial_claim_ids,
                "row_status": row_status,
                "pending_reasons": reasons,
                "support_status": NOT_EVALUATED,
            }
        )

    eligible_rows = [
        row for row in candidate_records if row["row_status"] == CANDIDATE_LINKED
    ]
    edges: List[Dict[str, Any]] = []
    for row in eligible_rows:
        for formal_claim_id in row["mapped_formal_claim_ids"]:
            edges.append(
                {
                    "edge_id": _edge_id(
                        version.content_version_id,
                        row["row_index"],
                        row["candidate_claim_id"],
                        formal_claim_id,
                    ),
                    "row_index": row["row_index"],
                    "candidate_claim_id": row["candidate_claim_id"],
                    "formal_claim_id": formal_claim_id,
                    "link_basis": "SOURCE_SPAN_OVERLAP",
                    "evidence_ids": list(row["valid_evidence_ids"]),
                    "support_status": NOT_EVALUATED,
                    "semantic_support_status": NOT_EVALUATED,
                }
            )

    claim_records: List[Dict[str, Any]] = []
    linked_ids: List[str] = []
    unlinked_ids: List[str] = []
    unlinked_records: List[Dict[str, Any]] = []

    for claim_id in version.claim_ids:
        claim = by_id[claim_id]
        flags = _structural_flags(version, claim, index)
        mapping_rows = [
            row for row in candidate_records
            if claim_id in row["mapped_formal_claim_ids"]
        ]
        partial_rows = [
            row for row in candidate_records
            if claim_id in row["partial_overlap_claim_ids"]
        ]
        eligible_mapping_rows = [
            row for row in mapping_rows if row["row_status"] == CANDIDATE_LINKED
        ]
        reasons = []
        if claim_id in index.unlocated_claim_ids:
            reasons.append("CLAIM_TEXT_NOT_LOCATED_IN_VERSION")
        if not mapping_rows and not partial_rows:
            reasons.append("NO_CANDIDATE_REFERENCE")
        elif not eligible_mapping_rows:
            if mapping_rows:
                reasons.append("CANDIDATE_REFERENCE_PENDING_REVIEW")
            else:
                reasons.append("PARTIAL_CANDIDATE_SPAN_ONLY")
        candidate_evidence_ids: List[str] = []
        for row in eligible_mapping_rows:
            for eid in row["valid_evidence_ids"]:
                if eid not in candidate_evidence_ids:
                    candidate_evidence_ids.append(eid)

        status = CANDIDATE_LINKED if not reasons else PENDING_REVIEW
        linked_refs = [
            {
                "row_index": row["row_index"],
                "candidate_claim_id": row["candidate_claim_id"],
                "edge_id": _edge_id(
                    version.content_version_id,
                    row["row_index"],
                    row["candidate_claim_id"],
                    claim_id,
                ),
            }
            for row in eligible_mapping_rows
        ]
        record = {
            "claim_id": claim_id,
            "claim_text": claim.text,
            "claim_store_evidence_ids": list(claim.evidence_ids),
            "candidate_link_status": status,
            "pending_reasons": reasons,
            "structural_flags": flags,
            "linked_candidate_refs": linked_refs,
            "candidate_evidence_ids": candidate_evidence_ids,
            "semantic_support_status": NOT_EVALUATED,
        }
        claim_records.append(record)
        if status == CANDIDATE_LINKED:
            linked_ids.append(claim_id)
        else:
            unlinked_ids.append(claim_id)
            unlinked_records.append(
                {
                    "claim_id": claim_id,
                    "claim_text": claim.text,
                    "pending_reasons": reasons,
                    "structural_flags": flags,
                    "semantic_support_status": NOT_EVALUATED,
                }
            )

    return FormalClaimAssociation(
        content_version_id=version.content_version_id,
        task_id=version.task_id,
        evidence_pack_id=version.evidence_pack_id,
        content_role=version.content_role,
        language=version.language or "",
        plan_revision=version.plan_revision,
        master_ref=version.master_ref,
        content_sha256=_content_sha(version.content),
        formal_claim_ids=tuple(version.claim_ids),
        claims=tuple(claim_records),
        candidate_references=tuple(candidate_records),
        edges=tuple(edges),
        linked_claim_ids=tuple(linked_ids),
        unlinked_claim_ids=tuple(unlinked_ids),
        unlinked_claims=tuple(unlinked_records),
        unresolved_candidate_rows=tuple(
            row for row in candidate_records if row["row_status"] != CANDIDATE_LINKED
        ),
        out_of_pack_evidence_refs=tuple(out_of_pack_refs),
        evidence_provenance=tuple(provenance),
        unlocated_claim_ids=tuple(index.unlocated_claim_ids),
    )


def _load_version_copy(
    content_version_id: str,
    version_store: ContentVersionStore,
) -> ContentVersion:
    if (
        not isinstance(content_version_id, str)
        or not content_version_id.strip()
    ):
        raise FormalClaimAssociationError(
            "INVALID_VERSION_ID", "content_version_id must be nonblank"
        )
    try:
        version = version_store.get_version(
            content_version_id
        ).model_copy(deep=True)
    except VersioningError as exc:
        raise FormalClaimAssociationError(
            "VERSION_NOT_FOUND", str(exc)
        ) from exc
    if version.content_version_id != content_version_id:
        raise FormalClaimAssociationError(
            "VERSION_INVALID", "content_version_id mismatch"
        )
    return version


def _load_and_build(
    content_version_id: str,
    *,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    task_id: str = "",
    expected_content_sha256: str = "",
) -> Tuple[ContentVersion, EvidencePack, List[Claim], FormalClaimAssociation]:
    version = _load_version_copy(content_version_id, version_store)
    if not isinstance(version.task_id, str) or not version.task_id.strip():
        raise FormalClaimAssociationError(
            "VERSION_TASK_MISSING", "content version has no canonical task_id"
        )
    if task_id.strip() and task_id.strip() != version.task_id:
        raise FormalClaimAssociationError(
            "TASK_MISMATCH", "task_id does not match canonical content version"
        )
    content_digest = _content_sha(version.content) if isinstance(version.content, str) else ""
    if expected_content_sha256 and expected_content_sha256 != content_digest:
        raise FormalClaimAssociationError(
            "CONTENT_SHA_MISMATCH", "content digest mismatch: canonical version changed"
        )
    pack_id = (version.evidence_pack_id or "").strip()
    if not pack_id:
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_MISSING", "content version has no evidence_pack_id"
        )
    try:
        pack = evidence_pack_store.get(pack_id)
    except EvidenceStoreError as exc:
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_MISSING", str(exc)
        ) from exc
    if pack.evidence_pack_id != pack_id:
        raise FormalClaimAssociationError(
            "EVIDENCE_PACK_MISMATCH", "canonical EvidencePack identity mismatch"
        )
    try:
        claims = claim_store.get_many(pack_id, version.claim_ids)
    except ClaimStoreError as exc:
        raise FormalClaimAssociationError(
            "CLAIMS_UNAVAILABLE", str(exc)
        ) from exc

    association = build_claim_evidence_association(version, claims, pack)
    latest = version_store.get_version(content_version_id).model_copy(deep=True)
    if latest != version:
        raise FormalClaimAssociationError(
            "CONTENT_STALE", "content version changed during association"
        )
    return version, pack, claims, association


def _validate_formal_integrity(
    version: ContentVersion,
    version_store: ContentVersionStore,
    association: FormalClaimAssociation,
) -> Tuple[str, str, Tuple[str, ...]]:
    if not version.claim_ids:
        raise FormalClaimAssociationError(
            "NO_FORMAL_CLAIMS", "formal content version has no Claim snapshots"
        )
    if (
        not isinstance(version.plan_revision, int)
        or isinstance(version.plan_revision, bool)
    ):
        raise FormalClaimAssociationError(
            "PLAN_REVISION_MISSING", "formal content version has no plan_revision"
        )
    if association.unlocated_claim_ids:
        raise FormalClaimAssociationError(
            "CLAIM_VERSION_MISMATCH",
            "one or more Claim snapshots do not belong to this content version",
        )

    if version.content_role == "target":
        if not (version.master_ref or "").strip():
            raise FormalClaimAssociationError(
                "MASTER_LINK_MISSING", "target version has no master_ref"
            )
        try:
            master = version_store.get_version(
                version.master_ref
            ).model_copy(deep=True)
        except VersioningError as exc:
            raise FormalClaimAssociationError(
                "MASTER_LINK_INVALID", str(exc)
            ) from exc
        if (
            master.content_version_id != version.master_ref
            or master.content_role != "master"
            or master.task_id != version.task_id
            or master.evidence_pack_id != version.evidence_pack_id
            or master.plan_revision != version.plan_revision
        ):
            raise FormalClaimAssociationError(
                "MASTER_LINK_INVALID",
                "master_ref does not resolve to this task's matching master version",
            )
        return LINK_STATUS_TARGET_LINKED, master.content_version_id, ()

    # master role
    if version.content_role != "master":
        raise FormalClaimAssociationError(
            "NOT_FORMAL_VERSION", "content version is not a formal master/target"
        )
    targets_payload: List[Tuple[str, str, Optional[str], Optional[int]]] = []
    for item in version_store.get_history(version.task_id):
        if (
            item.content_role == "target"
            and item.master_ref == version.content_version_id
        ):
            targets_payload.append(
                (
                    item.content_version_id,
                    item.task_id,
                    item.evidence_pack_id,
                    item.plan_revision,
                )
            )
    target_ids: List[str] = []
    for target_id, target_task, target_pack, target_rev in sorted(targets_payload):
        if (
            target_task != version.task_id
            or target_pack != version.evidence_pack_id
            or target_rev != version.plan_revision
        ):
            raise FormalClaimAssociationError(
                "MASTER_TARGET_LINK_INVALID",
                f"linked target {target_id} does not share the master's task/pack/plan revision",
            )
        target_ids.append(target_id)
    status = (
        LINK_STATUS_MASTER_LINKED if target_ids else LINK_STATUS_MASTER_NO_TARGET
    )
    return status, version.content_version_id, tuple(target_ids)


def read_formal_claim_association(
    *,
    content_version_id: str,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    task_id: str = "",
    expected_content_sha256: str = "",
) -> Optional[FormalClaimAssociation]:
    """Read-only association for Coverage integration.

    Returns ``None`` for legacy versions so legacy Coverage behaviour is
    unchanged. For formal versions, fails closed on cross-version Claims,
    broken master/target links or stale/changed versions.
    """
    probe = _load_version_copy(content_version_id, version_store)
    if not is_formal_content_version(probe):
        return None
    version, _pack, _claims, association = _load_and_build(
        content_version_id,
        version_store=version_store,
        claim_store=claim_store,
        evidence_pack_store=evidence_pack_store,
        task_id=task_id,
        expected_content_sha256=expected_content_sha256,
    )
    if not is_formal_content_version(version):
        return None
    _validate_formal_integrity(version, version_store, association)
    return association


def resolve_formal_evaluation_context(
    content_version_id: str,
    *,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    task_id: str = "",
    expected_content_sha256: str = "",
) -> Tuple[FormalEvaluationInput, List[Claim], EvidencePack]:
    """Assemble trusted evaluation input for one formal ContentVersion.

    Reads only canonical stores. No Judge, no scores, no revision, no Fact
    Lock, no Gate C and no Store mutation.
    """
    probe = _load_version_copy(content_version_id, version_store)
    if not is_formal_content_version(probe):
        raise FormalClaimAssociationError(
            "NOT_FORMAL_VERSION",
            "formal evaluation input requires a master/target ContentVersion",
        )
    version, pack, claims, association = _load_and_build(
        content_version_id,
        version_store=version_store,
        claim_store=claim_store,
        evidence_pack_store=evidence_pack_store,
        task_id=task_id,
        expected_content_sha256=expected_content_sha256,
    )
    link_status, master_version_id, linked_targets = _validate_formal_integrity(
        version, version_store, association
    )
    prepared = FormalEvaluationInput(
        input_status=INPUT_STATUS_ASSEMBLED,
        task_id=version.task_id,
        content_version_id=version.content_version_id,
        content_role=version.content_role,
        language=version.language or "",
        plan_revision=version.plan_revision,
        master_ref=version.master_ref,
        evidence_pack_id=version.evidence_pack_id,
        content_sha256=association.content_sha256,
        master_target_link_status=link_status,
        master_version_id=master_version_id,
        linked_target_version_ids=linked_targets,
        canonical_evidence_pack=pack.model_dump(mode="json"),
        claim_association=association,
    )
    return prepared, list(claims), pack


def prepare_formal_evaluation_input(
    content_version_id: str,
    *,
    version_store: ContentVersionStore,
    claim_store: ClaimStore,
    evidence_pack_store: EvidencePackStore,
    task_id: str = "",
    expected_content_sha256: str = "",
) -> FormalEvaluationInput:
    """Compatibility wrapper returning only the serializable input contract."""
    prepared, _claims, _pack = resolve_formal_evaluation_context(
        content_version_id,
        version_store=version_store,
        claim_store=claim_store,
        evidence_pack_store=evidence_pack_store,
        task_id=task_id,
        expected_content_sha256=expected_content_sha256,
    )
    return prepared


def formal_evaluation_input_to_dict(prepared: FormalEvaluationInput) -> Dict[str, Any]:
    return asdict(prepared)
