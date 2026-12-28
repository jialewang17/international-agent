## MODIFIED Requirements

### Requirement: 叙事计划生成

系统 SHALL 在 Plan 阶段基于 Task Context、Audience Profile 与 Evidence Pack 生成 Content/Narrative Plan，在可用证据范围内提出方向，先审查后展示。

#### Scenario: 生成多个方向

- **WHEN** Plan 输入齐备且调用规划能力
- **THEN** 系统 SHALL 优先生成两到三个方向，若只有一个合格则只展示一个，无合格方向时说明缺口并请求补充材料

#### Scenario: 计划版本分配

- **WHEN** 用户保存一个计划方向
- **THEN** 系统 SHALL 为该计划分配可追踪的版本号

#### Scenario: 总标题与切入角度

- **WHEN** 中心信息有证据而标题、切入角度或章节含无据主张
- **THEN** 系统 MUST 将该方向排除出可选结果，不得以其他方向的通过结论代替该方向的审查

### Requirement: 计划反馈修订

系统 SHALL 支持用户对计划给出反馈并触发修订，修订后分配新版本并保持旧版本可追溯。任何新 Plan 版本 MUST 使既有 Gate B 确认与 Gate A 结果失效，直到新版本通过证据检查并由用户重新联合确认。

#### Scenario: 反馈触发修订

- **WHEN** 用户对当前计划提交反馈
- **THEN** 系统 SHALL 保留历史版本，审查修订方案，只有通过后才能保存并向用户展示

#### Scenario: 修订使联合确认失效

- **WHEN** Plan 从已确认版本修订为新版本
- **THEN** 系统 SHALL 将 Gate B 标记为失效，并禁止继续使用旧 Gate A 结果

#### Scenario: 重新确认后才可继续

- **WHEN** 用户对新 Plan 版本重新完成 Gate B 联合确认
- **THEN** 系统 SHALL 复用当前版本已绑定的证据检查结果，旧版本的结果仍保持失效
