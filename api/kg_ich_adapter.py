"""Obsidian 非遗事实库图谱 → 前端 KG 只读接口适配层。

职责单一：
- 面向当前 Neo4j 中的 Obsidian 双层图谱（Note / Folder / SemEntity），
  把语义层的 SPO 事实断言只读映射为前端既有的
  Claim → EvidenceSpan → Source 记录格式；
- 不修改前端结构、不修改既有 ``api.kg_suzhou_reader`` / ``api.kg_overview``
  的严格契约与测试；由 ``api.main`` 按当前库内容自动切换数据源；
- 所有查询均为参数化只读 Cypher；driver 外部注入，导入本模块不联网。

映射关系：
- Claim：语义层事实谓词边（排除 DOCUMENTS / CITES_SOURCE 两类溯源边），
  statement = 「主体 — 中文谓词：客体」；
- EvidenceSpan：边上的 ``evidence_excerpt``（原笔记逐字子串，100% 可溯源）；
- Source：``evidence_note`` 指向的 Obsidian 证据笔记；``source_url`` 仅在
  主体 / 客体 / 笔记自身带有真实 https 官网链接时提供，绝不编造 URL。
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

__all__ = [
    "KG_CASE_ID",
    "FACT_REL_TYPES",
    "PREDICATE_LABELS",
    "is_ich_graph",
    "retrieve_ich_overview",
    "retrieve_ich_preview",
    "ich_records_to_api_rows",
]

KG_CASE_ID = "ich_obsidian_v1"
DEFAULT_LIMIT = 1000
MAX_LIMIT = 2000
PREVIEW_DEFAULT_LIMIT = 40
PREVIEW_MAX_LIMIT = 40

#: 事实断言谓词（与本体 16 种关系中的事实类一致；DOCUMENTS / CITES_SOURCE
#: 属于证据溯源，不作为 Claim 展示）。
FACT_REL_TYPES: Tuple[str, ...] = (
    "DECLARED_BY_REGION",
    "PROTECTED_BY_UNIT",
    "HAS_INHERITOR",
    "DECLARED_IN_BATCH",
    "BELONGS_TO_CATEGORY",
    "INHERITOR_DECLARED_BY_REGION",
    "SUBITEM_OF",
    "INHERITOR_RECOGNIZED_IN_BATCH",
    "RELATED_REGION",
    "RELATED_CATEGORY",
    "APPLIES_TO_CATEGORY",
    "RELATED_UNESCO_LISTING",
    "LISTED_IN_UNESCO",
    "RELATED_INHERITOR",
)

PREDICATE_LABELS: Dict[str, str] = {
    "DECLARED_BY_REGION": "申报地区或单位",
    "PROTECTED_BY_UNIT": "保护单位",
    "HAS_INHERITOR": "代表性传承人",
    "DECLARED_IN_BATCH": "公布批次",
    "BELONGS_TO_CATEGORY": "所属门类",
    "INHERITOR_DECLARED_BY_REGION": "传承人申报地区",
    "INHERITOR_RECOGNIZED_IN_BATCH": "传承人认定批次",
    "SUBITEM_OF": "子项属于",
    "RELATED_REGION": "关联地区",
    "RELATED_CATEGORY": "关联门类",
    "APPLIES_TO_CATEGORY": "适用门类",
    "RELATED_UNESCO_LISTING": "关联联合国名录",
    "LISTED_IN_UNESCO": "列入联合国名录",
    "RELATED_INHERITOR": "关联传承人",
}

_READ_ACCESS = "READ"
try:  # pragma: no cover - neo4j 已安装时取真实 READ_ACCESS 常量
    from neo4j import READ_ACCESS as _READ_ACCESS  # type: ignore
except Exception:  # noqa: BLE001
    pass

_ICH_DETECT_QUERY = "MATCH (n:SemEntity) RETURN count(n) AS c"

#: 静态关系类型模式让 Neo4j 直接走 RelationshipTypeScan，避免全关系扫描后再过滤。
_FACT_REL_PATTERN = "|".join(FACT_REL_TYPES)

_ICH_STATS_QUERY = """
MATCH (s:SemEntity)
WITH count(s) AS entities
MATCH (a:SemEntity)-[e:%s]->(b:SemEntity)
WHERE e.evidence_note IS NOT NULL
WITH entities, count(e) AS claims,
     sum(CASE WHEN e.evidence_excerpt IS NOT NULL AND e.evidence_excerpt <> '' THEN 1 ELSE 0 END) AS spans
MATCH (n:EvidenceNote)
RETURN entities, claims, spans, count(n) AS sources
""" % _FACT_REL_PATTERN

_ICH_ALL_QUERY = """
MATCH (s:SemEntity)-[e:%s]->(o:SemEntity)
WHERE e.evidence_note IS NOT NULL
OPTIONAL MATCH (n:Note {path: e.evidence_note})
RETURN
    s.name AS subject, s.uri AS subject_uri, s.officialUrl AS subject_url,
    type(e) AS predicate,
    o.name AS object, o.uri AS object_uri, o.officialUrl AS object_url,
    e.evidence_note AS evidence_note,
    e.evidence_section AS evidence_section,
    e.evidence_excerpt AS evidence_excerpt,
    n.name AS note_title, n.official_detail AS note_url
ORDER BY e.evidence_note ASC, s.name ASC, predicate ASC, o.name ASC
LIMIT $limit
""" % _FACT_REL_PATTERN

_ICH_PREVIEW_QUERY = """
MATCH (s:SemEntity)-[e:%s]->(o:SemEntity)
WHERE e.evidence_note IS NOT NULL
  AND (
    toLower(coalesce(s.name, '')) CONTAINS toLower($topic)
    OR toLower(coalesce(o.name, '')) CONTAINS toLower($topic)
    OR toLower(coalesce(e.evidence_note, '')) CONTAINS toLower($topic)
  )
OPTIONAL MATCH (n:Note {path: e.evidence_note})
RETURN
    s.name AS subject, s.uri AS subject_uri, s.officialUrl AS subject_url,
    type(e) AS predicate,
    o.name AS object, o.uri AS object_uri, o.officialUrl AS object_url,
    e.evidence_note AS evidence_note,
    e.evidence_section AS evidence_section,
    e.evidence_excerpt AS evidence_excerpt,
    n.name AS note_title, n.official_detail AS note_url
ORDER BY e.evidence_note ASC, s.name ASC, predicate ASC, o.name ASC
LIMIT $limit
""" % _FACT_REL_PATTERN


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _safe_url(*candidates: Any) -> str:
    """只接受真实 https 链接；内部 URI（ich-kb.local）与空值一律忽略。"""
    for value in candidates:
        if not isinstance(value, str) or not value.strip():
            continue
        url = value.strip()
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme.lower() != "https" or not parts.hostname:
            continue
        if parts.hostname.lower() == "ich-kb.local":
            continue
        if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
            continue
        return url
    return ""


def _read_session(driver: Any, database: str):
    return driver.session(database=database, default_access_mode=_READ_ACCESS)


def is_ich_graph(driver: Any, *, database: str = "neo4j") -> bool:
    """当前库是否为 Obsidian 非遗事实库语义图谱。

    任何探测异常一律回退 False（走原苏绣图谱路径），保证既有测试与部署不受影响。
    """
    if driver is None or not hasattr(driver, "session"):
        return False
    try:
        with _read_session(driver, database) as session:
            row = session.run(_ICH_DETECT_QUERY).single()
            return bool(row and int(row["c"] or 0) > 0)
    except Exception:  # noqa: BLE001 - fail open to legacy reader
        return False


def _row_to_record(row: Dict[str, Any]) -> Dict[str, Any]:
    """把一条语义层事实边映射为前端 12 字段记录。"""
    subject = str(row.get("subject") or row.get("subject_uri") or "").strip()
    obj = str(row.get("object") or row.get("object_uri") or "").strip()
    predicate = str(row.get("predicate") or "").strip()
    note = str(row.get("evidence_note") or "").strip()
    excerpt = str(row.get("evidence_excerpt") or "").strip()
    label = PREDICATE_LABELS.get(predicate, predicate)
    statement = f"{subject} — {label}：{obj}" if subject and obj else ""

    claim_id = "ich:c:" + _short_hash(f"{subject}|{predicate}|{obj}|{note}")
    span_id = "ich:span:" + _short_hash(f"{claim_id}|{excerpt}")
    graph_source_id = "ich:src:" + _short_hash(note)
    source_url = _safe_url(
        row.get("note_url"), row.get("subject_url"), row.get("object_url")
    )
    source_title = str(row.get("note_title") or note).strip()

    return {
        "claim_id": claim_id,
        "claim_case_id": KG_CASE_ID,
        "statement": statement,
        "span_id": span_id,
        "span_case_id": KG_CASE_ID,
        "excerpt": excerpt,
        "graph_source_id": graph_source_id,
        "source_case_id": KG_CASE_ID,
        "source_url": source_url,
        "source_title": source_title,
        "about_entity_id": str(row.get("subject_uri") or subject),
        "hop_count": 0,
    }


def _validate_limit(limit: int, *, maximum: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
        raise ValueError(f"limit must be an integer in 1..{maximum} (got {limit!r})")
    return limit


def retrieve_ich_overview(
    driver: Any,
    *,
    database: str = "neo4j",
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """只读获取当前图谱全部事实断言 + 前端统计标签。"""
    _validate_limit(limit, maximum=MAX_LIMIT)
    params = {"types": list(FACT_REL_TYPES), "limit": limit}
    with _read_session(driver, database) as session:
        stat_row = session.run(_ICH_STATS_QUERY, {"types": list(FACT_REL_TYPES)}).single()
        raw_rows = [dict(record) for record in session.run(_ICH_ALL_QUERY, params)]

    stats = {
        "Claim": int(stat_row["claims"] or 0) if stat_row else 0,
        "CulturalElement": int(stat_row["entities"] or 0) if stat_row else 0,
        "EvidenceSpan": int(stat_row["spans"] or 0) if stat_row else 0,
        "Source": int(stat_row["sources"] or 0) if stat_row else 0,
    }
    records: List[Dict[str, Any]] = []
    seen = set()
    for row in raw_rows:
        rec = _row_to_record(row)
        if rec["claim_id"] in seen or not rec["statement"]:
            continue
        seen.add(rec["claim_id"])
        records.append(rec)
    return {"stats": stats, "records": records, "total": len(records)}


def retrieve_ich_preview(
    driver: Any,
    *,
    topic: str,
    database: str = "neo4j",
    limit: int = PREVIEW_DEFAULT_LIMIT,
) -> List[Dict[str, Any]]:
    """按主题只读检索事实断言（支持任意非遗主题，不再限于苏绣）。"""
    _validate_limit(limit, maximum=PREVIEW_MAX_LIMIT)
    if not isinstance(topic, str) or not topic.strip():
        return []
    params = {"types": list(FACT_REL_TYPES), "topic": topic.strip(), "limit": limit}
    with _read_session(driver, database) as session:
        raw_rows = [dict(record) for record in session.run(_ICH_PREVIEW_QUERY, params)]

    records: List[Dict[str, Any]] = []
    seen = set()
    for row in raw_rows:
        rec = _row_to_record(row)
        if rec["claim_id"] in seen or not rec["statement"]:
            continue
        seen.add(rec["claim_id"])
        records.append(rec)
    return records


def ich_records_to_api_rows(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """转换为 /api/kg/all 与 /api/kg/preview 的公共输出字段。"""
    return [
        {
            "claim_id": r["claim_id"],
            "statement": r["statement"],
            "excerpt": r["excerpt"],
            "source_url": r["source_url"],
            "source_title": r["source_title"],
            "about_entity_id": r["about_entity_id"],
            "hop_count": r["hop_count"],
        }
        for r in records
    ]
