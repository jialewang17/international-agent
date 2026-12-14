# Human Approval 规范

## Purpose

定义 Approve 阶段的内容状态流转与批准记录要求，确保最终对外版本由人承担全部责任，并把批准过程纳入可审计链。

## Requirements

### Requirement: 审批状态流转

系统 SHALL 将内容状态至少区分为 Draft、Evidence Checked、Revising、Review、Approved，且只允许沿既定状态迁移。

#### Scenario: 进入审核态

- **WHEN** 内容完成证据检查与修订
- **THEN** 系统 SHALL 将状态推进到 Review，等待人工审核

#### Scenario: 不得自动批准

- **WHEN** 内容处于 READY_FOR_HUMAN_REVIEW 或 Review
- **THEN** 系统 SHALL 不将其等同于公开发布，且不得自动置为 Approved

### Requirement: 批准记录完整性

系统 SHALL 在批准时记录 `task_id`、`content_version_id`、`evaluation_id`、审核决定、批准人、批准时间、使用的 evidence、评价结果、修改记录与未解决警告。记录 MUST 由服务端写入；客户端不得自行提交或自证批准记录。

#### Scenario: 记录完整批准信息

- **WHEN** 人工对某个内容版本提交 ACCEPT
- **THEN** 系统 SHALL 写入 task、content version、evaluation、审核人、时间、证据、评价、修改记录与未解决警告

#### Scenario: 缺少人工录入入口

- **WHEN** 系统未提供创建人工审核记录的入口
- **THEN** 系统 SHALL 将其标记为已知缺口，而非允许客户端自证批准

### Requirement: 批准与内容版本绑定

系统 SHALL 将批准记录精确绑定到 `(task_id, content_version_id, evaluation_id)` 三元组，且批准只对该组合有效。内容版本或评价发生变化后，旧批准 MUST 失效。

#### Scenario: 版本变更后批准失效

- **WHEN** 已批准版本之后产生了新的内容版本或新的评价
- **THEN** 系统 SHALL 不将旧批准视为对新版本或新评价有效

#### Scenario: 三元组任一不匹配

- **WHEN** 审核记录的任务、内容版本或评价与目标不一致
- **THEN** 系统 SHALL 拒绝批准，不得以其他版本的记录替代

### Requirement: 服务端记录与持久化边界

当前人工审核记录 SHALL 被视为服务端进程内 Store 中的记录，可用于同进程内的 Gate C 校验；它 MUST NOT 被表述为已经具备数据库持久化。服务重启导致记录丢失时，系统 SHALL 要求重新审核，不得恢复或伪造旧批准。

#### Scenario: 重启后记录丢失

- **WHEN** 服务重启且人工审核记录仅存在于进程内 Store
- **THEN** 系统 SHALL 如实说明记录已丢失、Gate C 无法继续，并要求重新审核

#### Scenario: 未来持久化不属于当前能力

- **WHEN** 文档或界面描述审核记录
- **THEN** 系统 SHALL 区分“当前进程内记录”与“未来数据库持久化”，不得声称后者已经实现
