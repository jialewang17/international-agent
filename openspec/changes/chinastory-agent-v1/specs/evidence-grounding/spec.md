# Evidence Grounding 规范

## Purpose

定义 Ground 阶段如何把用户资料、本地知识库与图谱检索的结果组织为可追溯的证据基础，建立 Claim–EvidenceSpan–Source 映射，并判断证据充分性。本规范描述目标行为；当前真实图谱尚未接入生产链路。

## ADDED Requirements

### Requirement: 证据包生成

系统 SHALL 在 Ground 阶段基于可用来源生成规范的 EvidencePack，并将其绑定到当前 Story Task 会话，供后续 Plan 与 Gate B 引用。

#### Scenario: 生成本地确定性证据包

- **WHEN** 用户完成 Define 且提供资料或命中本地知识库
- **THEN** 系统 SHALL 生成 canonical EvidencePack 并绑定到当前会话

#### Scenario: 证据包可追溯

- **WHEN** 证据包被生成
- **THEN** 每条证据 SHALL 关联到其 Source，且可被后续阶段按 evidence_id 引用

### Requirement: Claim 溯源映射

系统 SHALL 尽可能把内容中的可核查 Claim 映射回 EvidenceSpan 与 Source，而不是仅提供文末来源列表。

#### Scenario: 建立映射链

- **WHEN** 内容中存在可核查 Claim 且其有对应证据
- **THEN** 系统 SHALL 建立 Claim → EvidenceSpan → Source 的映射，供前端与审计层展示

#### Scenario: 句子级 Claim 边界

- **WHEN** 系统当前仅支持句子级 Claim 提取且 spans 为空
- **THEN** 系统 SHALL 以句子粒度记录 Claim，并明确标注其尚未精确到 span

### Requirement: 引用范围约束

系统 SHALL 拒绝 Plan 与 Gate B 引用当前 EvidencePack 之外的 evidence_id，并将未知引用记录为证据缺口。

#### Scenario: 剔除未知证据引用

- **WHEN** 计划中引用了不属于当前证据包的 evidence_id
- **THEN** 系统 SHALL 剔除该引用并将其标记为缺口，而非静默接受

### Requirement: 证据充分性判断

系统 SHALL 对当前证据基础给出充分性判断，并在关键 Claim 缺证据时产生可供门禁使用的阻断信号。

#### Scenario: 关键 Claim 缺证据

- **WHEN** 关键 Claim 没有可追溯的证据支持
- **THEN** 系统 SHALL 判定为证据不足并向 Gate B 提供 MISSING_CRITICAL 信号
