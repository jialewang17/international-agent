# Design: Formal directed revision closure (S1-4A)

## 1. Trusted Revision Input

`api/revision_input.py::build_formal_revision_input()` 只读 Store，冻结为 `FormalRevisionInput`：

- 基础版本必须是正式 `content_role=target`（S1-4A 明确不做母稿修订，`UNSUPPORTED_CONTENT_ROLE`）。
- 校验 `task_id`、`expected_content_sha256`、EvaluationResult 的 `task_id/content_version_id/content_sha256/plan_revision/evidence_pack_id/rubric_version/master_version_id/overall_score=null/human_review=PENDING`；跨任务、版本错配、过期 SHA、旧 Rubric、Plan 变更均拒绝。
- Evaluation 必须为完整六维 Part 3 结果且 `audit.part1_status=PASS`、`step_audit_verdict=COMPLETE`、`evaluator_type in {judge,test_double_judge}`；`RETURN_TO_PART1`/`INSUFFICIENT_CONTEXT` 等拒绝。
- 从 `EvaluationAuditStore` 读取 sidecar `part1/step_audit/judge_execution/trusted_context`；Part 1 必须为该版本 PASS 且 claim 引用属于该版本正式 Claim 快照。
- 从 `StorySessionStore` 读取任务/Plan 快照，校验 `plan.version == plan_revision == workflow.plan_revision`、Ground 绑定 EvidencePack、已确认 audience/language/platform/genre，且版本语言与确认语言一致；`user_materials` 剥离。
- 通过 `resolve_formal_evaluation_context` 加载 canonical EvidencePack、正式 Claim 快照与关联，不写任何 Store。

## 2. Revision Plan

`api/revision_plan.py::compile_revision_plan()` 合并：
- `dimensions[].problems` / `evidence_spans` / `revision_suggestion` / score；
- `priority_issues`（问题、severity、issue_id、spans）；
- `revision_suggestions`（problem/instruction/preserve）。

所有 `evidence_spans` 均按 Unicode 码点对原稿 `content[start:end] == span.text` 验证，任何错位拒绝 `REVISION_SPAN_MISMATCH`。每个目标输出 `target_id / dimension_id / priority(high|medium|low|unspecified) / problems / instructions / preserve / evidence_spans / source_issue_ids / before_score / suggestion_problem_missing / suggestion_preserve_missing`。建议字段缺失时仅使用对应维度真实 problems/spans 与固定全局 preserve（`verified_facts`、`confirmed_task_context`、`target_language`、`evidence_scope_only`）补全，不编造评价依据。目标按 priority 与稳定维度顺序排序；无任何可执行目标则 `NO_ACTIONABLE_REVISION_TARGETS`。

## 3. Directed revision generation

`tools/revision_gen.py`：
- 使用 `load_transcreation_skills(genre)` 复用严格 Skill 加载（china-story-generation + 体裁卡 + transcreation + always_on），模型经模型工厂/注入 generator，`bind(response_format={"type":"json_object"})` 调用一次。
- Prompt 明确：只按 RevisionPlan 定向修改，不是整篇重生成；读取原稿、实际母稿、canonical EvidencePack、任务/Plan、RevisionPlan 与 Skill 方法正文；评价反馈是建议不是证据；禁止删除既有事实、新增人物/日期/数字/故事/文化习俗、采用评价建议中的无证据文化解释、改变任务/语言目标。
- 输出校验复用 `validate_genre_output` / `validate_evidence_map` / `_language_matches` 与脱敏诊断（`GenerationDiagnosticStore`，`phase=revision_target`、provider/model/profile、prompt_chars、usage、diagnostic_id, 无 key/隐藏推理）。
- 确定性辅助事实守卫：保护原稿数字/日期/引语/非句首专名与缩写（`#hashtags` 等平台表达不当作新专名）；新数字/新专名/新引语必须在可信来源（原稿+母稿+canonical EvidencePack+确认 TaskContext）出现；新词只在评价反馈且属于缺乏证据的文化/仪式类词汇（如 `ancestors/ritual/offerings`）时 `UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED`；合法的非事实互动表达（如 `Curious?`）、平台标签和风格改词允许；明显删除原稿细节且无任何改写替换词时 `FACT_LOSS_OR_DRIFT`；在原事实句子中新增/移除否定极性 `FACT_DRIFTED`；base evidence IDs 必须仍被新 evidence_map 引用；内容未变化 `REVISION_NO_CHANGE`。
- **S1-4B 语义保留检查（同一 Part 1 判官调用）**：不将词是否出现等同事实支持，不按 Claim 数量判断保留。同一次修订后 Part 1 调用附带 `protected_fact_claims`，判官额外输出 `protected_fact_checks`，区分 `FULLY_PRESERVED / PARTIALLY_OMITTED / FACT_DELETED / FACT_DRIFTED / UNCONFIRMED` 并给出 `matched_new_claim_ids` 新旧关联；允许拆句/合并/等义改写；任一非完整保留或缺失/无法确认即 `PROTECTED_FACT_PRESERVATION_FAILED` 阻断 Part 1 与 Part 3，`passed_claim_ids=[]`。
- **S1-4B 一致性/回滚**：修订模型调用后、持久化前与重评价后统一复核原稿/母稿/Plan/EvidencePack/来源 EvaluationResult+AuditStore/Claim 快照；任何不一致特定错误码拒绝。版本/Claim/新评价/审计/记录任一步部分写入失败均逆序回滚本次新增产物，原稿、原评价与审计保持不变。

## 4. New ContentVersion & re-evaluation

`api/formal_revision.py::run_formal_revision()`：
1. 校验 max_iterations（默认 1，硬上限 3；非法仅拒绝）。
2. 每轮构建 Revision Input → Revision Plan → generate revision → fresh `DeterministicClaimExtractor.extract` → 在 `FORMAL_COMMIT_LOCK` 下重新验证基准版本/评价未变 → `ContentVersionStore.create_revision` 创建新 target 版本（显式新 claim_ids，不复用旧 claim_ids/证据映射/事实通过状态；`revision_of_evaluation_id` + `revision_metadata` 记录 revision_id、source/new evaluation id、目标、前后正文与 SHA、diagnostic、执行元数据）。
3. 新 Claim 通过 `put_many_tracked` 保存；持久化异常回滚新版本与新增 Claim。
4. 以 S1-3 `resolve_formal_evaluation_context` + `evaluate_formal_content_version` 重新评价（新 evaluation_id）；结果写入 `EvaluationResultStore` / `EvaluationAuditStore`。若 Part 1 阻断，停止 Part 3，保留新版本与 blocked EvaluationResult；若重评价过程异常，回滚新版本/新 Claim，原版本与原评价保持不变。
5. 生成 comparison：六维 before/after score 与 delta、各目标维度问题数量/状态、事实变化（claim IDs 新增/删除/保留、Part1 状态、evidence ids、是否复用旧结论=false）、`aggregate_score_defined=false`、`approval_or_threshold_defined=false`；不产生总分/权重/通过判断，`human_review=PENDING`。
6. 循环仅在显式 `max_iterations>1` 且新评价仍 `REVISION_RECOMMENDED` 时继续；达到上限停止 `REVISION_MAX_ITERATIONS_REACHED`；Part 1 阻断停止 `REVISION_PART1_BLOCKED`；新评价 clean 停止 `REVISION_COMPLETED`。结果记录保存 `RevisionRecordStore`。

## 5. HTTP & safety

- `POST /api/revisions/run`：仅接受 `content_version_id/evaluation_id/task_id/expected_content_sha256/max_iterations`，`extra=forbid` 拒绝客户端伪造评分/建议/事实状态。默认 `REVISION_ENABLE_LIVE!=1` 时 generator provider 返回 None → 503 `REVISION_GENERATOR_UNAVAILABLE`，不发任何模型调用。重评价复用 `evaluation_judge_provider`（默认仍是 `EVALUATION_ENABLE_LIVE=1` 才真实）。
- `GET /api/revisions/{revision_id}` 读修订记录 sidecar。
- 不改 Gate C/human approval/publish/Fact Lock/Skill/Rubric 方法正文。

## S1-4B-FIX 工程对齐

- 受保护事实必须先通过四层（ClaimStore / ClaimAssociation / EvaluationResult.claim_traces / Part 1 audit）ID 与语义枚举映射校验；空集、少项、重复、文本/状态/证据归属不一致均拒绝进入修订。修订后的 `FULLY_PRESERVED` 每个匹配 ID 必须是新版本内 SUPPORTED、有原始 span、无自身阻断项的事实；纯互动问句不可作为匹配。
- `RevisionPlan` 保留历史 `plan_id`，新增 `execution_snapshot_sha256` 覆盖原版本、来源评价、保护事实、受信证据绑定与可执行目标。
- 原始评价/审计保持可追溯；修订模型只接收 `build_execution_view()` 生成的受限动作模板与原始证据摘录，不接收 `plan.to_dict()` 或评价自由文本。无证据绑定动作时拒绝调用模型。
- `RevisionSuggestion` 兼容旧四字段和可选扩展字段；`location` 按当前稿件 Unicode 码点校验，`requires_fact_recheck=false` 不跳过复核，`limitations` 与建议来源进入审计。
- 新增事实只由 EvidencePack 原始 span 授权；URL、来源标题、ID、任务参数、元数据、未核实摘要不授权。数字/日期/百分比按完整单元检查，正文与附加展示文案均纳入核验。
- Part 3 只读最小证据上下文（当前通过事实 + ID + 原文摘录），标记缺失/截断；Part 2 显式 `NOT_CONNECTED`。常规评价与修订复评复用后端运行时校验，不直接用 v6.1 离线 Schema 拦截旧对象。
- 修订失败记录包含阶段、plan_id、诊断/模型/调用统计、System/User 消息 SHA-256/长度/版本；失败记录不可写时显式报错，GET 不伪造成功。
