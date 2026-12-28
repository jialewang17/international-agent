## MODIFIED Requirements

### Requirement: 证据包生成

系统 SHALL 在 Ground 阶段基于可用来源生成规范的 EvidencePack，并将其绑定到当前 Story Task 会话，供后续 Plan 与 Gate A 引用。

#### Scenario: 生成本地确定性证据包

- **WHEN** 用户完成 Define 且提供资料或命中本地知识库的相关有效证据
- **THEN** 系统 SHALL 生成 canonical EvidencePack 并绑定到当前会话

#### Scenario: 证据包可追溯

- **WHEN** 证据包被生成
- **THEN** 每条证据 SHALL 关联到其 Source，且可被后续阶段按 evidence_id 引用

#### Scenario: 仅主题类别相同

- **WHEN** 只检索到与主题无关的同类补齐条目且无其他可用证据
- **THEN** 系统 MUST 排除这些补齐条目，保持 Ground 阶段并提示补充材料
