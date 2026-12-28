# Tasks: Formal Evaluation Skill backend wiring (S1-3A)

## 1. Baseline & rules

- [x] 1.1 核对 `HEAD 059c99cf` / tree `42a97aaf`、现有 `formal-claim-association` 与 `wire-formal-create` Change；保留 S1-1/S1-2 已验收实现
- [x] 1.2 完整阅读 Evaluation Skill（SKILL.md + 7 references）、Rubric v2.1、Step Contract E00–E05、模型配置、既有 Evaluation/Part 1/Part 3/Schema/Store 与 OpenSpec 规范
- [x] 1.3 复用 `ChinaStoryJudge`、`evaluate_part3_with_audit`、模型工厂、JSON Mode、诊断 Store、`EvaluationResultStore`，不另建并行评价体系

## 2. Formal Part 1

- [x] 2.1 新增 `api/formal_evaluation_part1.py`，只读消费 S1-2 `FormalEvaluationInput`
- [x] 2.2 区分事实性主张 / 非事实表达（问句）/ 待核验；标题仍按事实 Claim 检查，问句不当作事实错误
- [x] 2.3 五层状态分离：候选关联、可追溯性、语义支持、原始片段/来源核验（恒 NOT_VERIFIED）、人工确认（恒 PENDING）
- [x] 2.4 结构化语义结果：supported_aspects / unsupported_aspects / contradictions / missing_information；默认不伪造支持
- [x] 2.5 门禁要求候选关联 + 可追溯 + 语义 SUPPORTED + 原始 EvidenceSpan 可用；真实苏绣 `spans=[]` 保持 pending/blocked；不改 ClaimStore/Claim.evidence_ids
- [x] 2.6 语义判官异常/遗漏/未知 Claim/越界 evidence 即整批 FAILED 且不泄露部分通过

## 3. Formal Judge & Skill loading

- [x] 3.1 新增 `api/evaluation_skill.py` 严格加载 `china_story_evaluation` Skill + Rubric v2.1 + 7 个 references；缺失/空/超预算失败关闭
- [x] 3.2 新增 `api/evaluation_judge.py::ModelPart1SemanticJudge`，JSON Mode + 脱敏诊断
- [x] 3.3 新增 `api/evaluation_judge.py::ModelChinaStoryJudge` 实现 `ChinaStoryJudge`，Prompt 注入真实 Skill/Rubric/References、可信任务/受众/平台/语言/体裁/Plan、目标正文与母稿实际正文、Part 1 摘要；剥离 `user_materials`
- [x] 3.4 结构化输出校验：非法/截断 JSON、未知顶层字段、模型自定总分/权重、空/缺维度、未知维度、越界分数、非法 confidence/span 均失败关闭；后端保持 `overall_score=null`（Rubric §5.2）
- [x] 3.5 模型执行失败脱敏（不泄露上游异常文本），记录 diagnostic_id/usage/provider/model/skill 哈希

## 4. Orchestration, Stores & HTTP

- [x] 4.1 新增 `api/formal_evaluation.py`：可信上下文（ContentVersion sha、Session TaskContext、已确认 NarrativePlan version、target 的真实 master 文本）+ Part 1 门禁 + Part 3 调用 + 事后版本/母稿/Plan 变更检测
- [x] 4.2 Part 1 未通过或上下文不足时绝不调用 Part 3 Judge；E00 阻塞、其余 NOT_RUN；无虚假分数
- [x] 4.3 `EvaluationResult`/`EvaluationAuditMetadata` 增可选 provenance 字段；`DimensionResult.confidence` 兼容 null
- [x] 4.4 `EvaluationAuditStore` 按 evaluation_id 保存 part1 / step_audit / judge_execution / trusted_context；GET 可读回
- [x] 4.5 `/api/evaluations/run` 正式分支返回完整契约；`extra=forbid` 防伪造；失败映射 409/503 含 step_audit/diagnostic_id；不触发 Gate C/批准
- [x] 4.6 正式 Judge 默认仅在 `EVALUATION_ENABLE_LIVE=1` 启用；`run_offline_tests.py` 额外清空该开关；Legacy 行为保持不变

## 5. Verification & delivery

- [x] 5.1 新增 `tests/test_formal_evaluation_skill.py` 44 项测试（真实苏绣回放、合规夹具、Mock Judge 标识、证据支持/部分支持/不支持/矛盾/缺证、非事实表达、标题、跨语言漂移、JSON/维度/分值/未知维度异常、模型失败脱敏、版本/母稿/Plan 变更、门禁阻塞、HTTP/GET、伪造字段、真实 Judge 类+FakeModel 端到端、AuditStore）
- [x] 5.2 定向测试通过（420 passed）
- [x] 5.3 全量离线回归通过（1136 passed）；真实模型调用 0；Neo4j 调用 0
- [x] 5.4 OpenSpec Change `formal-evaluation-skill` 与 specs `--strict` 校验通过；`git diff --check` 通过
- [x] 5.5 交付 S1-3A_REPORT.md / S1-3A_REVIEW.zip / .sha256 与离线测试样本
- [ ] 5.6 S1-3B：真实模型 API 验收（`EVALUATION_ENABLE_LIVE=1`；预计 2 次调用）与人工成稿核验
