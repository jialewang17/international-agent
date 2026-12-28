# ChinaStory Evaluation 规范（正式评价输入契约）

## Purpose

定义正式 master/target ContentVersion 的评价输入如何只读地从服务端可信 Store 组装，以及现有 Evaluation 与 Coverage 接口对正式版本的读取与失败关闭行为。本 delta 不接入 Evaluation Judge、不产生分数、不执行修订或批准。

## ADDED Requirements

### Requirement: 正式评价输入契约

系统 SHALL 能从服务端可信 Store 为正式 ContentVersion 组装评价输入，包含：task_id 与正式 ContentVersion（content_role/language/plan_revision/content_sha256）；master/target 关联（master_ref、关联方法/目标版本）；正式 Claim 快照；canonical EvidencePack；候选引用↔正式 Claim 关联边与待核验记录；证据原始片段是否可用及来源定位；并明确各语义状态（结构关联 NOT_EVALUATED / 原始来源 NOT_VERIFIED / human_review PENDING）。输入 MUST 只来自服务端 Store，不得接受客户端提交的 Claim、EvidencePack 或 Gate 状态。

#### Scenario: 正式目标稿评价输入

- **WHEN** 请求解析一个合法正式 target 版本
- **THEN** 系统 SHALL 返回带 master/target 关联标识、canonical EvidencePack、该版本专属 Claim 快照与候选关联的输入对象，且 master_ref 必须指向同任务、同 EvidencePack、同 plan_revision 的 master 版本

#### Scenario: 跨任务、过期或缺失输入

- **WHEN** task_id 不匹配、expected digest 不匹配、EvidencePack 或 Claim 快照缺失、Claim 未定位/不属于当前版本、master_ref 失效或 master-target 的 plan_revision/pack 不一致
- **THEN** 系统 SHALL 失败关闭并返回机器可读错误码，不组装部分输入、不产生评价结果、不修改任何 Store

#### Scenario: 计算期间变更

- **WHEN** 组装评价输入期间版本内容发生变更
- **THEN** 系统 SHALL 以 `CONTENT_STALE` 拒绝旧结果

### Requirement: 现有评价与 Coverage 接口接入正式版本

系统 SHALL 在既有 `POST /api/evaluations/run` 对正式版本返回 `evaluation_input`（保持原 `EvaluationResult` 语义，不因候选关联将 Part 1 改成 PASS，不接入 Judge、不生成分数字段或批准），并在既有 `POST /api/coverage/inspect` 对正式版本返回只读 `claim_association`；Legacy 版本行为保持兼容。

#### Scenario: 评价接口读取正式版本

- **WHEN** 对正式 target 版本调用 `/api/evaluations/run`
- **THEN** 响应 SHALL 包含既有 `data`（Part 1 按正式 Claim 的 `Claim.evidence_ids` 判定，候选关联不改变 traceable/unbound）与 `evaluation_input`；未配置 Judge 时不得编造维度分、总分或批准

#### Scenario: Coverage 接口读取正式版本

- **WHEN** 对正式版本调用 `/api/coverage/inspect`
- **THEN** 响应 SHALL 保留既有 `index`，并返回与 index 相同 sha 快照的 `claim_association`；中英文版本的 Claim 不得混入彼此结果

#### Scenario: 混合 Claim 与 Legacy 兼容

- **WHEN** 正式版本混入其他语言/版本 Claim，或 Legacy 版本调用两接口
- **THEN** 正式版本 SHALL 被 409 失败关闭；Legacy 版本 SHALL 保持原有 `index`/Part 1 行为且 `claim_association` 为 null、不返回 `evaluation_input`
