# Proposal: Formal Evaluation Skill backend wiring (S1-3A)

## Why

S1-2 已能可信地组装正式评价输入（正式版本、master/target 关联、Claim 快照、canonical EvidencePack、候选证据关联与原始片段状态），但评价链路仍停留在占位状态：正式版本在 Part 1 全部显示为 `unbound`，`/api/evaluations/run` 对正式版本固定传 `judge=None`，没有真实的 `ChinaStoryJudge` 实现，也没有机器学习评价所需的 StepAudit、模型执行记录与输出校验。S1-3A 的目标是完成正式 Evaluation Skill 的后端接入，为后续真实模型 API 验收准备好可调用、可测试、失败关闭的评价链路。

## What Changes

- 新增 `api/evaluation_skill.py`：严格加载已注册的 `china_story_evaluation` Skill、Rubric v2.1 与参考方法全文，缺失/空文件/超预算失败关闭。
- 新增 `api/evaluation_judge.py`：实现 `ModelPart1SemanticJudge` 与 `ModelChinaStoryJudge`（实现现有 `ChinaStoryJudge` 接口），复用模型工厂、JSON Mode、正式答案提取/JSON 分类及脱敏诊断。
- 新增 `api/formal_evaluation_part1.py`：消费 S1-2 `FormalEvaluationInput`，区分事实性主张/非事实表达、候选关联/可追溯性/语义支持/原始片段/人工确认；不修改 Claim 快照，候选关联不自动变为已核实事实。
- 新增 `api/formal_evaluation.py`：串联正式 Part 1 门禁与现有 Part 3 适配器；从可信 Store 读取 TaskContext、已确认 NarrativePlan、母稿实际正文与 Part 1 摘要；Part 1 未通过或上下文不足时绝不调用 Part 3 Judge。
- 扩展 `EvaluationResult`/`EvaluationAuditMetadata` 的可选 provenance 字段与 `DimensionResult.confidence: Optional[float]`（兼容旧值）；新增 `EvaluationAuditStore` sidecar 保存 `part1`、`step_audit`、`judge_execution`、`trusted_context`。
- `/api/evaluations/run` 正式分支返回完整结果 + `evaluation_input`/`part1`/`step_audit`/`judge_execution`/`trusted_context`，`GET /api/evaluations/{id}` 可读回 sidecar；模型 Judge 必须显式启用（`EVALUATION_ENABLE_LIVE=1`）或注入依赖，离线默认不发起真实调用。
- 不修改 Rubric/Skill 方法正文、评价原则、既有 Part 1 Legacy 硬门禁、Revision Loop、Fact Lock、Gate C 或前端；不进行真实模型调用。

## Capabilities

### Modified Capabilities

- `china-story-evaluation`：新增正式 Part 1 门禁契约、正式 Evaluation Judge 与评价 HTTP/审计契约。

## Impact

- 新增：`api/evaluation_skill.py`、`api/evaluation_judge.py`、`api/formal_evaluation_part1.py`、`api/formal_evaluation.py`、`tests/test_formal_evaluation_skill.py`、本 Change。
- 修改：`api/evaluation_part3.py`（可选 confidence、`JudgeOutput.execution_metadata`）、`api/schemas.py`（可选 provenance 字段）、`api/evaluation_store.py`（`EvaluationAuditStore`）、`api/main.py`（正式评价接入与错误映射）、`scripts/run_offline_tests.py`（额外清空 `EVALUATION_ENABLE_LIVE`）、`tests/test_formal_claim_association.py`（S1-2 正式评价断言更新到 S1-3A 结构化状态）。
- 仍为单进程内存 Store；无真实模型调用、无 Neo4j 调用、无数据库持久化；真实 API 验收留待下一阶段。
