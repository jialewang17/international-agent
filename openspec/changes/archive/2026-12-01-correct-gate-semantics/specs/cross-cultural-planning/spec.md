# Cross-cultural Planning 规范（语义校正）

## Purpose

定义 Plan 阶段如何基于 Task Context、Audience Profile 与 Evidence Pack 生成 Content/Narrative Plan。规划强调可观察的受众变量与文化语境桥接，而非国籍刻板印象。

本校正明确：Plan 修订会产生新版本，并使既有 Gate A/Gate B 结果失效。

## MODIFIED Requirements

### Requirement: 计划反馈修订

系统 SHALL 支持用户对计划给出反馈并触发修订，修订后分配新版本并保持旧版本可追溯。任何新 Plan 版本 MUST 使既有 Gate A 确认与 Gate B 结果失效，直到用户重新联合确认并重新执行证据检查。

#### Scenario: 反馈触发修订

- **WHEN** 用户对当前计划提交反馈
- **THEN** 系统 SHALL 生成修订版计划、分配新版本号，并保留历史版本

#### Scenario: 修订使联合确认失效

- **WHEN** Plan 从已确认版本修订为新版本
- **THEN** 系统 SHALL 将 Gate A 标记为失效，并禁止继续使用旧 Gate B 结果

#### Scenario: 重新确认后才可继续

- **WHEN** 用户对新 Plan 版本重新完成 Gate A 联合确认
- **THEN** 系统 SHALL 允许重新执行 Gate B，旧版本的结果仍保持失效
