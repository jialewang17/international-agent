# Cross-cultural Planning 规范

## Purpose

定义 Plan 阶段如何基于 Task Context、Audience Profile 与 Evidence Pack 生成 Content/Narrative Plan。规划强调可观察的受众变量与文化语境桥接，而非国籍刻板印象。

## Requirements

### Requirement: 叙事计划生成

系统 SHALL 在 Plan 阶段基于 Task Context、Audience Profile 与 Evidence Pack 生成 Content/Narrative Plan，并给出多个可选故事方向。

#### Scenario: 生成多个方向

- **WHEN** Plan 输入齐备且调用规划能力
- **THEN** 系统 SHALL 产出两到三个叙事方向供用户选择

#### Scenario: 计划版本分配

- **WHEN** 用户保存一个计划方向
- **THEN** 系统 SHALL 为该计划分配可追踪的版本号

### Requirement: 可观察受众变量

系统 SHALL 使用可观察变量描述受众（语言、先验知识、可能的未知术语、可用文化锚点、平台内容环境与期望深度），而不使用国籍刻板印象。

#### Scenario: 避免刻板印象

- **WHEN** 生成 Audience Profile
- **THEN** 系统 SHALL 以可观察变量描述受众，且不得仅以国籍推断受众特征

### Requirement: 计划反馈修订

系统 SHALL 支持用户对计划给出反馈并触发修订，修订后分配新版本并保持旧版本可追溯。任何新 Plan 版本 MUST 使既有 Gate B 联合确认与 Gate A 证据结果失效，直到新版本通过证据检查并由用户重新联合确认。

#### Scenario: 反馈触发修订

- **WHEN** 用户对当前计划提交反馈
- **THEN** 系统 SHALL 生成修订版计划、分配新版本号，并保留历史版本

#### Scenario: 修订使联合确认与证据结果失效

- **WHEN** Plan 从已确认版本修订为新版本
- **THEN** 系统 SHALL 将 Gate B 标记为失效，并禁止继续使用旧 Gate A 结果

#### Scenario: 重新确认后才可继续

- **WHEN** 新 Plan 版本重新通过 Gate A 证据检查
- **THEN** 系统 SHALL 允许用户重新执行 Gate B 联合确认，旧版本的结果仍保持失效

### Requirement: 规划证据约束

系统 SHALL 限制 Narrative Plan 只引用当前 EvidencePack 内的证据，超出范围的引用 MUST 被剔除或标记为缺口。

#### Scenario: 计划越界引用

- **WHEN** 计划引用证据包之外的 evidence_id
- **THEN** 系统 SHALL 剔除该引用并记录为缺口
