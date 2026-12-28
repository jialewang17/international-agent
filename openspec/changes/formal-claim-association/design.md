# Design: Formal Claim Association (S1-2)

## 1. 复用边界

| 既有实现 | S1-2 复用方式 |
|---|---|
| `DeterministicClaimExtractor` | 正式 Claim 仍由它从保存正文提取；S1-2 不再改写、拆句或替换 Claim。 |
| `ClaimStore` | 只读 `get_many(pack_id, version.claim_ids)`；候选关联不写回 Claim、不修改 `Claim.evidence_ids`。 |
| `SourceTextIndex` / `build_source_text_index` | 提供正式 Claim 的原文 occurrence 区间、稳定 ID 校验与 block/sentence 边界；关联以 occurrence 区间交集为依据。 |
| `ContentVersionStore` | 读取版本快照（deep copy）；正式 master/target 链接与 plan_revision/pack 一致性校验；不回写。 |
| `EvidencePackStore` | 只读取 version.evidence_pack_id 对应的 canonical pack；外来 pack 的 evidence_id 不进入关联。 |
| `api/text_anchor.py` | 从 S1-1E 的边界安全定位逻辑提取；`tools/generation_support._claim_text_locates` 委托同一实现，行为不变。 |
| `api/evaluation.py` / `evaluation_part1.py` | `/api/evaluations/run` 对正式版本传入解析后的 claims/pack；Part 1 继续按 `Claim.evidence_ids` 判定，因此候选关联不会把 Claim 变成 traceable。 |

未修改：判定算法、Rubric、Gate B/C、Revision Loop、Claim 提取算法、六体裁方法正文、前端、知识库与模型配置。

## 2. 候选引用 → 正式 Claim 关联算法

输入：同一份 `ContentVersion` 快照（content + `evidence_map` + `content_role`/`language`/`plan_revision`/`master_ref`）、该版本的 ClaimStore 快照、canonical `EvidencePack`。

1. 调用 `build_source_text_index(version, claims)` 校验 Claim 集合等于 `version.claim_ids`、ID 与文本指纹一致，并得到每条 Claim 的原始区间 occurrence。
2. 对 `evidence_map` 每一行：
   - 校验行结构、局部 `candidate_claim_id`（允许重复检测并保留）、evidence_ids 类型/重复；
   - 用共享 `locate_claim_text_spans` 定位 `claim_text` 的边界安全区间（精确优先；否则仅去掉句末标点后定位，并校验 ASCII 词/数字边界）；
   - 与 occurrence 求交集：只有候选片段完整覆盖对应 Claim sentence（或等于去掉句末标点后的 sentence 核心）才产生可靠映射；仅局部重叠记为 `partial_overlap_claim_ids` 并使该行 `PENDING_REVIEW`，不建立边；
   - evidence_id 仅接受当前 canonical pack 中存在的项；不在包内的进入 `unresolved_evidence_ids` / `out_of_pack_evidence_refs` 并使该行 `PENDING_REVIEW`。
3. 行状态 `CANDIDATE_LINKED` 当且仅当：局部 candidate id 合法且不重复、claim_text 有效且完整覆盖至少一条正式 Claim、evidence_ids 至少一个有效且全部在 canonical pack 内、无重复 evidence ID。否则 `PENDING_REVIEW`，保留原始文本、定位区间、重叠 Claim、原因列表。
4. 对每条正式 Claim（按 `version.claim_ids` 顺序）：
   - 建立 `linked_candidate_refs`（仅来自 `CANDIDATE_LINKED` 行）与 `candidate_evidence_ids`（eligible 行 evidence 并集，支持一条 Claim 多证据）；
   - 无候选行 → `NO_CANDIDATE_REFERENCE`；仅有 pending/partial 行 → `CANDIDATE_REFERENCE_PENDING_REVIEW` / `PARTIAL_CANDIDATE_SPAN_ONLY`；均保持 `PENDING_REVIEW`；
   - `structural_flags`：`QUESTION_FORM`（以 `?`/`？` 结尾）、`LEADING_TITLE_LINE`（master 首行标题对应 Claim）；仅结构提示，不宣称语义非事实性。
   - `claim_store_evidence_ids` 单独保留，不与候选 evidence 混合。
5. 结果中每条边含确定性 `edge_id = "cle_" + sha256(version_id\0row_index\0candidate_claim_id\0formal_claim_id)`；重复计算完全一致。

所有 `support_status` / `semantic_support_status` 恒为 `NOT_EVALUATED`；`original_source_verification` 恒为 `NOT_VERIFIED`；`human_review=PENDING`。

## 3. 证据来源与原文片段状态

`evidence_provenance` 对 canonical pack 的每个 item 给出独立维度：

- `evidence_existence_status=IN_CANONICAL_PACK`；
- `source_binding_status=SOURCE_PRESENT|SOURCE_MISSING`，并给 `source_type` / `source_title` / `source_locator`；
- `original_span_status=ORIGINAL_SPAN_AVAILABLE|ORIGINAL_SPAN_MISSING`；仅接受 `span.source_id == item.source_id` 且 `text` 非空的 `EvidenceSpan`；`original_spans` 只列真实 span，绝不把 `statement` 填成 `quote_original`；
- `evidence_statement_present` 与 `evidence_statement_role=EVIDENCE_SUMMARY_NOT_ORIGINAL_QUOTE` 明确区分摘要与原文；
- `semantic_support_status=NOT_EVALUATED`、`original_source_verification=NOT_VERIFIED`。

真实 S1-1E 苏绣 pack 的 3 个 item `spans=[]`，因此全部 `original_span_available=false`，但仍保留 statement 摘要与来源 locator；不会自动成为已核验事实。

## 4. 可信评价输入契约

`resolve_formal_evaluation_context()` / `prepare_formal_evaluation_input()` 只读 Store：

- 校验 version 存在、`task_id` 非空且与请求一致、`content_sha256` 与可选 expected 一致；
- 校验 `evidence_pack_id` 对应 canonical pack 存在、pack ID 相同；从 `ClaimStore.get_many(pack_id, version.claim_ids)` 读取精确 Claim 快照（缺失/冲突即失败）；
- 正式版本还要求：Claim 非空、`plan_revision` 为整数、所有 Claim 均能定位到本版本正文（否则 `CLAIM_VERSION_MISMATCH`），阻断中英 Claim 混用；
- target：`master_ref` 必须解析到同 task、同 EvidencePack、同 plan_revision 的 `master` 版本；
- master：在 `get_history(task_id)` 中查找 `master_ref==master` 的 target，并校验同 task/pack/plan_revision；不一致则 `MASTER_TARGET_LINK_INVALID`；
- 读完后再读取一次 version 对比，发现期间变更 → `CONTENT_STALE`。

返回 `FormalEvaluationInput`（可直接 JSON 序列化）：`task_id`、`content_version_id`、`content_role`、`language`、`plan_revision`、`master_ref`、`evidence_pack_id`、`content_sha256`、`master_target_link_status`、`master_version_id`、`linked_target_version_ids`、`canonical_evidence_pack`、`claim_association`，以及 `semantic_support_status=NOT_EVALUATED`、`human_review=PENDING`。

## 5. 接口接入与锁/写边界

- `POST /api/evaluations/run`：仅对 `content_role in {master,target}` 进入新分支——先解析 `FormalEvaluationInput`（失败映射 404/409 错误字符串 `CODE: reason`），再以同一 claims/pack 调用既有 `evaluate_content_version(judge=None)`；响应保持 `{ok, data: EvaluationResult}` 并新增顶层 `evaluation_input`。Part 1 仍因正式 Claim 没有 `Claim.evidence_ids` 而 `unbound` → `RETURN_TO_PART1`；不产生维度分数、不标记 ACCEPT/APPROVED。Legacy 版本路径保持原实现与响应（无 `evaluation_input`）。
- `POST /api/coverage/inspect`：完成原 `inspect_canonical_coverage` 后，若为正式版本则调用 `read_formal_claim_association(expected_content_sha256=index.content_sha256)`，把结果放在 `data.claim_association`；失败映射 409。Legacy 版本返回 `claim_association=None`，Coverage 原语义不变。
- 读取无缓存、无 Store 写入；不持有全局锁跨模型调用（本阶段无模型调用）。

## 6. 已知边界

- 关联仅为文本结构层面的确定性候选映射，不是语义支持、事实核查、Fact Lock 或批准。
- 复合句/原子事实拆分仍不在本阶段；`SourceTextIndex` 对复合句继续标记风险提示。
- 若错误 Claim 集合的文本恰好全部出现在正文中，文本定位无法识别语义错配；这是确定性文本关联的固有边界，后续 Evaluation 语义核查负责。
- 单进程内存 Store，无跨进程事务与持久化。
