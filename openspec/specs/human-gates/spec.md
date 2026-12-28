# Human Gates 规范

## Purpose

定义三道核心门禁 Gate A/B/C 的触发条件与行为，以及 Green/Yellow/Red 风险策略如何决定自动继续、提醒或阻断。门禁用于把人机责任边界显式化，避免 Agent 变成连续确认页面。

## Requirements

### Requirement: Gate A 证据充分性审查

系统 SHALL 在每个候选和反馈修订方案展示前执行可信证据检查，检查对象包含任务设置、候选内容及当前 EvidencePack。选择并保存候选时，Gate A 结果 MUST 绑定选定内容、正式版本、任务及证据快照；没有有效可信判定时 MUST NOT 默认通过。

#### Scenario: 展示前自动执行

- **WHEN** 系统生成候选方案或按反馈修订
- **THEN** 系统 SHALL 先自动检查，只有通过检查的方向可供用户选择。未选择前禁止写入任务级通过状态

#### Scenario: 结果绑定当前版本与证据

- **WHEN** Gate A 写入结果
- **THEN** 系统 SHALL 记录被检查的 Plan 版本与 EvidencePack 标识；任一不匹配时不得作为放行依据

#### Scenario: 无风险时自动通过

- **WHEN** 当前 Plan 的证据充分且无关键冲突或漂移
- **THEN** 系统 SHALL 自动判定通过 Gate A，不强制人工确认

#### Scenario: 关键风险阻断

- **WHEN** 出现关键 Claim 缺证据或严重证据冲突
- **THEN** 系统 SHALL 阻断 Gate A 并转入人工处理

#### Scenario: 无有效判定不得默认通过

- **WHEN** 评估器不可用、结果缺失，或检查期间 Plan/证据发生变化
- **THEN** 系统 SHALL 保持未通过/待评估状态并阻断 Create，不得把缺失结果当作 SUFFICIENT

### Requirement: Gate B 任务与方案联合确认

系统 SHALL 在 Plan 阶段、已保存且通过证据审查的当前 NarrativePlan 上设置 Gate B，且 Gate B 只确认 TaskContext 与当前 Plan 版本的联合方案。Define 阶段 MUST NOT 执行 Gate B，也不得以 Gate B 阻止进入 Ground 或 Plan。

#### Scenario: Define 完成后允许 Ground 与 Plan

- **WHEN** 用户完成 Define 的任务参数确认并生成 Task Context
- **THEN** 系统 SHALL 允许进入 Ground 和 Plan，Gate B 保持未确认状态

#### Scenario: Plan 之后联合确认

- **WHEN** 用户在当前 Plan 版本已保存且证据充分后确认 Task Context 与该 Plan
- **THEN** 系统 SHALL 记录 Gate B 通过，并把确认绑定到该 Plan 版本

#### Scenario: 任务确认后放行

- **WHEN** 用户在 Plan 之后联合确认 TaskContext 与当前 Plan 版本
- **THEN** 系统 SHALL 记录 Gate B 通过，复用同一任务、版本与证据的有效检查结果，不再触发模型

#### Scenario: 未确认不放行

- **WHEN** Gate B 尚未通过
- **THEN** 系统 SHALL 拒绝进入 Create 或 Approve，但不得阻止 Ground 与 Plan

#### Scenario: 没有 Plan 不得执行 Gate B

- **WHEN** 当前任务还没有已保存的 NarrativePlan 版本却请求执行 Gate B
- **THEN** 系统 SHALL 拒绝请求且不改变任务状态

#### Scenario: 计划或任务上下文变更使确认失效

- **WHEN** Gate B 通过后 Plan 产生新版本，或 Task Context 被实质修改
- **THEN** 系统 SHALL 使原 Gate B 失效，并要求重新联合确认

#### Scenario: 无有效审查结果

- **WHEN** 当前版本未审、审查未通过、确认携带错误版本或任务设置发生变化
- **THEN** 系统 MUST 拒绝此次联合确认，不得将本次请求作为有效批准

### Requirement: Gate C 最终批准

系统 SHALL 仅在接受服务端人工审核 `ACCEPT` 记录时允许最终批准，且该记录必须精确绑定 `task_id`、`content_version_id`、`evaluation_id`。客户端提交的 approved 标记、状态或自证记录 MUST NOT 作为批准依据。

#### Scenario: 缺少人工批准记录

- **WHEN** 请求批准一个没有服务端人工 ACCEPT 记录的版本
- **THEN** 系统 SHALL 拒绝批准请求

#### Scenario: 存在有效批准记录

- **WHEN** 存在与 task、content version、evaluation 精确匹配的人工 ACCEPT 记录
- **THEN** 系统 SHALL 允许进入批准状态

#### Scenario: 缺少人工审核记录

- **WHEN** 请求批准的内容版本没有对应的服务端人工 ACCEPT 记录
- **THEN** 系统 SHALL 拒绝批准

#### Scenario: 三元绑定精确匹配

- **WHEN** 存在同时匹配 task、content version 与 evaluation 的人工 ACCEPT 记录
- **THEN** 系统 SHALL 允许该版本的批准状态

#### Scenario: 任一绑定不匹配

- **WHEN** 审核记录的任务、内容版本或评价与目标不一致
- **THEN** 系统 SHALL 拒绝批准

#### Scenario: 进程内记录不等于数据库持久化

- **WHEN** 当前人工审核记录仅保存在进程内 Store 且服务重启
- **THEN** 系统 SHALL 如实说明记录会丢失、需重新审核；MUST NOT 声称已经具备数据库持久化能力

### Requirement: 风险分级策略

系统 SHALL 按 Green/Yellow/Red 分级处理变更：Green 不改变事实的低风险变化自动继续；Yellow 提醒但不阻断；Red 阻断并进入人工处理。

#### Scenario: Green 自动继续

- **WHEN** 变更仅涉及格式、长度、措辞或平台排版且不改变事实
- **THEN** 系统 SHALL 自动继续执行

#### Scenario: Red 阻断

- **WHEN** 变更涉及关键事实冲突、无依据的重要 Claim 或破坏 Fact Lock
- **THEN** 系统 SHALL 阻断并进入人工处理

### Requirement: Gate A 的 SUFFICIENT 边界

Gate A 的 `SUFFICIENT` SHALL 仅表示当前 Plan 的中心信息与各部分获得证据陈述支持；MUST NOT 表示原始事实已经核验，也不等同于 Gate C 批准或允许公开发布。

#### Scenario: SUFFICIENT 不等于事实核验

- **WHEN** Gate A 返回 `SUFFICIENT`
- **THEN** 系统 SHALL 继续把原始事实核验留给 Part 1/人工复核，不得对外表述为“事实已核验”
