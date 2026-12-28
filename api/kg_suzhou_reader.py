"""苏绣知识图谱只读检索与 canonical EvidencePack 适配（KG-1A）。

职责单一：从 Neo4j 苏绣 mini 图谱（``case_id='suxiu-mini-v1'``）**只读**检索
``Claim → EvidenceSpan → Source`` 完整证据链，验证并标准化检索记录，
再复用现有 canonical adapter（:mod:`api.evidence_adapter`）把图谱 Claim
转换为 :class:`api.schemas.EvidencePack` 并补充图谱出处（span / title）。

    retrieve_graph_records(driver, topic="苏绣")
            ↓  validated graph records (dict)
    graph_records_to_rows(records)
            ↓  legacy evidence rows
    build_evidence_pack(rows)          ← 复用 api.evidence_adapter，不改其行为
            ↓  canonical EvidencePack
    enrich_pack_with_graph(pack, records)
            ↓  EvidencePack + 真实 EvidenceSpan + Source.title

本模块 **不** 负责：Ground 生产路径接线（KG-1B）、EvidencePack Schema 扩展、
事实核验（verified 字段不进 canonical pack）、LLM、Gate A 证据判定、业务工作流状态写入。

架构约束（KG-1A 任务书）：
- ``driver`` 由外部注入；本模块不构建真实 Neo4j Driver、不安装依赖；
  **导入本模块不发起任何网络连接**。
- 所有查询均为参数化 Cypher 只读；严禁 MERGE/CREATE/SET/DELETE/DROP。
- 图谱 ``verified=true`` 仅表示团队完成程序化来源匹配（HTTP 抓取 + 子串匹配），
  **不代表人工事实核验**；本模块不产生任何 "FACT_VERIFIED" 语义。
- 图谱 Claim ID（``sx:c:004``）绝不当作 runtime Evidence ID（``ev_*``）；
  runtime ID 一律由 ``evidence_id_for`` / ``source_id_for`` 内容寻址计算。
- fail closed：无效记录、缺失证据链、ID/内容冲突一律抛错，不静默补造。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Tuple
from urllib.parse import urlsplit

from api.evidence_adapter import (
    build_evidence_pack,
    evidence_id_for,
    source_id_for,
)
from api.schemas import EvidencePack, EvidenceSpan

__all__ = [
    "KgReaderError",
    "KgUsageError",
    "KgDataError",
    "GRAPH_CASE_ID",
    "ROOT_ENTITY_ID",
    "MAX_HOPS",
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "ALLOWED_SOURCE_DOMAINS",
    "GRAPH_RECORDS_QUERY",
    "is_suzhou_topic",
    "retrieve_graph_records",
    "graph_records_to_rows",
    "enrich_pack_with_graph",
]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class KgReaderError(Exception):
    """Base error for the Suzhou graph reader."""


class KgUsageError(KgReaderError, ValueError):
    """Raised when the caller misuses the module (bad topic/limit/argument)."""


class KgDataError(KgReaderError):
    """Raised when retrieved graph data is invalid or self-contradictory.

    Fail closed: never fabricate a substitute source, span or fact.
    """


# ---------------------------------------------------------------------------
# Fixed graph constants
# ---------------------------------------------------------------------------

#: Fixed graph version. Every query pins every node to this case_id so the
#: reader can never read another case's data.
GRAPH_CASE_ID = "suxiu-mini-v1"

#: Root entity of the Suzhou mini graph.
ROOT_ENTITY_ID = "sx:suxiu"

#: Maximum relation traversal depth (undirected) from the root entity.
MAX_HOPS = 3

#: Default / maximum number of claims returned per retrieval.
DEFAULT_LIMIT = 40
MAX_LIMIT = 40

#: Domains this graph's sources are actually hosted on. Anything else is a
#: data error — the reader never widens provenance on its own.
ALLOWED_SOURCE_DOMAINS = frozenset({"www.ihchina.cn", "dfzb.suzhou.gov.cn"})

#: Topics the graph retrieval is enabled for. Anything else (敦煌, 光伏, …)
#: returns an empty set without opening a session — the Suzhou graph is not
#: queried, and no fake "no evidence" signal is produced for other domains.
_SUZHOU_TOPIC_KEYWORDS = ("苏绣", "苏州刺绣", "suzhou embroidery", "su embroidery")


#: Parameterized read-only Cypher. All inputs are parameters; the traversal
#: ``[*0..3]`` really walks relations (never replaced by text matching).
GRAPH_RECORDS_QUERY = """
MATCH (root:CulturalElement {
    id: $root_id,
    case_id: $case_id
})
MATCH p=(root)-[*0..3]-(entity:CulturalElement)
WHERE all(
    n IN nodes(p)
    WHERE n:CulturalElement AND n.case_id=$case_id
)
WITH entity, min(length(p)) AS hop_count
MATCH (claim:Claim {case_id: $case_id})
      -[:ABOUT]->(entity)
MATCH (claim)-[:SUPPORTED_BY]->
      (span:EvidenceSpan {case_id: $case_id})
      -[:FROM_SOURCE]->
      (source:Source {case_id: $case_id})
RETURN
    claim.id AS claim_id,
    claim.case_id AS claim_case_id,
    claim.statement AS statement,
    span.id AS span_id,
    span.case_id AS span_case_id,
    span.excerpt AS excerpt,
    source.id AS graph_source_id,
    source.case_id AS source_case_id,
    source.url AS source_url,
    source.title AS source_title,
    entity.id AS about_entity_id,
    hop_count
ORDER BY hop_count ASC, claim_id ASC
LIMIT $limit
"""

#: The 12 required fields of one retrieval record, in canonical order.
_RECORD_FIELDS: Tuple[str, ...] = (
    "claim_id",
    "claim_case_id",
    "statement",
    "span_id",
    "span_case_id",
    "excerpt",
    "graph_source_id",
    "source_case_id",
    "source_url",
    "source_title",
    "about_entity_id",
    "hop_count",
)

#: Fields that identify the *content* of a claim record (used for duplicate
#: consistency checks). ``about_entity_id`` and ``hop_count`` may legitimately
#: differ across rows for the same claim (one claim ABOUTs several entities;
#: hop count is per-path), so they are not part of the identity.
_IDENTITY_FIELDS: Tuple[str, ...] = (
    "claim_id",
    "claim_case_id",
    "statement",
    "span_id",
    "span_case_id",
    "excerpt",
    "graph_source_id",
    "source_case_id",
    "source_url",
    "source_title",
)

#: ID rules actually used by the suxiu-mini-v1 dataset.
_CLAIM_ID_PREFIX = "sx:c:"
_SPAN_ID_PREFIX = "sx:span:"
_SOURCE_ID_PREFIX = "sx:src:"
_ENTITY_RESERVED_PREFIXES = (_CLAIM_ID_PREFIX, _SPAN_ID_PREFIX, _SOURCE_ID_PREFIX)

_WRITE_KEYWORD_RE = re.compile(
    r"\b(MERGE|CREATE|SET|DELETE|DETACH|DROP|REMOVE|FOREACH|LOAD\s+CSV|CALL)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Topic gate
# ---------------------------------------------------------------------------


def is_suzhou_topic(topic: Any) -> bool:
    """True only for topics this Suzhou graph is allowed to answer."""
    if not isinstance(topic, str):
        return False
    normalized = topic.strip().lower()
    return any(keyword in normalized for keyword in _SUZHOU_TOPIC_KEYWORDS)


# ---------------------------------------------------------------------------
# Record validation (fail closed)
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_record(row: Any, index: int) -> Dict[str, Any]:
    """Validate one raw retrieval row and return a normalized record.

    Raises :class:`KgDataError` on any violation. Never fills in defaults for
    missing provenance: an invalid record is a hard error, not a warning.
    """
    def fail(reason: str) -> "KgDataError":
        return KgDataError(f"graph record #{index} (claim_id={row.get('claim_id')!r}): {reason}")

    if not isinstance(row, Mapping):
        raise KgDataError(f"graph record #{index} is not a mapping (got {type(row).__name__})")

    missing = [field for field in _RECORD_FIELDS if field not in row]
    if missing:
        raise fail(f"missing required field(s): {missing}")

    for field in ("claim_case_id", "span_case_id", "source_case_id"):
        if row[field] != GRAPH_CASE_ID:
            raise fail(f"{field}={row[field]!r} != fixed GRAPH_CASE_ID {GRAPH_CASE_ID!r}")

    for field in ("statement", "excerpt", "source_title"):
        value = row[field]
        if not isinstance(value, str) or not value.strip():
            raise fail(f"{field} must be a non-empty string")

    url = row["source_url"]
    if not isinstance(url, str) or not url.strip():
        raise fail("source_url must be a non-empty string")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() != "https":
        raise fail(f"source_url scheme must be https (got {parts.scheme!r})")
    if parts.hostname not in ALLOWED_SOURCE_DOMAINS:
        raise fail(
            f"source_url host {parts.hostname!r} not in allowed domains "
            f"{sorted(ALLOWED_SOURCE_DOMAINS)}"
        )
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        raise fail("source_url must not contain authentication information")

    claim_id = row["claim_id"]
    span_id = row["span_id"]
    graph_source_id = row["graph_source_id"]
    about_entity_id = row["about_entity_id"]
    if not isinstance(claim_id, str) or not claim_id.startswith(_CLAIM_ID_PREFIX):
        raise fail(f"claim_id {claim_id!r} must start with {_CLAIM_ID_PREFIX!r}")
    if not isinstance(span_id, str) or not span_id.startswith(_SPAN_ID_PREFIX):
        raise fail(f"span_id {span_id!r} must start with {_SPAN_ID_PREFIX!r}")
    if not isinstance(graph_source_id, str) or not graph_source_id.startswith(_SOURCE_ID_PREFIX):
        raise fail(f"graph_source_id {graph_source_id!r} must start with {_SOURCE_ID_PREFIX!r}")
    if (
        not isinstance(about_entity_id, str)
        or not about_entity_id.startswith("sx:")
        or about_entity_id.startswith(_ENTITY_RESERVED_PREFIXES)
    ):
        raise fail(
            f"about_entity_id {about_entity_id!r} must be a CulturalElement id "
            "(starts with 'sx:', not a claim/span/source id)"
        )

    hop_count = row["hop_count"]
    if not _is_int(hop_count) or not 0 <= hop_count <= MAX_HOPS:
        raise fail(f"hop_count {hop_count!r} must be an integer in 0..{MAX_HOPS}")

    return {field: row[field] for field in _RECORD_FIELDS}


# ---------------------------------------------------------------------------
# Graph retrieval (read-only)
# ---------------------------------------------------------------------------


def _read_access_mode() -> Any:
    """Resolve Neo4j's READ access mode without importing the driver at module
    import time. When the driver is not installed (KG-1A), the plain string
    ``"READ"`` is returned — fake drivers in tests key off this value."""
    try:  # pragma: no cover - exercised only when neo4j is installed (KG-1B)
        from neo4j import READ_ACCESS  # type: ignore

        return READ_ACCESS
    except Exception:
        return "READ"


def _dedup_by_claim_id(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge rows that share a claim_id.

    Identical identity fields → deduplicated (keeping the lowest hop row,
    which is the first occurrence because rows arrive hop-sorted).
    Contradicting identity fields → :class:`KgDataError` (never guess which
    version is right).
    """
    merged: Dict[str, Dict[str, Any]] = {}
    for index, record in enumerate(records):
        claim_id = record["claim_id"]
        existing = merged.get(claim_id)
        if existing is None:
            merged[claim_id] = record
            continue
        identity = tuple(record[field] for field in _IDENTITY_FIELDS)
        existing_identity = tuple(existing[field] for field in _IDENTITY_FIELDS)
        if identity != existing_identity:
            raise KgDataError(
                f"conflicting graph records for claim_id {claim_id!r}: "
                f"row #{existing['hop_count']} vs row #{record['hop_count']} "
                "differ in identity fields"
            )
        if record["hop_count"] < existing["hop_count"]:
            merged[claim_id] = record
    return sorted(merged.values(), key=lambda r: (r["hop_count"], r["claim_id"]))


def retrieve_graph_records(
    driver: Any,
    *,
    topic: str,
    database: str = "neo4j",
    limit: int = DEFAULT_LIMIT,
) -> List[Dict[str, Any]]:
    """Read-only graph retrieval of the Suzhou claim evidence chain.

    Parameters
    ----------
    driver:
        An externally provided Neo4j driver-like object exposing
        ``session(**kwargs)`` as a context manager with ``run(query, params)``.
        This module never builds a real driver and never connects by itself.
    topic:
        Retrieval topic. Only Suzhou-related topics are served; anything else
        returns ``[]`` **without opening a session** (the graph is never
        queried for unrelated domains — 敦煌, 光伏, …).
    database:
        Database name passed through to the session.
    limit:
        1..40. Hard upper bound keeps the result set at the mini-graph scale.

    Returns
    -------
    list of validated record dicts, deterministically sorted by
    ``(hop_count, claim_id)`` and deduplicated per claim_id.

    Raises
    ------
    KgUsageError
        If ``limit`` is not an integer in 1..40 or ``driver`` is unusable.
    KgDataError
        If the graph returns records that fail validation or contradict
        each other.
    """
    if not _is_int(limit) or not 1 <= limit <= MAX_LIMIT:
        raise KgUsageError(f"limit must be an integer in 1..{MAX_LIMIT} (got {limit!r})")
    if driver is None or not hasattr(driver, "session"):
        raise KgUsageError("driver must be an injected Neo4j driver-like object with .session()")

    if not is_suzhou_topic(topic):
        return []

    params = {"root_id": ROOT_ENTITY_ID, "case_id": GRAPH_CASE_ID, "limit": limit}
    raw_rows: List[Dict[str, Any]] = []
    with driver.session(database=database, default_access_mode=_read_access_mode()) as session:
        result = session.run(GRAPH_RECORDS_QUERY, params)
        # Fully consume the result inside the session — no dangling cursor is
        # ever returned to the caller.
        for record in result:
            raw_rows.append(dict(record))

    validated = [_validate_record(row, index) for index, row in enumerate(raw_rows)]
    return _dedup_by_claim_id(validated)


# ---------------------------------------------------------------------------
# Canonical conversion
# ---------------------------------------------------------------------------


def graph_records_to_rows(records: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Convert validated graph records → legacy evidence rows for
    :func:`api.evidence_adapter.build_evidence_pack`.

    ``source_type`` reuses the existing Core vocabulary ``本地库`` (no new
    status system); graph retrieval is visible via ``retrieval="neo4j_relation"``
    and will be surfaced in the Ground result at KG-1B.

    Every record is re-validated (fail closed): a caller passing hand-built
    records cannot smuggle invalid provenance past this function.
    """
    if records is None or isinstance(records, (str, bytes, Mapping)):
        raise KgUsageError("records must be an iterable of validated graph records")
    rows: List[Dict[str, Any]] = []
    for index, record in enumerate(records):
        validated = _validate_record(record, index)
        rows.append(
            {
                "category": "culture",
                "statement": validated["statement"],
                "source": validated["source_url"],
                "source_type": "本地库",
                "retrieval": "neo4j_relation",
            }
        )
    return rows


def enrich_pack_with_graph(
    pack: EvidencePack,
    records: Iterable[Mapping[str, Any]],
) -> EvidencePack:
    """Attach graph provenance to an already-built canonical pack.

    Adds, per validated record:
    - ``Source.title`` = the graph's ``source_title`` (only when the canonical
      Source has no title yet; a different existing title is a conflict).
    - A real :class:`EvidenceSpan` on the matching ``EvidenceItem``:
      ``span_id`` = graph span id, ``source_id`` = canonical source id,
      ``text`` = graph excerpt verbatim, ``start/end = None`` (offsets are
      never fabricated).

    Hard rules:
    - ``evidence_id`` / ``source_id`` / ``evidence_pack_id`` / ``status`` are
      recomputed **only** through the canonical adapter — a graph claim id
      (``sx:c:004``) never becomes a runtime evidence id.
    - A record whose canonical Source or EvidenceItem is absent from the pack
      is a hard error (no silent dropping).
    - One canonical Source has exactly **one** title: two graph records that
      resolve to the same ``source_id`` but carry different ``source_title``
      values raise :class:`KgDataError` (no last-writer-wins).
    - Span identity is ``(evidence_id, source_id, excerpt)``, not ``span_id``
      alone: a span id legitimately shared by two different EvidenceItems is
      attached to **both** instead of being silently dropped for the second
      one. Same ``span_id`` with a different ``(source_id, excerpt)`` is a
      conflict.
    - An *existing* :class:`EvidenceSpan` whose ``source_id`` differs from its
      owning ``EvidenceItem.source_id`` is rejected before any record is
      processed.

    ``EvidenceSpan.text`` is the source excerpt preserved from the graph; it is
    not required to equal the (possibly summarized) ``EvidenceItem.statement``.
    Gate A judges semantics on ``EvidenceItem.statement`` as before — this
    function changes nothing about ``fact_verification_status`` semantics.
    """
    if not isinstance(pack, EvidencePack):
        raise KgUsageError("pack must be an api.schemas.EvidencePack")
    if records is None or isinstance(records, (str, bytes, Mapping)):
        raise KgUsageError("records must be an iterable of validated graph records")

    validated = [_validate_record(record, index) for index, record in enumerate(records)]

    sources_by_id = {source.source_id: source for source in pack.sources}
    items_by_id = {item.evidence_id: item for item in pack.items}

    # Span identity is (evidence_id, source_id, excerpt) — never span_id alone.
    # span_index: span_id -> {(source_id, excerpt): {evidence_id, ...}}
    span_index: Dict[str, Dict[Tuple[str, str], set]] = {}
    for item in pack.items:
        for span in item.spans:
            # Provenance invariant: a span must belong to the source its item
            # cites. A pre-existing mismatch is corrupt input, not something to
            # repair silently.
            if span.source_id != item.source_id:
                raise KgDataError(
                    f"pack already contains inconsistent provenance: span "
                    f"{span.span_id!r} source_id {span.source_id!r} != owning "
                    f"EvidenceItem {item.evidence_id!r} source_id {item.source_id!r}"
                )
            provenance = (span.source_id, span.text)

            known_provenances = span_index.get(span.span_id)

            if known_provenances is not None and provenance not in known_provenances:
                raise KgDataError(
                    f"pack already contains conflicting span_id {span.span_id!r}: "
                    f"existing {sorted(known_provenances)!r} vs {provenance!r}"
                )

            owners = span_index.setdefault(span.span_id, {}).setdefault(provenance, set())
            owners.add(item.evidence_id)

    title_updates: Dict[str, str] = {}
    new_spans_by_item: Dict[str, List[EvidenceSpan]] = {}

    for index, record in enumerate(validated):
        source_id = source_id_for(record["source_url"])
        evidence_id = evidence_id_for(source_id, record["statement"])

        if source_id not in sources_by_id:
            raise KgDataError(
                f"record #{index} ({record['claim_id']}): canonical Source "
                f"{source_id} (from {record['source_url']}) not found in pack"
            )
        if evidence_id not in items_by_id:
            raise KgDataError(
                f"record #{index} ({record['claim_id']}): canonical EvidenceItem "
                f"{evidence_id} (statement from {record['graph_source_id']}) "
                "not found in pack"
            )

        graph_title = record["source_title"]
        existing_source = sources_by_id[source_id]
        if existing_source.title:
            if existing_source.title != graph_title:
                raise KgDataError(
                    f"record #{index} ({record['claim_id']}): source_title conflict for "
                    f"{source_id}: pack {existing_source.title!r} vs graph {graph_title!r}"
                )
        else:
            claimed_title = title_updates.get(source_id)
            if claimed_title is not None and claimed_title != graph_title:
                raise KgDataError(
                    f"record #{index} ({record['claim_id']}): conflicting graph "
                    f"source_title for canonical Source {source_id}: "
                    f"{claimed_title!r} vs {graph_title!r}"
                )
            title_updates[source_id] = graph_title

        span_id = record["span_id"]
        provenance = (source_id, record["excerpt"])
        by_provenance = span_index.get(span_id)
        if by_provenance is not None:
            if provenance not in by_provenance:
                raise KgDataError(
                    f"record #{index} ({record['claim_id']}): conflicting span_id "
                    f"{span_id!r} (existing {sorted(by_provenance)} vs graph "
                    f"{[provenance]})"
                )
            owners = by_provenance[provenance]
            if evidence_id in owners:
                continue  # identical provenance already on this item — no duplicate
            owners.add(evidence_id)
        else:
            span_index[span_id] = {provenance: {evidence_id}}

        new_spans_by_item.setdefault(evidence_id, []).append(
            EvidenceSpan(
                span_id=span_id,
                source_id=source_id,
                text=record["excerpt"],
                start=None,
                end=None,
            )
        )

    new_items: List[Any] = []
    for item in pack.items:
        extra = new_spans_by_item.get(item.evidence_id)
        if extra:
            spans = list(item.spans) + sorted(extra, key=lambda s: s.span_id)
            item = item.model_copy(update={"spans": spans})
        new_items.append(item)

    new_sources: List[Any] = []
    for source in pack.sources:
        if source.source_id in title_updates and not source.title:
            source = source.model_copy(update={"title": title_updates[source.source_id]})
        new_sources.append(source)

    # evidence_pack_id and status are carried over verbatim — this function
    # never changes pack identity or state.
    return EvidencePack(
        evidence_pack_id=pack.evidence_pack_id,
        items=new_items,
        sources=new_sources,
        status=pack.status,
    )
