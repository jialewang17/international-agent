# Design: Formal Evaluation Skill backend wiring (S1-3A)

## 1. 实际 Skill 加载路径与预算

`api/evaluation_skill.py::load_evaluation_skill()` 严格加载以下真实文件（不摘要、不改写）：

1. 通过 `utils.skill_registry.load_required_skills("china_story_evaluation")` 加载已注册的 `skills/china-story-evaluation/SKILL.md`（检查 disabled/error/空/truncated/预算）。
2. `api/rubric_loader.load_rubric()` 加载并校验 `eval/CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1.md`（版本头 + D1–D6 顺序/名称）。
3. `skills/china-story-evaluation/references/` 下 7 个方法/契约文件全文：`rubric-usage.md`、`cross-cultural-review.md`、`genre-checks.md`、`input-contracts.md`、`output-contracts.md`、`revision-feedback.md`、`step-contracts.md`。
4. 合并文本约 37,711 字符（9 个文件，`sha256` 记录），预算 `MAX_EVALUATION_SKILL_CHARS=90000`；任何缺失/为空/不可读/超预算均 `EvaluationSkillError` 失败关闭。

Judge 执行记录保存 `skill_files`、`skill_sha256`、`skill_chars`、`prompt_version`（`chinastory-eval-llm-v1-<sha12>`）。

## 2. Part 1（正式事实/证据门禁）

`api/formal_evaluation_part1.py::evaluate_formal_part1(formal_input, content=..., semantic_judge=..., evidence_pack_items=...)`，只读 S1-2 `FormalEvaluationInput`，不访问 Store、不写 Claim/版本：

- **五层状态分离**：候选证据关联（`candidate_association_status` / `candidate_evidence_ids`）、证据可追溯性（`evidence_traceability_status` + detail）、语义支持（`semantic_support_status` + detail）、原始片段与来源核验（`original_span_status` / `original_source_verification=NOT_VERIFIED`）、人工确认（`human_confirmation=PENDING`）。
- **Claim 分类**：`claim_class=FACTUAL_CLAIM` 或 `NON_FACTUAL_EXPRESSION`。仅 `QUESTION_FORM` 结构标记判为非事实表达（不当作事实错误、不要求证据）；母稿标题没有豁免——仍是事实 Claim，缺候选证据时 `CANDIDATE_ASSOCIATION_PENDING` + `MISSING_EVIDENCE` 阻塞。
- **语义支持可插拔**：`Part1SemanticJudge` 协议；默认 `None` → `NOT_EVALUATED`，不伪造支持。`ModelPart1SemanticJudge` 通过模型工厂+JSON Mode 输出 `verdicts[]`：`SUPPORTED / PARTIAL_SUPPORT / UNSUPPORTED / CONTRADICTED / INSUFFICIENT_EVIDENCE` + `rationale / supported_aspects / unsupported_aspects / contradictions / missing_information / evidence_ids`。判官必须覆盖全部合格 Claim、只能引用该 Claim 的候选证据 ID，出错/遗漏/越界/未知 Claim 即整批 `FAILED` 且清空结果，所有 Claim 保持未评价并阻塞。
- **门禁规则**：事实 Claim 只有同时满足 ① 有可靠候选关联边；② 候选证据全部存在于 canonical pack 且 source 存在；③ 语义判官明确 `SUPPORTED`；④ 对应证据存在有效原始 `EvidenceSpan`（`original_span_status=ORIGINAL_SPAN_AVAILABLE`）时，才 `claim_gate_status=PASSED`。任一不满足即 `BLOCKED` 并给出机器可读 blocking reasons；`original_source_verification` 永远 `NOT_VERIFIED`、`human_confirmation` 永远 `PENDING`。非事实表达不阻塞，但若整篇没有任何事实 Claim 则拒绝空泛 PASS。
- **真实苏绣样本**：pack 3 条证据 `spans=[]` → 所有事实 Claim `ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION`，即使 Mock 语义判官给 `SUPPORTED` 仍阻塞；问句为非事实表达；标题缺失候选证据阻塞；所有 Claim 保留，无伪造 `quote_original`，不改 `Claim.evidence_ids`。

## 3. Part 3 正式 Judge（`ChinaStoryJudge` 具体实现）

`api/evaluation_judge.py::ModelChinaStoryJudge` 实现现有 `judge(content, task_context, rubric)` 协议：

- 模型实例通过注入或 `model.factory.get_text_generation_model()`；调用前 `bind(response_format={"type": "json_object"})`；复用 `extract_formal_answer` / `parse_model_json` 处理字符串/文本内容块/代码围栏/独立 reasoning 字段，复用 `GenerationDiagnosticStore` 记录脱敏诊断（provider/model/profile、prompt_chars、answer_chars、finish_reason、usage、parse_error、diagnostic_id；不记录 Key/提示原文/隐藏推理）。
- System 消息包含指令边界 + `load_evaluation_skill()` 真实 Skill/Rubric/References 全文；User 消息包含可信上下文 JSON、带边界的不可信目标正文、带边界的不可信母稿实际正文（target 必须提供真实文本，缺失直接 `MASTER_CONTENT_MISSING`；`content_sha256` 与传入正文不符 `CONTENT_SHA_MISMATCH`）。Prompt 递归剥离 `user_materials`。
- 结构化输出校验：只允许 `dimensions / priority_issues / revision_suggestions / return_to_part1 / overall_score(null) / limitations`；未知顶层字段、模型自定 `overall_score`/weights、非法/空/截断 JSON、非法 span 结构或越界范围全部 `EvaluationJudgeError`（`JUDGE_OUTPUT_INVALID`）失败关闭。缺失/重复/未知维度、非整数/越界分数、非法 confidence、span 与正文不一致由既有 `evaluation_part3` 校验器与 E03/E05 处理；`DimensionResult.confidence` 兼容 `null`（未校准时不得伪造数值）。
- **总分与权重**：Rubric v2.1 §5.2 明确不默认聚合，`overall_score` 固定 `null`；后端不接受模型给出的总分/权重；不存在新的权重或计算方式。

## 4. 可信上下文与编排

`api/formal_evaluation.py::evaluate_formal_content_version()`：

1. `_prepare_trusted_context`：读取 ContentVersion（sha 必须等于 S1-2 `FormalEvaluationInput.content_sha256`）；target 必须读取 master 版本实际正文/language 并校验 task/pack/plan 一致；从 `StorySessionStore.snapshot` 读取已确认 TaskContext（剥离 `user_materials`，投影 topic/goal=user_requirements/audience/audience_knowledge/genre/platform/language/target_language/format/user_requirements）和已确认 NarrativePlan（version 必须等于 `version.plan_revision`，否则 `PLAN_REVISION_MISMATCH`）。
2. 运行正式 Part 1（可注入语义判官）。
3. Part 1 未通过：调用现有 `evaluate_part3_with_audit(..., judge=None, part1_status=BLOCKED)` 生成 E00 阻塞、E01–E05 `NOT_RUN` 的 StepAudit；结果 `status=RETURN_TO_PART1`、`dimensions=[]`、`scores={}`、`overall_score=null`、`claim_traces` 为 Part 1 结构化 trace，**不调用任何 Judge**。
4. Part 1 通过但可信上下文缺项：自建 `StepAudit(E00 BLOCKED insufficient_context, 其余 NOT_RUN)`，返回 `INSUFFICIENT_CONTEXT`，不调用 Judge。
5. Part 1 通过且上下文完整：`judge=None` 时沿用 Part 3 “无判官不编分” 路径（`INSUFFICIENT_CONTEXT`）；有 judge 时调用 `evaluate_part3_with_audit`。成功返回 `EvaluationResult(part="evaluation")`，合并 Part 1 `claim_traces` 与结果 provenance。
6. 判官调用结束后二次读取目标版本、master 版本和 session plan；发生变更分别以 `CONTENT_CHANGED_DURING_EVALUATION` / `MASTER_CHANGED_DURING_EVALUATION` / `PLAN_CHANGED_DURING_EVALUATION` 拒绝且不写 Store。
7. 失败映射：`EvaluationJudgeError`（`MODEL_UNAVAILABLE` → 503，`MODEL_EXECUTION_FAILED` → 503 `EVALUATION_MODEL_FAILED`，`JUDGE_OUTPUT_INVALID` → 409 `EVALUATION_OUTPUT_INVALID`）；其余 `Part3Error` → 409 `EVALUATION_OUTPUT_INVALID`；错误响应包含受控 `code/reason`、`diagnostic_id`、`step_audit`（失败阶段 E02 FAILED），不返回上游原始异常文本。

正常路径 E00–E05 由既有 `evaluate_part3_with_audit` 生成并校验（含 span 精确匹配、确定性检查），verdict 仅在全部 OK 时为 `COMPLETE`。

## 5. 结果绑定、审计与 HTTP

- `EvaluationResult` 新增可选绑定字段：`plan_revision`、`evidence_pack_id`、`content_sha256`、`master_version_id`（Legacy 保持默认空/None）。
- `EvaluationAuditMetadata` 新增：`plan_revision/evidence_pack_id/content_sha256/master_version_id/model_provider/model_profile/model_calls/diagnostic_id/step_audit_verdict/created_at`；测试替身通过 `judge_execution.is_test_double` 与 `evaluator_type=test_double_judge` 明确标记。
- `EvaluationAuditStore`（`api/evaluation_store.py`）按 `evaluation_id` 保存 sidecar：`part1`、`step_audit`、`judge_execution`（含 `part1_judge` 执行记录与真实 Judge 的 `skill_files/skill_sha256/prompt_version/diagnostic_id/usage`）、`trusted_context`（不含原文与用户资料）。
- `POST /api/evaluations/run`：
  - 请求模型仍 `extra=forbid`，仅接受 `content_version_id/task_id/expected_content_sha256`；客户端不可提交分数/Claim/证据/Part1 状态。
  - 正式版本成功响应：`{ok:true, data, evaluation_input, part1, step_audit, judge_execution, trusted_context}`；`get /api/evaluations/{evaluation_id}` 读回同一 `data` 与 sidecar。
  - 判官提供者 `evaluation_judge_provider` 默认 `default_evaluation_judges()`：只有 `EVALUATION_ENABLE_LIVE=1` 才返回真实的 `ModelPart1SemanticJudge/ModelChinaStoryJudge`；否则 `(None, None)`（离线安全，不发真实调用）。测试/调用方可注入替身。
  - 不修改任何 Gate C / 人工批准 / 发布入口；`ok=true` 仅表示已产生 EvaluationResult；结果 `human_review=PENDING`、`overall_score=None`，永不 `APPROVED`。

## 6. 边界与未完成

- 本轮不调用真实模型/Neo4j、不扩充知识库、不重生成正文、不实现 Revision Loop/Fact Lock/Gate C/发布。
- 真实 API 验收留待 S1-3B（建议启用 `EVALUATION_ENABLE_LIVE=1`，按苏绣正式任务执行一次 `/api/evaluations/run`，预计 1 次 Part1 语义判官调用 + 1 次 Part3 判官调用 = 2 次、上限 3 次，详见报告）。
- 单进程内存 Store/无数据库事务；语义判官的真实质量与校准仍需人工评估。
