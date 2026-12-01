# Proposal: 为 ChinaStory Agent 建立 v1 规范基线

## Why

ChinaStory Agent 由 AnyClaw 框架领域化改造而来，当前处于 S0-5 阶段性工程原型：六阶段工作流、三道 Gate、Claim–Evidence–Source、分层评价等已实现并通过 913 项离线测试，但 Create 正式生成、真实知识图谱接入 Ground、Evaluation Part 2/3 与 Revision Loop 仍未接线。项目缺少一份与代码同步、可审查、可验收的行为规范，导致实现边界容易被误读为“SPEC v2.1 已端到端完整运行”，也难以支撑后续多人协作与验收。需要用 OpenSpec 把 v2.1 总规范拆解为可维护的 capability 规范基线。

## What Changes

- 新增 13 个 capability 行为规范，覆盖六阶段主流程、证据基础、冲突检测、人工门禁、规划、生成、Fact Lock、评价、图谱、审批、可视化、评论辅助与研究验证。
- 每条规范以 Requirement + Scenario 描述可验收行为，并显式标注“已接入 / 独立模块 / 未接线”的边界，避免过度宣称。
- 以 PRD 与 v2.1 总规范为内容来源，不新增未经原文支持的行为。
- 本次为文档规范化变更，不改变现有代码行为。

## Capabilities

### New Capabilities

- `story-workflow`：Story Task 六阶段状态机与计划版本一致性
- `evidence-grounding`：Ground 阶段证据包与 Claim–Evidence–Source 映射
- `evidence-conflict`：证据冲突检测与人工裁决
- `human-gates`：Gate A/B/C 与风险分级策略
- `cross-cultural-planning`：Plan 阶段叙事规划与受众建模
- `content-creation`：Content Master 与 Transcreation，含 Legacy 边界
- `fact-lock-revision`：Fact Lock 与改稿事实稳定
- `china-story-evaluation`：分层评价 Part 1/2/3 与人工复核
- `knowledge-graph`：知识图谱 Schema、Graph RAG 定位与资料库边界
- `human-approval`：审批状态流转与批准记录
- `workbench-visibility`：工作台可视化与审计链
- `comment-assistance`：评论理解与基于证据的回复
- `research-validation`：访谈发现与对照实验验证方法

### Modified Capabilities

无。本次为首次建立规范基线。

## Impact

- 新增 `openspec/specs/` 下 13 个 capability 规范文件及其配置。
- 影响后续开发流程：功能变更需先经 proposal → specs → design → tasks 评审再动代码。
- 引用 docs/IMPLEMENTATION_STATUS.md 作为实现状态权威来源，不修改任何业务代码或 API。
