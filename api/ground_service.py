"""P0-1 Ground integration: real local retrieval. No LLM, no API keys.

Reuses the existing deterministic evidence chain, unchanged:

    normalize_user_materials -> guess_categories -> retrieve_statements
        -> merge_evidence -> build_evidence_pack

Hard rules (P0-1 authorization):
- Never invents sources, web titles, quoted text, or facts. The canonical
  ``build_evidence_pack`` adapter is the only way rows become evidence.
- User-provided materials keep ``source_type="用户上传"``; local KB rows keep
  ``source_type="本地库"``. The distinction is preserved verbatim; nothing
  here claims source truth. Gate A checks plan support only.
- Deterministic: same inputs -> same ``evidence_pack_id`` (sha256 over the
  sorted canonical identities).
- Exceptions are caught per stage and recorded on the outcome (with
  ``logger.exception``); they never fabricate a successful pack.
- Preserve real excerpts when available. Never invent offsets.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from api.evidence_adapter import EvidenceAdapterError, build_evidence_pack
from api.kg_suzhou_reader import (
    KgReaderError,
    enrich_pack_with_graph,
    graph_records_to_rows,
    is_suzhou_topic,
    retrieve_graph_records,
)
from api.schemas import EvidencePack
from api.story_session import GroundDigest
from tools.kb_local import guess_categories, retrieve_statements
from tools.user_materials import merge_evidence, normalize_user_materials

logger = logging.getLogger("chinastory.ground")

#: Retrieval budget. Small and deterministic on purpose: the local KB is a
#: curated evidence file, not a search engine, and Ground must stay cheap.
TOP_K_CATEGORIES = 3
LIMIT_PER_CATEGORY = 3


@dataclass
class GroundOutcome:
    """Result of one Ground run. ``pack is None`` means: no usable evidence."""

    digest: GroundDigest
    pack: Optional[EvidencePack] = None
    error: Optional[str] = None
    categories: List[str] = field(default_factory=list)
    user_row_count: int = 0
    local_row_count: int = 0
    kg_row_count: int = 0
    kg_note: str = ""

    @property
    def succeeded(self) -> bool:
        return self.pack is not None


def _empty_digest(gaps: List[str], note: str) -> GroundDigest:
    return GroundDigest(
        evidence_pack_id=None,
        source_ids=[],
        evidence_ids=[],
        suggestions=[],
        evidence_gaps=gaps,
        retrieval_note=note,
    )


def run_ground(
    topic: str,
    user_materials: str = "",
    *,
    top_k_categories: int = TOP_K_CATEGORIES,
    limit_per_cat: int = LIMIT_PER_CATEGORY,
) -> GroundOutcome:
    """Run the deterministic Ground chain. Never raises by contract.

    Every stage failure is logged (``logger.exception``/``logger.warning``)
    and recorded on the returned outcome; a partially failed run simply
    contributes fewer (or zero) rows. An EMPTY outcome keeps the task in
    GROUND upstream and never pretends evidence exists.
    """
    topic = (topic or "").strip()
    errors: List[str] = []
    gaps: List[str] = []

    # --- Stage 1: user materials (用户上传; verbatim, no cleanup of facts) ---
    user_rows: List[dict] = []
    if user_materials and user_materials.strip():
        try:
            user_rows = normalize_user_materials(user_materials, theme=topic)
        except Exception:  # noqa: BLE001 - recorded, never swallowed silently
            logger.exception("normalize_user_materials failed (topic=%r)", topic)
            errors.append("用户资料解析失败，本轮未纳入用户材料")
            user_rows = []
    else:
        gaps.append("用户未提供参考资料（user_materials 为空）")

    # --- Stage 2: local KB retrieval (本地库; deterministic, offline) ---
    categories: List[str] = []
    local_rows: List[dict] = []
    try:
        categories = guess_categories(topic, top_k=top_k_categories)
    except Exception:  # noqa: BLE001
        logger.exception("guess_categories failed (topic=%r)", topic)
        errors.append("本地知识库类目匹配异常")
    if categories:
        try:
            local_rows = retrieve_statements(
                categories, limit_per_cat=limit_per_cat, query=topic, require_topic_overlap=True
            )
        except Exception:  # noqa: BLE001
            logger.exception("retrieve_statements failed (topic=%r)", topic)
            errors.append("本地知识库检索异常")
        if not local_rows:
            gaps.append(
                "本地知识库在类目 [" + "、".join(categories) + "] 中未检索到证据条目"
            )
    else:
        gaps.append("本地知识库未命中与主题相关的类目")

    # --- Stage 2b: 非遗知识图谱检索（只读，缺配置/失败时降级不阻断） ---
    kg_records: List[dict] = []
    kg_rows: List[dict] = []
    kg_note = ""
    from api.neo4j_client import Neo4jConfigError, Neo4jConnectionError, is_configured

    if is_configured():
        if is_suzhou_topic(topic):
            try:
                from api.neo4j_client import get_driver

                kg_records = retrieve_graph_records(get_driver(), topic=topic)
                kg_rows = graph_records_to_rows(kg_records)
                kg_note = f"Neo4j 苏绣图谱命中 {len(kg_rows)} 条 Claim 证据链。"
            except (Neo4jConfigError, Neo4jConnectionError, KgReaderError) as exc:
                logger.warning("kg retrieval failed (topic=%r): %s", topic, exc)
                kg_note = f"Neo4j 图谱检索未参与本轮（{exc.__class__.__name__}），不伪造图谱证据。"
            except Exception:  # noqa: BLE001
                logger.exception("kg retrieval unexpected failure (topic=%r)", topic)
                kg_note = "Neo4j 图谱检索异常，本轮不参与。"
    else:
        from api import kg_shared_fallback as _shared

        if _shared.ground_enabled():
            try:
                kg_rows, kg_raw = _shared.shared_graph_rows(topic)
                segments: List[str] = []
                expanded = False
                for rec in kg_raw or []:
                    if not isinstance(rec, dict):
                        continue
                    for seg in rec.get("matched_segments") or []:
                        if seg not in segments:
                            segments.append(str(seg))
                    if rec.get("coverage"):
                        expanded = True
                if kg_rows:
                    if expanded and len(segments) > 1:
                        kg_note = (
                            f"非遗知识图谱命中 {len(kg_rows)} 条事实断言"
                            f"（按图谱词表拆词检索：{' / '.join(segments)}）。"
                        )
                    else:
                        kg_note = f"非遗知识图谱命中 {len(kg_rows)} 条事实断言。"
                else:
                    kg_note = "非遗知识图谱未命中该主题。"
            except Exception:  # noqa: BLE001
                logger.exception("shared kg retrieval failed (topic=%r)", topic)
                kg_note = "非遗知识图谱检索异常，本轮不参与。"
        else:
            kg_note = "Neo4j 图谱未配置（缺 NEO4J_*），本轮仅使用本地检索。"

    # --- Stage 3: merge (order preserved, source_type preserved) ---
    try:
        merged = merge_evidence(user_rows, local_rows + kg_rows, prefer_user_first=True)
    except Exception:  # noqa: BLE001
        logger.exception("merge_evidence failed (topic=%r)", topic)
        errors.append("证据合并异常")
        merged = []

    # --- Stage 4: canonical pack (fail closed on zero valid rows) ---
    try:
        pack = build_evidence_pack(merged)
    except EvidenceAdapterError as exc:
        logger.warning(
            "ground produced no usable evidence (topic=%r): %s", topic, exc
        )
        if errors:
            gaps.extend(errors)
        note = (
            "已检索本地知识库、非遗知识图谱与用户材料，但未产生可用证据；"
            "任务保持 GROUND 阶段，不伪造证据包（evidence_status 保持 NOT_EVALUATED）。"
            + (f" 图谱反馈：{kg_note}" if kg_note else "")
        )
        if kg_note and "未命中" in kg_note:
            gaps.append(kg_note)
        return GroundOutcome(
            digest=_empty_digest(gaps, note),
            pack=None,
            error="; ".join(errors) if errors else None,
            categories=categories,
            user_row_count=len(user_rows),
            local_row_count=len(local_rows),
            kg_row_count=len(kg_rows),
            kg_note=kg_note,
        )

    # --- Stage 4b: 图谱出处补全（真实 EvidenceSpan + Source.title；失败降级） ---
    if kg_records:
        try:
            pack = enrich_pack_with_graph(pack, kg_records)
        except KgReaderError as exc:
            logger.warning("kg pack enrichment failed (topic=%r): %s", topic, exc)
            kg_note += " 图谱出处补全失败，保留 canonical pack 原样。"

    kg_part = (
        f"图谱 {len(kg_rows)} 条"
        if kg_rows
        else (f"（{kg_note}）" if kg_note else "")
    )
    note = (
        f"本地检索 {len(local_rows)} 条、用户材料 {len(user_rows)} 条、{kg_part}"
        f"合并去重后 {len(pack.items)} 条证据 / {len(pack.sources)} 个来源；"
        "证据尚未经过任何事实核查（evidence_status=NOT_EVALUATED）。"
    )
    digest = GroundDigest(
        evidence_pack_id=pack.evidence_pack_id,
        source_ids=[s.source_id for s in pack.sources],
        evidence_ids=[i.evidence_id for i in pack.items],
        suggestions=[],  # suggestion generation is a planner capability, not Ground
        evidence_gaps=[],
        retrieval_note=note,
        sources=list(pack.sources),
        # 只读证据投影：让前端证据页在刷新后仍能把 ev_ 哈希渲染为事实原文。
        evidence_items=list(pack.items),
    )
    return GroundOutcome(
        digest=digest,
        pack=pack,
        error=None,
        categories=categories,
        user_row_count=len(user_rows),
        local_row_count=len(local_rows),
        kg_row_count=len(kg_rows),
        kg_note=kg_note,
    )
