# Proposal: 校正 Gate A/B/C 与评价范围的规范语义

## Why

已归档的 v1 capability 规范中有几处与已验收的工作流和实现不一致：

- `human-gates` 把 Gate A 写在 Define 之后，并称“确认后可进入 Ground”，会让读者以为 Gate A 在 Ground/Plan 之前；
- 代码与架构实际是：Define 只完成 TaskContext，Plan 保存后才允许 `confirm()` 联合确认，Plan 修订会使确认失效；
- Gate B 的 `SUFFICIENT` 被写得接近“事实已核验”，且未明确“无有效可信结果不得默认通过”；
- Gate C 写成“已持久化的人工批准记录”，但当前 `HumanReviewStore` 是进程内 Store，不是数据库持久化；
- Evaluation 的 P0/P1 范围未写清，容易被误读为 Part 1/2/3 全部已接入。

这些是规范表述问题，不是代码缺陷。需要一个小型校正 Change 记录差异与理由，不能静默改写已归档的原始 delta。

## What Changes

- `human-gates`：Gate A 移到 Plan 之后；Gate B 自动执行、绑定 revision + evidence pack、无有效判定不得默认通过；`SUFFICIENT` 不等于原始事实核验；Gate C 要求 task/content_version/evaluation 精确三元绑定，并区分进程内记录与未来数据库持久化。
- `story-workflow`：Define 只完成 TaskContext，不执行 Gate A；Plan 新版本使 Gate A 与旧 Gate B 结果失效。
- `cross-cultural-planning`：Plan 修订产生新版本时使 Gate A/Gate B 失效，需重新确认。
- `human-approval`：批准记录必须由服务端写入并绑定三元组；当前为进程内 Store，不声称数据库持久化。
- `china-story-evaluation`：完整目标仍是 Part 1/2/3；P0 只要求 Part 1 + Part 3 基础评价，Part 2 保持 P1。

## Capabilities

### Modified Capabilities

- `human-gates`
- `story-workflow`
- `cross-cultural-planning`
- `human-approval`
- `china-story-evaluation`

## Impact

- 只修改行为规范文本，不修改代码、API、前端、Skills 或数据。
- 旧 change `chinastory-agent-v1` 及其归档原文保持不变；本 change 作为后续校正记录单独归档。
- 不改变 P0/P1 开发优先级，不新增功能。
- 需要同步核对 `docs/SPEC_MIGRATION_MAP.md` 与规范入口描述，避免继续使用“Define 阶段 Gate A”“已持久化”等旧表述。
