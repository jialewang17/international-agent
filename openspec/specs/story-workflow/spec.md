# Story Workflow 规范

## Purpose

定义 ChinaStory Agent 的主线工作流：Story Task 从定义到批准的六阶段状态机、阶段间的推进条件，以及跨阶段的计划版本一致性约束。本规范描述系统应达成的目标行为；当前实现状态以 docs/IMPLEMENTATION_STATUS.md 为准。

## Requirements

### Requirement: 六阶段主流程

系统 SHALL 将每个 Story Task 的生命周期组织为六个有序阶段：Define、Ground、Plan、Create、Revise & Audit、Approve。Define 完成后允许进入 Ground 与 Plan；Gate B 只在选定方案通过 Gate A 且保存后执行；任何阶段都不得跳过未完成的 Ground 或 Plan。

#### Scenario: 阶段顺序推进

- **WHEN** 一个 Story Task 完成 Define 且 Task Context 已保存
- **THEN** 系统 SHALL 允许进入 Ground，随后允许进入 Plan；Gate B 仍为未确认

#### Scenario: Define 后进入 Ground 与 Plan

- **WHEN** 用户完成 Define 的任务参数确认并生成 Task Context
- **THEN** 系统 SHALL 允许进入 Ground，并在 Ground 完成后允许进入 Plan，Gate B 仍保持未确认

#### Scenario: Gate B 在 Plan 之后

- **WHEN** 当前任务已保存并绑定通过 Gate A 的当前 NarrativePlan 版本
- **THEN** 系统 SHALL 允许执行 Gate B 联合确认，而不是在 Define 阶段执行

#### Scenario: 拒绝乱序推进

- **WHEN** 调用方请求将一个尚未完成 Ground 或尚未保存 Plan 的任务直接进入 Create
- **THEN** 系统 SHALL 拒绝该请求并返回明确的阶段错误，而不改变任务状态

### Requirement: 任务上下文定义

在 Define 和 Plan 输入准备阶段，系统 SHALL 只要求确认真正影响本次任务的变量（Topic、Genre、Platform、Audience、Language 及用户本次材料），并输出 Task Context。Define 的参数确认 MUST NOT 被视为 Gate B 通过。

#### Scenario: 生成任务上下文

- **WHEN** 用户提供主题、体裁、语言、平台与受众并完成参数确认
- **THEN** 系统 SHALL 生成绑定本次任务的 Task Context，并允许进入 Ground 与 Plan

#### Scenario: Define 确认不等于 Gate B

- **WHEN** Task Context 已在 Define 阶段保存
- **THEN** 系统 SHALL 仍将 Gate B 标记为未确认，直到 Plan 之后的联合确认完成

#### Scenario: 不重复询问稳定信息

- **WHEN** Stable Profile 中已存在可复用的稳定信息
- **THEN** 系统 SHALL 不再重复询问该信息，仅收集本次任务特有变量

### Requirement: 上下文三层分离

系统 SHALL 区分 Stable Profile、Task Context 与 Dynamic Evidence 三类上下文，且不得因某事实曾出现在 Stable Profile 中，就默认其在新任务中仍然有效。

#### Scenario: 动态证据随任务更新

- **WHEN** 一个新任务启动且历史 Stable Profile 中包含某时间敏感事实
- **THEN** 系统 SHALL 将该事实视为待重新核验，而非直接作为本任务的有效证据

### Requirement: 计划版本一致性收敛

系统 SHALL 将 Gate B 的确认版本与当前 Plan 版本绑定；Plan 产生新版本或 Task Context 被实质修改时，原 Gate B 与原 Gate A 结果 MUST 同时失效，所有依赖已确认计划的阶段操作 MUST 失败，直到重新联合确认。

#### Scenario: 确认版本过期

- **WHEN** 用户在 Gate B 确认后再次修订 Plan，使确认版本落后于当前 Plan 版本
- **THEN** 系统 SHALL 拒绝后续阶段操作，并要求用户重新确认当前 Plan

#### Scenario: 旧 Gate A 结果不得沿用

- **WHEN** Plan 或 EvidencePack 在 Gate A 评估后发生变化
- **THEN** 系统 SHALL 使该 Gate A 结果失效，不得用旧结果放行 Create 或 Approve

#### Scenario: 旧页面请求进入创作

- **WHEN** 当前任务已有新的已确认方案，而页面请求进入创作时缺少方案版本或版本与服务端不一致
- **THEN** 服务端 SHALL 拒绝进入创作并保持原阶段。当前版本的有效请求仍须满足人工确认及证据审查条件，且不得再次调用模型

#### Scenario: 只读查询

- **WHEN** 用户查看阻断原因或刷新状态
- **THEN** 工作台 SHALL 仅读取服务端状态，不触发阶段变更

### Requirement: Create 未接线时显式失败

当 Story Task 的正式 Create 能力尚未接入调用链时，系统 SHALL 以明确的错误码拒绝生成请求，且不得返回伪造的成功内容。

#### Scenario: 正式创建请求被拒绝

- **WHEN** 客户端对一个真实 Story Task 请求正式生成而 Create 尚未接线
- **THEN** 系统 SHALL 返回 409 GENERATION_NOT_WIRED，且不调用模型、不写入任何 Store
