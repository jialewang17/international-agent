# Research Validation 规范

## Purpose

定义项目如何通过用户研究与对照实验验证技术方案的有效性。项目的核心不是证明大模型“能写”，而是验证 Graph RAG、Claim–Evidence、Evidence Gate、Fact Lock、Transcreation 与分层评价分别带来的实际价值。

## ADDED Requirements

### Requirement: 访谈发现问题

系统 SHALL 以 5–8 次半结构访谈或任务观察发现真实用户、真实工作流与核心痛点，且不要求受访者评价内部技术方案。

#### Scenario: 访谈聚焦真实流程

- **WHEN** 开展用户访谈
- **THEN** 系统 SHALL 围绕实际经历、流程、资料与事实问题、人工复核节点展开，而非让用户评价 Gate 或 Fact Lock

#### Scenario: 访谈不证明方案有效

- **WHEN** 访谈结果倾向支持某技术方案
- **THEN** 系统 SHALL 仅据此调整优先级与交互，不将其作为方案有效的证据

### Requirement: 对照实验验证方案

系统 SHALL 通过对照实验而非访谈投票验证技术方案，至少保留检索生成对照、证据门禁消融、Fact Lock、叙事策略与评价校准实验。

#### Scenario: 检索生成对照

- **WHEN** 验证检索增强效果
- **THEN** 系统 SHALL 在 Direct LLM、Vector RAG 与 Graph RAG 条件下比较无据 Claim、证据覆盖与人工核验成本

#### Scenario: 门禁消融

- **WHEN** 验证证据门禁价值
- **THEN** 系统 SHALL 在 No Gate 与 Evidence Gate 条件下比较事实错误与人工审核成本

#### Scenario: Fact Lock 实验

- **WHEN** 验证事实锁定价值
- **THEN** 系统 SHALL 比较普通改稿与 Fact-Locked 改稿的新增无据 Claim、事实漂移与改稿质量

### Requirement: 实验不预设结论

系统 SHALL 不预设任何技术方案一定有效，叙事策略等模块须通过 ON/OFF 实验判断其价值。

#### Scenario: 叙事策略开关实验

- **WHEN** Narrative Angles 作为显式模块被评估
- **THEN** 系统 SHALL 以 OFF 与 ON 条件比较，且不预设其一定有效

### Requirement: 逐维评价校准

系统 SHALL 在 Human Ratings 与 ChinaStory Evaluation Skill 之间逐维比较一致性、偏差与漏检，而非只比较总分。

#### Scenario: 逐维一致性比较

- **WHEN** 校准自动评价与人工评分
- **THEN** 系统 SHALL 逐维度比较一致性与偏差，而非仅比较加权总分

### Requirement: 实现状态与宣称边界

系统 SHALL 在 README、答辩与论文中遵守实现状态边界，不得把独立模块、离线替身或未接线能力表述为端到端完整运行。

#### Scenario: 避免过度宣称

- **WHEN** 描述系统当前能力
- **THEN** 系统 SHALL 引用实现状态文档，且明确区分已接入、独立模块、离线测试与未接入
