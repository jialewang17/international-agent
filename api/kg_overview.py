"""KG 全量只读浏览（2026-12-29 用户要求：图谱要展示全部）。

职责单一：
- 参数化只读 Cypher，列出案例图谱中**全部** Claim → EvidenceSpan → Source
  证据链（不限定 root 实体、不做主题围栏——浏览是用户主动行为，与 Ground
  检索的苏绣域围栏是两回事）；
- 附带 label 计数统计（Claim / CulturalElement / EvidenceSpan / Source）。

硬性约束（与 api/kg_suzhou_reader 一致）：
- 导入本模块绝不发起网络连接；driver 由调用方注入；
- 只读：查询中无任何写子句；session 使用 default_access_mode=READ；
- 缺凭据/连接失败由 api.neo4j_client 的异常体系向上传播（fail-closed）；
- 记录复用 kg_suzhou_reader 的 12 字段校验器，非法记录直接抛错，不静默丢弃。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger("chinastory.kg_overview")

GRAPH_CASE_ID = "suzhou_embroidery_v1"
DEFAULT_LIMIT = 500
MAX_LIMIT = 2000

#: 全量证据链查询：案例内全部 Claim（含未挂到苏绣根实体的长尾节点）。
KG_ALL_RECORDS_QUERY = """
MATCH (claim:Claim {case_id: $case_id})
      -[:ABOUT]->(entity:CulturalElement)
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
    0 AS hop_count
ORDER BY claim_id ASC
LIMIT $limit
"""

#: label 计数统计。
KG_STATS_QUERY = """
MATCH (n {case_id: $case_id})
RETURN labels(n)[0] AS label, count(*) AS count
ORDER BY count DESC
"""

_STATS_ALLOWED_LABELS = {"Claim", "CulturalElement", "EvidenceSpan", "Source", "Entity"}


def retrieve_graph_overview(
    driver: Any,
    *,
    database: str = "neo4j",
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """读取全图证据链 + 统计。只读；driver 注入式；fail-closed。

    Returns
    -------
    dict: {"stats": {label: count, ...}, "records": [12-field dicts], "total": int}
    """
    from api.kg_suzhou_reader import (
        MAX_LIMIT as READER_MAX_LIMIT,
        _dedup_by_claim_id,
        _is_int,
        _validate_record,
    )
    del READER_MAX_LIMIT

    if not _is_int(limit) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be an integer in 1..{MAX_LIMIT} (got {limit!r})")
    if driver is None or not hasattr(driver, "session"):
        raise ValueError("driver must be an injected Neo4j driver-like object with .session()")

    params = {"case_id": GRAPH_CASE_ID, "limit": limit}
    stats: Dict[str, int] = {}
    raw_rows: List[Dict[str, Any]] = []
    with driver.session(database=database, default_access_mode=read_access_mode()) as session:
        for record in session.run(KG_STATS_QUERY, {"case_id": GRAPH_CASE_ID}):
            row = dict(record)
            label = str(row.get("label") or "Unknown")
            stats[label] = int(row.get("count") or 0)
        for record in session.run(KG_ALL_RECORDS_QUERY, params):
            raw_rows.append(dict(record))

    validated = [_validate_record(row, index) for index, row in enumerate(raw_rows)]
    deduped = _dedup_by_claim_id(validated)
    return {"stats": stats, "records": deduped, "total": len(deduped)}


def read_access_mode() -> Any:
    """复用 kg_suzhou_reader 的 READ access mode 解析（保持单一实现）。"""
    from api.kg_suzhou_reader import _read_access_mode

    return _read_access_mode()
