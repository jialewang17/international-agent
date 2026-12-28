# Content Creation 规范（正式 Claim 与候选证据关联）

## Purpose

定义正式 ContentVersion 已保存的确定性 Claim 快照与模型候选 `evidence_map` 之间的可追溯结构关联、待核验保留以及原文片段/来源状态边界。所有关联仅为结构定位，不构成语义支持或事实核验。

## ADDED Requirements

### Requirement: 正式 Claim 与候选引用确定性关联

系统 SHALL 以正式版本实际保存的正文为依据，复用 DeterministicClaimExtractor 生成的正式 Claim 快照与 `SourceTextIndex` occurrence，将候选 `evidence_map` 行确定性关联到同一 ContentVersion 的正式 Claim。候选局部编号（如 `C1`）MUST 仅保留在候选命名空间，不得替代或冒充 `clm_...` 正式 Claim ID；所有关联 MUST 限定在当前 ContentVersion 正文与当前 canonical EvidencePack 内。

#### Scenario: 合法候选引用关联

- **WHEN** 候选行的 `claim_text` 在保存正文中定位为完整覆盖一条或多条正式 Claim sentence，且其 evidence_ids 均存在于当前 canonical EvidencePack
- **THEN** 系统 SHALL 为每个覆盖的正式 Claim 建立带确定性 `edge_id` 的候选关联边，并保留该行有效 evidence_ids

#### Scenario: 一条候选引用关联多条 Claim / 一条 Claim 关联多条证据

- **WHEN** 一条候选引用覆盖多句正文 Claim，或一条 Claim 由多行/多个 evidence_ids 支持
- **THEN** 系统 SHALL 保留多对多关系：一条候选行映射多条正式 Claim，一条 Claim 的候选证据为所有合格关联行 evidence_ids 的并集

#### Scenario: 无法可靠关联时保留待核验

- **WHEN** 候选行无法定位、仅部分覆盖 Claim sentence、候选 ID 重复、evidence_ids 非法或 evidence_id 不在 canonical pack 内
- **THEN** 系统 SHALL 将该行保留为 `PENDING_REVIEW` 并列出原因，不建立该行的可靠关联边；不得删除、强行匹配或默认通过

#### Scenario: 无候选引用的 Claim 保留

- **WHEN** 正式 Claim 没有对应候选行（例如母稿标题、问句或无候选引用的句子）
- **THEN** 系统 SHALL 将其列入未关联待核验清单并给出结构提示（如 `LEADING_TITLE_LINE`、`QUESTION_FORM`），不得遗漏

#### Scenario: 边界安全定位

- **WHEN** 候选文本与正文仅差句末标点或包含数字/拉丁词
- **THEN** 定位 SHALL 容忍句末标点但执行 ASCII 词/数字边界保护，禁止数字或英文单词被截断后误匹配；不通过改写、翻译或模糊相似度建立关联

### Requirement: 原文片段与来源状态分离

系统 SHALL 将证据存在、结构匹配、语义支持、原始来源核验作为独立状态记录。证据来源与原始片段 MUST 仅来自当前 canonical EvidencePack；不得把 `EvidenceItem.statement` 填充为 `quote_original`，不得因结构关联或原文片段存在而标记事实已核验或 Fact Lock。

#### Scenario: 原始片段缺失

- **WHEN** canonical EvidencePack 的 item 没有与自身 source_id 对应且文本非空的 EvidenceSpan（真实苏绣样本即为该情况）
- **THEN** 系统 SHALL 记录 `original_span_available=false`、`ORIGINAL_SPAN_MISSING`、`original_spans=[]`，同时保留证据存在与来源定位，且 `semantic_support_status=NOT_EVALUATED`、`original_source_verification=NOT_VERIFIED`

#### Scenario: 原始片段存在

- **WHEN** canonical item 含有效原始 EvidenceSpan
- **THEN** 系统 SHALL 记录 `original_span_available=true` 并返回实际 span 文本与区间，仍保持语义支持 `NOT_EVALUATED` 与来源核验 `NOT_VERIFIED`

### Requirement: 正式版本与存储不变量

系统 SHALL 以只读方式构建关联，不修改 ClaimStore 快照、Claim.evidence_ids、ContentVersion 或 EvidencePack，不写入新 Store，不产生确定性 Claim 之外的 Claim 或虚假版本引用。

#### Scenario: 重复计算稳定

- **WHEN** 对同一版本与 canonical pack 重复计算关联
- **THEN** 结果（边 ID、映射与状态）SHALL 完全一致，Store 中版本、Claim 与 pack 数量不变
