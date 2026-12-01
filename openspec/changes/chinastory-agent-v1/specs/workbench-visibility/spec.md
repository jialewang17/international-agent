# Workbench Visibility 规范

## Purpose

定义工作台前端如何把研究过程与可审计性可视化，而非追求漂亮的 AI Chat 页面。前端应展示阶段、检索、证据取舍、Claim 映射、冲突警告、修改差异、评价发现与审批人。

## ADDED Requirements

### Requirement: 创新链可视化

系统 SHALL 在前端按可审计顺序展示：当前阶段、检索到的实体与资料、检索路径、被接受或拒绝的证据、Claim 与 Evidence 的对应、冲突或警告、修改前后差异、评价发现以及最终批准人。

#### Scenario: 展示证据取舍

- **WHEN** 用户查看某次 Ground 结果
- **THEN** 前端 SHALL 展示哪些 Evidence 被接受、哪些被拒绝及其原因

#### Scenario: 展示 Claim 映射

- **WHEN** 内容含可核查 Claim
- **THEN** 前端 SHALL 展示 Claim 与其 Evidence 的对应关系

### Requirement: 阶段状态可视化

系统 SHALL 明确标示当前处于哪个阶段、哪些门禁已通过或未通过，且不得把独立生成成功与正式门禁通过混为一谈。

#### Scenario: 区分独立生成

- **WHEN** 独立生成面板产出草稿
- **THEN** 前端 SHALL 将该结果与六阶段状态栏分开显示，并标明实际执行的步骤

#### Scenario: 演示数据标识

- **WHEN** 展示预置演示数据
- **THEN** 前端 SHALL 标注 DEMO，且不得让其被误读为后端真实门禁结果

### Requirement: LIVE 与未接入区分

系统 SHALL 区分真实外部调用、离线替身、演示预设与未接入功能的可视化标记，使用户不被“看起来完整”的界面误导。

#### Scenario: 未接入功能标记

- **WHEN** 某功能代码存在但不在调用链上
- **THEN** 前端 SHALL 将其标记为未接入，调用时展示明确错误而非空成功
