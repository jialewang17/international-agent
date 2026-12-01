# Human Approval 规范

## Purpose

定义 Approve 阶段的内容状态流转与批准记录要求，确保最终对外版本由人承担全部责任，并把批准过程纳入可审计链。

## ADDED Requirements

### Requirement: 审批状态流转

系统 SHALL 将内容状态至少区分为 Draft、Evidence Checked、Revising、Review、Approved，且只允许沿既定状态迁移。

#### Scenario: 进入审核态

- **WHEN** 内容完成证据检查与修订
- **THEN** 系统 SHALL 将状态推进到 Review，等待人工审核

#### Scenario: 不得自动批准

- **WHEN** 内容处于 READY_FOR_HUMAN_REVIEW 或 Review
- **THEN** 系统 SHALL 不将其等同于公开发布，且不得自动置为 Approved

### Requirement: 批准记录完整性

系统 SHALL 在批准时记录 content_version、批准人、批准时间、使用的 evidence、评价结果、修改记录与未解决警告。

#### Scenario: 记录完整批准信息

- **WHEN** 人工批准一个版本
- **THEN** 系统 SHALL 写入版本、批准人、时间、证据、评价结果、修改记录与未解决警告

#### Scenario: 缺少人工录入入口

- **WHEN** 系统未提供创建人工审核记录的入口
- **THEN** 系统 SHALL 将其标记为已知缺口，而非允许客户端自证批准

### Requirement: 批准与内容版本绑定

系统 SHALL 将批准记录绑定到具体的内容版本，且批准只对该版本有效。

#### Scenario: 版本变更后批准失效

- **WHEN** 已批准版本之后产生了新的内容版本
- **THEN** 系统 SHALL 不将旧批准视为对新版本有效
