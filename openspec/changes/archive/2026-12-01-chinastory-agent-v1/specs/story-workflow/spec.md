# Story Workflow 规范

## Purpose

定义 ChinaStory Agent 的主线工作流：Story Task 从定义到批准的六阶段状态机、阶段间的推进条件，以及跨阶段的计划版本一致性约束。本规范描述系统应达成的目标行为；当前实现状态以 docs/IMPLEMENTATION_STATUS.md 为准。

## ADDED Requirements

### Requirement: 六阶段主流程

系统 SHALL 将每个 Story Task 的生命周期组织为六个有序阶段：Define、Ground、Plan、Create、Revise & Audit、Approve，且阶段只能按此顺序推进。

#### Scenario: 阶段顺序推进

- **WHEN** 一个 Story Task 处于 Define 阶段且其 Task Context 已确认
- **THEN** 系统 SHALL 允许该任务进入 Ground 阶段，且不允许跳跃到 Plan 或之后的阶段

#### Scenario: 拒绝乱序推进

- **WHEN** 调用方请求将一个尚未完成 Ground 的任务直接进入 Create 阶段
- **THEN** 系统 SHALL 拒绝该请求并返回明确的阶段错误，而不改变任务状态

### Requirement: 任务上下文定义

在 Define 阶段，系统 SHALL 只要求确认真正影响本次任务的变量（Topic、Goal、Genre、Platform、Audience 及用户本次材料），并输出 Task Context。

#### Scenario: 生成任务上下文

- **WHEN** 用户提供主题、目标、体裁、平台与受众并完成确认
- **THEN** 系统 SHALL 生成绑定本次任务的 Task Context 并进入 Gate A 任务确认

#### Scenario: 不重复询问稳定信息

- **WHEN** Stable Profile 中已存在可复用的稳定信息
- **THEN** 系统 SHALL 不再重复询问该信息，仅收集本次任务特有变量

### Requirement: 上下文三层分离

系统 SHALL 区分 Stable Profile、Task Context 与 Dynamic Evidence 三类上下文，且不得因某事实曾出现在 Stable Profile 中，就默认其在新任务中仍然有效。

#### Scenario: 动态证据随任务更新

- **WHEN** 一个新任务启动且历史 Stable Profile 中包含某时间敏感事实
- **THEN** 系统 SHALL 将该事实视为待重新核验，而非直接作为本任务的有效证据

### Requirement: 计划版本一致性收敛

系统 SHALL 将 Gate A 的确认版本与当前 Plan 版本绑定；当二者不一致时，所有依赖已确认计划的阶段操作 MUST 失败。

#### Scenario: 确认版本过期

- **WHEN** 用户在确认 Plan 后再次修订 Plan，使确认版本落后于当前 Plan 版本
- **THEN** 系统 SHALL 拒绝后续阶段操作，并要求用户重新确认当前 Plan

### Requirement: Create 未接线时显式失败

当 Story Task 的正式 Create 能力尚未接入调用链时，系统 SHALL 以明确的错误码拒绝生成请求，且不得返回伪造的成功内容。

#### Scenario: 正式创建请求被拒绝

- **WHEN** 客户端对一个真实 Story Task 请求正式生成而 Create 尚未接线
- **THEN** 系统 SHALL 返回 409 GENERATION_NOT_WIRED，且不调用模型、不写入任何 Store
