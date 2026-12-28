# Proposal: Wire Formal Create

## Why

正式 Story Task 当前停留在 Plan + Gate B，生成请求明确返回 `GENERATION_NOT_WIRED`。在接入真实生成前，需要一个只读取可信服务端状态、版本与证据绑定的上下文服务，避免后续生成实现绕过 Gate A/Gate B、复用过期 Plan 证据或使用客户端伪造的上下文。

## What Changes

- 本 Change 的完整目标是正式 Create 接线：消费已确认 NarrativePlan 与 canonical EvidencePack，写入 ContentVersion 并保留 Claim 快照。
- **本轮 S1-1A 仅实施可信上下文读取与版本绑定**：新增 `CreateContext` 与 `prepare_create_context()`，在 `WorkflowState` 中记录 Gate B 判定对应的 `evidence_checked_pack_id`，并提供只读快照。
- 不解除 `GENERATION_NOT_WIRED`，不调用模型，不生成文案，不写 ContentVersion/Claim，不修改前端、Evaluation、Legacy 生成或知识库。

## Capabilities

### Modified Capabilities

- `content-creation`：增加正式 Create 前必须读取可信上下文并校验版本/证据绑定的要求。

## Impact

- 允许修改：`api/create_service.py`（新增）、`api/workflow.py`、`api/story_session.py`、`tests/test_create_context.py`（新增）、本 Change。
- 不改变 Gate 语义、`SUFFICIENT` 含义或 P0/P1 开发优先级。
- 后续 S1-1B+ 仍需在独立任务中完成生成执行、并发预约、安全写入和版本二次校验。
