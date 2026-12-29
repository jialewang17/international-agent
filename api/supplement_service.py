"""S1-5C 主动检索补证服务（主动补证闭环第一期限量版）。

PDF 规划的闭环：评价/修订建议需要补充新事实 → 把材料需求变成检索请求 →
找到真实出处和原文后构建**子证据包**（保留旧包 + 新证据）→ 生成/修订绑定
候选证据 → Part 1 统一核验 → 通过才建新版本锁；查不到或证据冲突未解决，
放弃该扩写或换成有依据的表达。

本模块实现其中**确定性的检索与子证据包构建**部分：
1. 以「主题 + 具体问题」驱动本地知识库检索（复用 tools.kb_local）与
   Neo4j 苏绣图谱检索（复用 api.kg_suzhou_reader，只读）；
2. 候选证据按 canonical 身份（source_id, evidence_id）去重：
   **与父证据包重复的候选一律丢弃**，保证子包只新增材料；
3. 父包条目逐条原样重建为 legacy rows → ``build_evidence_pack`` 重新
   canonical 化 → 校验「父包 evidence_id 全部保留」后才成为子包（fail-closed）；
4. 命中图谱记录时补全真实 EvidenceSpan / Source.title。

明确不做（保持事实安全边界）：
- 不改写、不合并、不"增强"任何父包既有条目；
- 不推翻 Gate A / Gate B 结论 —— 确认后的任务换包必须走返回 Ground 的
  显式路径（由调用方决定），本服务绝不静默替换已确认方案绑定的证据包；
- 检索无结果 → ok=False，不编造"无证据的补充"；
- 语义裁决（新证据能否支撑新说法）仍由 Part 1 统一负责。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from api.evidence_adapter import (
    EvidenceAdapterError,
    build_evidence_pack,
    evidence_id_for,
    source_id_for,
)
from api.kg_suzhou_reader import (
    KgReaderError,
    enrich_pack_with_graph,
    graph_records_to_rows,
    is_suzhou_topic,
    retrieve_graph_records,
)
from api.neo4j_client import Neo4jConfigError, Neo4jConnectionError, is_configured
from api.schemas import EvidencePack
from tools.kb_local import guess_categories, retrieve_statements

logger = logging.getLogger("chinastory.supplement")

#: 每轮补证的检索预算（小而确定，与 Ground 一致的克制风格）。
SUPPLEMENT_LIMIT_PER_CATEGORY = 3
SUPPLEMENT_TOP_K = 3


@dataclass
class SupplementOutcome:
    """一次补证检索的结果。``child_pack is None`` 表示未产生合法子包。"""

    ok: bool
    base_pack_id: str
    child_pack: Optional[EvidencePack] = None
    added_count: int = 0
    parent_item_count: int = 0
    child_item_count: int = 0
    local_row_count: int = 0
    kg_row_count: int = 0
    duplicates_skipped: int = 0
    note: str = ""
    reason: str = ""
    new_evidence_ids: List[str] = field(default_factory=list)


def run_supplement(
    base_pack: EvidencePack,
    question: str,
    *,
    kg_driver: Optional[object] = None,
    top_k: int = SUPPLEMENT_TOP_K,
    limit_per_cat: int = SUPPLEMENT_LIMIT_PER_CATEGORY,
) -> SupplementOutcome:
    """在 ``base_pack`` 基础上检索新材料并构建子证据包。永不抛异常。

    ``kg_driver`` 由调用方注入（已配置时传 ``neo4j_client.get_driver()`` 的
    结果）；传 None 且图谱已配置时内部惰性获取，未配置则跳过图谱检索。
    """
    base_pack_id = base_pack.evidence_pack_id
    question = (question or "").strip()
    if not question:
        return SupplementOutcome(
            ok=False,
            base_pack_id=base_pack_id,
            reason="补充检索问题为空，请先写明需要补什么材料（主题 + 具体问题）。",
        )

    parent_sources = {s.source_id: s for s in base_pack.sources}
    parent_item_ids = {i.evidence_id for i in base_pack.items}

    # --- 检索候选：本地知识库 ---
    local_rows: List[dict] = []
    try:
        categories = guess_categories(question, top_k=top_k)
        if categories:
            local_rows = retrieve_statements(
                categories,
                limit_per_cat=limit_per_cat,
                query=question,
                require_topic_overlap=False,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("supplement local retrieval failed: %s", exc)
        local_rows = []

    # --- 检索候选：Neo4j 苏绣图谱（仅苏绣主题；失败降级） ---
    kg_records: List[dict] = []
    kg_rows: List[dict] = []
    if is_suzhou_topic(question):
        try:
            if kg_driver is None and is_configured():
                from api.neo4j_client import get_driver

                kg_driver = get_driver()
            if kg_driver is not None:
                kg_records = retrieve_graph_records(kg_driver, topic=question)
                kg_rows = graph_records_to_rows(kg_records)
        except (Neo4jConfigError, Neo4jConnectionError, KgReaderError) as exc:
            logger.warning("supplement kg retrieval failed: %s", exc)
            kg_rows = []
        except Exception:  # noqa: BLE001
            logger.exception("supplement kg retrieval unexpected failure")
            kg_rows = []

    # --- 候选去重：canonical 身份与父包重复的候选一律丢弃 ---
    seen_parent = set(parent_item_ids)
    fresh_rows: List[dict] = []
    duplicates = 0
    for row in list(local_rows) + list(kg_rows):
        try:
            sid = source_id_for(str(row.get("source", "")))
            eid = evidence_id_for(sid, str(row.get("statement", "")))
        except Exception:  # noqa: BLE001
            duplicates += 1
            continue
        if eid in seen_parent:
            duplicates += 1
            continue
        seen_parent.add(eid)
        fresh_rows.append(row)

    if not fresh_rows:
        return SupplementOutcome(
            ok=False,
            base_pack_id=base_pack_id,
            local_row_count=len(local_rows),
            kg_row_count=len(kg_rows),
            duplicates_skipped=duplicates,
            reason=(
                "没有检索到父证据包之外的新材料；"
                "按规范不伪造证据，放弃该扩写或换成有依据的表达。"
            ),
            note="本地命中 %d 条 / 图谱命中 %d 条，均与父包重复或无效。"
            % (len(local_rows), len(kg_rows)),
        )

    # --- 父包条目原样重建为 rows（statement/source/source_type/category 不变） ---
    parent_rows: List[dict] = []
    for item in base_pack.items:
        src = parent_sources.get(item.source_id)
        if src is None:
            return SupplementOutcome(
                ok=False,
                base_pack_id=base_pack_id,
                reason=f"父证据包内部不一致：item {item.evidence_id} 缺少对应 Source。",
            )
        parent_rows.append(
            {
                "category": item.category,
                "statement": item.statement,
                "source": src.uri,
                "source_type": src.source_type,
            }
        )

    # --- 构建 + 校验子包：父包身份必须全部保留 ---
    try:
        child = build_evidence_pack(parent_rows + fresh_rows)
    except EvidenceAdapterError as exc:
        return SupplementOutcome(
            ok=False,
            base_pack_id=base_pack_id,
            reason=f"子证据包构建失败（fail-closed）：{exc}",
        )

    child_ids = {i.evidence_id for i in child.items}
    missing = parent_item_ids - child_ids
    if missing:
        return SupplementOutcome(
            ok=False,
            base_pack_id=base_pack_id,
            reason=f"子证据包丢失父包证据 {sorted(missing)}（fail-closed，不覆盖旧包）。",
        )

    # --- 图谱出处补全（真实 span / title；失败仅降级 note） ---
    if kg_records:
        try:
            child = enrich_pack_with_graph(child, kg_records)
        except KgReaderError as exc:
            logger.warning("supplement kg enrichment failed: %s", exc)

    new_ids = [i.evidence_id for i in child.items if i.evidence_id not in parent_item_ids]
    return SupplementOutcome(
        ok=True,
        base_pack_id=base_pack_id,
        child_pack=child,
        added_count=len(new_ids),
        parent_item_count=len(base_pack.items),
        child_item_count=len(child.items),
        local_row_count=len(local_rows),
        kg_row_count=len(kg_rows),
        duplicates_skipped=duplicates,
        new_evidence_ids=new_ids,
        note=(
            f"子证据包 {child.evidence_pack_id}：保留父包 {len(base_pack.items)} 条，"
            f"新增 {len(new_ids)} 条（本地 {len(local_rows)} / 图谱 {len(kg_rows)} 检索、"
            f"去重跳过 {duplicates}）。新证据能否支撑新说法仍由 Part 1 统一裁决。"
        ),
    )
