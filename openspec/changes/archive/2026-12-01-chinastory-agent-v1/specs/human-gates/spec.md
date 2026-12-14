# Human Gates 规范

## Purpose

定义三道核心人工门控 Gate A/B/C 的触发条件与行为，以及 Green/Yellow/Red 风险策略如何决定自动继续、提醒或阻断。门禁用于把人机责任边界显式化，避免 Agent 变成连续确认页面。

## ADDED Requirements

### Requirement: Gate A 任务确认

系统 SHALL 在 Define 阶段设置 Gate A，用于确认“为谁、为什么任务、生产什么内容”，且未确认前不得进入后续阶段。

#### Scenario: 任务确认后放行

- **WHEN** 用户确认了目标受众、任务目标与内容类型
- **THEN** 系统 SHALL 记录 Gate A 通过并允许进入 Ground 阶段

#### Scenario: 未确认不放行

- **WHEN** Task Context 尚未通过 Gate A 确认
- **THEN** 系统 SHALL 拒绝进入后续阶段

### Requirement: Gate B 证据例外阻断

系统 SHALL 仅在出现关键风险时通过 Gate B 阻断，包括关键 Claim 缺证据、关键来源不可追溯、来源严重冲突、改稿新增未经支持的事实或已核验事实发生 Fact Drift。

#### Scenario: 无风险时自动通过

- **WHEN** 证据充分且无关键冲突或漂移
- **THEN** 系统 SHALL 自动通过 Gate B，不强制人工确认

#### Scenario: 关键风险阻断

- **WHEN** 出现关键 Claim 缺证据或严重证据冲突
- **THEN** 系统 SHALL 阻断 Gate B 并转入人工处理

### Requirement: Gate C 最终批准

系统 SHALL 要求任何对外最终版本必须由人批准，且只认可已持久化的人工批准记录，客户端不得自证批准。

#### Scenario: 缺少人工批准记录

- **WHEN** 请求批准一个没有持久化人工 ACCEPT 记录的版本
- **THEN** 系统 SHALL 拒绝批准请求

#### Scenario: 存在有效批准记录

- **WHEN** 存在与当前内容版本匹配的人工 ACCEPT 记录
- **THEN** 系统 SHALL 允许进入批准状态

### Requirement: 风险分级策略

系统 SHALL 按 Green/Yellow/Red 分级处理变更：Green 不改变事实的低风险变化自动继续；Yellow 提醒但不阻断；Red 阻断并进入人工处理。

#### Scenario: Green 自动继续

- **WHEN** 变更仅涉及格式、长度、措辞或平台排版且不改变事实
- **THEN** 系统 SHALL 自动继续执行

#### Scenario: Red 阻断

- **WHEN** 变更涉及关键事实冲突、无依据的重要 Claim 或破坏 Fact Lock
- **THEN** 系统 SHALL 阻断并进入人工处理
