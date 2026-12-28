## MODIFIED Requirements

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
