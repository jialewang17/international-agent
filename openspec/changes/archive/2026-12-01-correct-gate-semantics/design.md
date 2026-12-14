# Design: Gate 与评价语义校正

## Context

校正依据是已验收的实现与架构，而不是重新设计：

- `api/story_session.py::confirm()` 要求 `session.plan` 已存在，并在 Plan 保存后写入 Gate A；
- `save_plan()` 与 `feedback_text()` 都会把 `joint_confirmed` 置为 `False`；
- `api/story_router.py` 的 `enter_create` 与 `api/gate_b_service.py` 都会复核 `confirmed_plan_revision == plan_revision`；
- Gate B 在 Gate A 后自动运行，写入时复核 Plan revision 与 EvidencePack id；
- `api/gate_c.py` 校验的审核记录精确绑定 task、content version、evaluation；
- `api/human_review.py` 的 `HumanReviewStore` 是进程内字典，服务重启即丢失；
- `docs/IMPLEMENTATION_STATUS.md` 明确 Create/Part 2/Part 3 judge/持久化未接线。

## Goals / Non-Goals

**Goals**

- 让规范与代码、架构、实现状态的门禁顺序和绑定关系一致。
- 明确 Gate B `SUFFICIENT` 的语义边界，避免被读成事实核验或发布批准。
- 明确 Gate C 的三元绑定，以及“进程内记录 ≠ 数据库持久化”。
- 固定 Evaluation 的 P0/P1 范围：P0 = Part 1 + Part 3 基础，Part 2 = P1。

**Non-Goals**

- 不修改代码、API、前端或 Store 实现。
- 不新增持久化、鉴权、真实 Part 2/3 judge 或 Revision Loop。
- 不调整 Gate 阈值、Rubric 权重或实验参数（继续 TBD）。
- 不重写已归档的 `chinastory-agent-v1` 历史 delta。

## Decisions

### 决策 1：Gate A 保持在 Plan 之后

规范改为：Define 只产出 TaskContext；Plan 至少保存一个版本后才执行 Gate A。理由：`confirm()` 明确要求 `session.plan` 存在，且 `JointConfirmation` 包含 genre/audience/language 等 Plan 决策。备选“Define 后 Gate A”与代码不符，放弃。

### 决策 2：Plan 修订同时使 Gate A 与 Gate B 失效

`save_plan()` 清空 `joint_confirmed`；Gate B 写入时要求 `confirmed_plan_revision == plan_revision`。规范明确旧 Gate B 结果不得沿用。备选“只失效 Gate A”会留下可复用的旧证据结论，放弃。

### 决策 3：Gate B 无有效判定不得默认通过

Gate B 必须绑定 revision 与 evidence pack；评估器不可用或检查期间发生变化时，保持 NOT_EVALUATED/失败并阻断 Create。理由：`gate_b_service` 在 409/503 时不写入 `evidence_status`，前端不得把缺失当通过。

### 决策 4：SUFFICIENT 只描述“计划被证据陈述支持”

代码注释明确 `SUFFICIENT` 指 Plan 的中心信息与 section 被 evidence statements 支持；它不是原始事实核验。规范增加边界 requirement，避免答辩/文档过度宣称。

### 决策 5：Gate C 用服务端三元记录，不声称数据库持久化

Gate C 只接受服务端 `HumanReviewStore` 的 ACCEPT，记录绑定 `(task_id, content_version_id, evaluation_id)`。当前 Store 是进程内实现，规范明确“重启丢失、需重新审核”，把数据库持久化留作未来工程。

### 决策 6：Evaluation 优先级不变

P0 只要求 Part 1 + Part 3 基础；Part 2 保持 P1。完整目标仍写 Part 1/2/3，但增加 P0 Scope 与 NOT_CONNECTED 场景，防止把目标写成已实现。

## Risks / Trade-offs

- **规范与实现继续漂移**：以 `IMPLEMENTATION_STATUS` 为当前状态锚点，代码接线变化时再建新 change。
- **Gate C 表述过于严格**：当前没有 HTTP 审核入口，规范明确“缺入口 = 已知缺口”，不伪造可批准路径。
- **P0/P1 被误读**：在 Requirement 和 Scenario 同时写明，评审时以 P0 范围为准。

## Migration Plan

1. 建立 `correct-gate-semantics` change，包含 5 个 capability delta。
2. `openspec validate correct-gate-semantics` 通过后归档，更新主 specs。
3. 保留旧 `chinastory-agent-v1` 归档不变；本 change 作为第二次归档记录。
4. 更新 `docs/SPEC_MIGRATION_MAP.md` 的 Gate 语义索引和入口描述；不改 PRD/架构原文。
