# ChinaStory Evaluation 规范（正式 Evaluation Skill 后端接入）

## Purpose

定义正式 ContentVersion 的 Part 1 事实/证据门禁如何消费 S1-2 可信 `FormalEvaluationInput`，Part 3 的正式 `ChinaStoryJudge` 如何加载真实 Evaluation Skill/Rubric 并以结构化 JSON 输出，以及评价结果在 HTTP/Store 中的绑定、StepAudit 与失败关闭要求。不改变 Rubric v2.1 的维度、评分口径、Pass 阈值或人工/ Gate C 权限。

## ADDED Requirements

### Requirement: 正式 Part 1 事实与证据门禁

系统 SHALL 使用 S1-2 可信 `FormalEvaluationInput`（正式 Claim 快照、候选 `evidence_map` 关联边、canonical EvidencePack 来源与原始片段状态）执行正式 Part 1，并区分候选证据关联、证据可追溯性、语义支持、原始来源核验与人工确认五个独立维度。系统 MUST NOT 将候选 Evidence Map 直接转为已核实事实绑定，MUST NOT 修改不可变 Claim 快照或 `Claim.evidence_ids`，且 MUST NOT 为了运行 Part 3 跳过或降低原有 Part 1 硬门禁。

#### Scenario: 事实性主张与非事实表达区分

- **WHEN** 正式 Claim 被评估
- **THEN** 非问句 Claim SHALL 按事实性主张处理（包括母稿标题，不得豁免）；`QUESTION_FORM` 问句 SHALL 记为非事实表达且不自动认定为事实错误、不要求证据

#### Scenario: 证据支持与部分/不支持/矛盾/缺证

- **WHEN** 语义判官对事实性 Claim 给出结构化结果
- **THEN** 系统 SHALL 保留 `SUPPORTED / PARTIAL_SUPPORT / UNSUPPORTED / CONTRADICTED / INSUFFICIENT_EVIDENCE` 以及 `supported_aspects / unsupported_aspects / contradictions / missing_information`；只有全部事实 Claim 为 `SUPPORTED` 才可通过门禁

#### Scenario: 原始片段缺失保留待核验

- **WHEN** canonical 证据缺少有效原始 `EvidenceSpan`（真实苏绣样本 `spans=[]`）
- **THEN** 对应 Claim MUST 以 `ORIGINAL_SPAN_MISSING_PENDING_VERIFICATION` 保持待核验并阻塞 Part 1；不得用 `statement` 伪造原文，`original_source_verification` 保持 `NOT_VERIFIED`、`human_confirmation` 保持 `PENDING`；即使语义判官给出 `SUPPORTED` 也不得自动通过

#### Scenario: 语义判官失败关闭

- **WHEN** 语义判官未配置、调用失败、遗漏 Claim、返回未知 Claim 或引用不属于该 Claim 候选集的 evidence_id
- **THEN** 系统 SHALL 将该判官调用视为失败/未评价，清空部分结果并使相关 Claim 阻塞，不得伪造支持或默认通过

### Requirement: 正式 Evaluation Judge 与真实 Skill 加载

系统 SHALL 提供实现现有 `ChinaStoryJudge` 接口的具体正式 Judge，通过现有模型工厂调用模型，并在调用 Prompt 前通过现有 Skill Registry 严格加载真实 `china_story_evaluation` Skill、Rubric v2.1 与参考方法全文。Skill/Rubric 缺失、为空、未注册、被禁用、截断或超预算 MUST 失败关闭。模型调用 MUST 使用 JSON Object 模式并复用脱敏诊断记录，不得记录 API Key、提示原文或隐藏推理。

#### Scenario: 可信输入进入 Judge

- **WHEN** 正式 Part 3 Judge 构造输入
- **THEN** 模型输入 SHALL 来自服务端可信 Store，包含实际目标正文、内容版本与语言、task_context（topic/goal/受众/平台/语言/体裁/格式）、已确认 NarrativePlan、canonical 证据/Part 1 摘要以及 target 对应的母稿**实际正文**（不得只传 `master_ref`）；`user_materials` MUST 被排除；被评价正文/母稿须标记为不可信数据并隔离 Prompt 注入指令

#### Scenario: 结构化输出校验与总分边界

- **WHEN** 模型返回评价 JSON
- **THEN** 系统 SHALL 拒绝非法/截断 JSON、缺失/重复/未知维度、非整数或越界分数、非法 confidence/span、未知顶层字段以及任何非 null 的模型自定 `overall_score` 或权重；评分必须是六维唯一 1–5 整数；`overall_score` 由后端按 Rubric v2.1 §5.2 固定为 `null`；不得默认填分或静默通过

#### Scenario: 模型失败与脱敏

- **WHEN** 模型调用失败或返回不可解析输出
- **THEN** 系统 SHALL 以受控错误码（模型不可用/执行失败/输出非法）失败关闭，返回脱敏原因与 `diagnostic_id`，不泄露上游原始异常文本，不保存虚假评价结果

### Requirement: 正式评价 HTTP 接口、结果绑定与 StepAudit

`POST /api/evaluations/run` SHALL 对正式版本执行正式评价链路，结果通过 `EvaluationResultStore` 保存并可由 `GET /api/evaluations/{evaluation_id}` 读回；响应与存库结果 SHALL 绑定 task_id、content_version_id、plan_revision、evidence_pack_id、content_sha256、master_version_id、Rubric 版本及模型执行记录。系统 SHALL 记录 E00–E05 StepAudit（已执行/阻塞/失败/未执行）并作为 sidecar 保存；`ok=true` 仅表示产生结果，不代表评价通过、Gate C 或批准。

#### Scenario: Part 1 阻塞或上下文不足不调用 Part 3 Judge

- **WHEN** 正式 Part 1 未通过或可信上下文（TaskContext/NarrativePlan/母稿正文）不足
- **THEN** 系统 SHALL 返回结构化 `RETURN_TO_PART1` 或 `INSUFFICIENT_CONTEXT` 结果，`dimensions=[]`、`scores={}`、`overall_score=null`、`human_review=PENDING`，StepAudit 的 E00 为 BLOCKED 且后续未执行步骤为 NOT_RUN；MUST NOT 调用 Part 3 Judge

#### Scenario: 合规夹具进入 Part 3 产生完整结果

- **WHEN** Part 1 通过（真实原始 span 可用、语义支持 SUPPORTED）且注入的 Judge 返回合法六维输出
- **THEN** 系统 SHALL 产生包含六维 `dimensions`、`scores`、`priority_issues`、`revision_suggestions`、Part 1 `claim_traces` 的完整 `EvaluationResult`，StepAudit E00–E05 为 COMPLETE；测试替身（Mock Judge）MUST 以 `is_test_double` / `evaluator_type=test_double_judge` 明确标识，不得当作真实模型评价

#### Scenario: 评价期间版本/计划变化

- **WHEN** 模型调用期间目标正文、母稿正文或 NarrativePlan 发生变化
- **THEN** 系统 SHALL 分别以 `CONTENT_CHANGED_DURING_EVALUATION` / `MASTER_CHANGED_DURING_EVALUATION` / `PLAN_CHANGED_DURING_EVALUATION` 拒绝旧结果，不写入 `EvaluationResultStore`

#### Scenario: 客户端伪造与 Legacy 兼容

- **WHEN** 客户端在 `/api/evaluations/run` 传入评分、Claim、EvidencePack 或 Part 1 状态，或对 Legacy 版本调用评价接口
- **THEN** 超出请求契约的字段 SHALL 返回 422 且不产生评价/模型调用；Legacy 版本 SHALL 保持原有 Part 1 行为与响应，不强制返回正式 `evaluation_input`/`part1`/`step_audit`
