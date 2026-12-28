# Design: Wire Formal Create (S1-1A scope)

## Context

S1-1A 设计时的基线，S1-4C 的入口变化见文末。

- `StorySessionStore.confirm()` 只在 Plan 保存后执行，并要求用户显式确认 audience/genre/language；
- `WorkflowStateMachine.mark_plan_updated()` 清除 Gate A/Gate B、清空 `joint_confirmed` 与 `evidence_checked_revision`；
- `gate_b_service.run_gate_b_check()` 是唯一可信 Gate B 写入路径，传入 revision 与 evidence_pack_id；
- `EvidencePackStore` 是 canonical 证据包存储，缺失时 fail closed；
- 正式生成入口仍返回 `409 GENERATION_NOT_WIRED`，Legacy `/api/posts/generate` 与 C00–C06 保持不变。

## Goals / Non-Goals

**Goals**

- 在 `WorkflowState` 中记录 Gate A 判定所绑定的 EvidencePack id。
- 使只有明确提供 revision + pack id 的可信写入才能产生正式 Create 可用的绑定。
- 提供只读、隔离、fail-closed 的 `CreateContext`。
- 保留所有现有守卫，不复制或放宽工作流判断。

**Non-Goals**

- 不调用模型、不检索知识、不生成内容。
- 不创建 ContentVersion、不写 Claim。
- 不推进工作流阶段、不修改任务参数。
- 不修改前端、Evaluation、Revision、Skills、Neo4j、Legacy 生成。
- 不归档本 Change；后续任务仍未完成。

## Decisions

### 决策 1：绑定字段属于 WorkflowState

`evidence_checked_pack_id` 与既有 `evidence_checked_revision` 并列，随 Plan 更新与新的证据判定失效，跟 WorkflowState 的生命周期一致，不放进 StorySession 另建状态树。

### 决策 2：set_evidence_status 先清除旧绑定

每次新的证据判定都会清空 `evidence_checked_pack_id`；只有 `record_trusted_evidence_check` 在可信调用方显式提供 `expected_plan_revision` 与 `expected_evidence_pack_id` 并通过全部守卫后，才重新写入。历史位置参数调用仍可运行，但不能产生正式 Create 上下文。

### 决策 3：CreateContext 是快照，不是可变句柄

使用 `model_copy(deep=True)` 复制 TaskContext、NarrativePlan 与 EvidencePack；调用方修改返回值不得污染 Store。锁只用于一致性读取，不在锁内调用模型。

### 决策 4：复用 assert_create_ready

先调用现有 `WorkflowStateMachine.assert_create_ready()`，不复制或放宽 Gate A/B 判断；再叠加本轮新增的 pack 绑定、schema 引用和确认字段校验。

### 决策 5：机器错误码安全

所有失败均抛出 `CreateContextError(code, reason)`，错误信息只描述契约失败，不暴露凭据、用户原始资料或上游异常内容。

## Risks / Trade-offs

- 历史内部调用若未明确 pack 绑定，将无法进入正式 Create；这是刻意的 fail-closed，防止旧判定被复用。
- 本轮未做生成前后二次校验与并发预约，后续 S1-1B 必须补齐，不能把本轮误称为完整 Create。

## S1-1B-FIX：后续依赖与边界

- S1-1D 必须保护正式 Story Task 的 `CREATE → REVISE_AUDIT` 推进：只有实际生成并成功保存对应内容版本后才允许推进，不得仅凭中文母稿候选或 StepAudit 审计记录推进。
- 当前中文母稿 StepAudit 仅覆盖到母稿候选；`verdict=INCOMPLETE` 是如实状态，不代表完整目标语生成完成，也不代表 C00–C06 全部执行。
- Transcreation 与最终输出契约在 S1-1C / S1-1D 实施；本轮不提前定义或接线。
- `GENERATION_NOT_WIRED` 保持有效，直到正式 HTTP 生成入口、内容版本写入和门禁推进全部接线并通过审查。

## S1-1D：持久化边界、锁顺序与失败恢复

- 生成预约：`StorySessionStore.reserve_generation()` 通过 Store RLock 建立单任务 token；token 保持到生成、校验、保存与推进全部结束。模型调用不持有全局 RLock。
- 提交锁顺序：`_FORMAL_COMMIT_LOCK` → `StorySessionStore.lock`（上下文/预约校验）→ `ContentVersionStore` 创建 → `ClaimStore` 锁内批量写入 → `WorkflowStateMachine` 绑定与推进。锁均为短时内存操作，不跨模型调用。
- 补偿顺序：工作流若已绑定则清除正式字段并恢复 CREATE → 移除本次 `ClaimStore.put_many_tracked()` 新插入的 key → 移除本次创建的两个 ContentVersion；既有 Claim/版本不受影响。
- 这仅是单进程内存存储的一致性保护与补偿，不是跨进程/数据库事务；后续数据库化需重新设计事务边界。

## S1-1D-FIX：展示正文、审计与并发一致性

- 中文母稿 canonical 保存内容为 `title + body`（标题已出现时不重复）；标题进入 Claim 提取与候选引用定位。目标稿 post/body 的 `title_or_hook`、news 的 `headline/dateline` 都并入统一正文后再做语言与证据定位校验。
- `GenerationAuditStore` 按 ContentVersion ID 独立保存两份 StepAudit；只有正式写入和 `CREATE → REVISE_AUDIT` 成功后才记录 C06（`human_review=PENDING`、`published=False`），不将 C06 等于事实核验或人工批准。
- `FORMAL_COMMIT_LOCK` 定义在 Workflow 层，正式 advance 与正式写入共用同一 RLock；直接 advance 在提交期间阻塞，提交后因阶段/版本校验被拒绝。
- 正式 HTTP `POST /api/story-tasks/{id}/create` 使用 `extra=forbid` 空请求模型，任何伪造字段返回 422，不进入模型/写入。

## S1-1E：真实调用前收尾（LIVE 执行状态另见报告）

- C06 复用 Legacy 六问自检语义：仅实际执行项为 PASS；事实可回指、引语/链接真伪、跨语言一致性保持 NOT_VERIFIED/PENDING_HUMAN；detail 含 self_check、human_review=PENDING、publishable=False、phase。
- 正式提交最终比较最初参与母稿/目标稿生成的 CreateContext 指纹，不使用生成结束后重新获取的上下文作为基准；保留预约、提交锁、审计/版本/Claim 补偿。
- 拉丁目标语基础检查除最少拉丁词外，拒绝中文主体（CJK≥15）仅夹少量拉丁词（<8）冒充目标语；明确不代表能区分所有拉丁语系语言。
- 目标稿 Prompt 列出当前体裁既有必需字段与可选配套字段，不新增必填项，不编造标题/日期/引语/标签。
- 正式 `/create` 空请求模型 extra=forbid；Legacy 参数冲突测试放在合法 CREATE 阶段验证实际参数冲突。

## S1-1E-FIX：真实结构化输出诊断与兼容

- `extract_formal_answer()` 仅取正式答案：支持字符串、文本内容块；显式忽略 reasoning/thinking 块及 reasoning 元数据，不回退到推理文本。
- `parse_model_json()` 分类 empty_output / invalid_json / truncated_json / multiple_json_objects / json_not_an_object；不自动补全或改写稿件。
- `GenerationDiagnosticStore` + 本地 `FORMAL_CREATE_DIAGNOSTIC_DIR` 保存脱敏诊断与（仅本地调试）正式答案样本；HTTP 错误仅暴露 diagnostic_id。
- 官方文档确认 GLM-5.2 支持结构化输出；仅 Formal Create 共享调用层 `bind(response_format={"type":"json_object"})`，不改全局模型配置。
- 真实诊断确认旧失败是模型在 JSON 字符串中写入未转义 ASCII 双引号；Prompt 已明确要求转义或使用中文引号。JSON Mode 复验中母稿 JSON 合法，随后暴露模型将句中逗号改成句末句号的候选定位问题；`claim_text` 定位容忍句末标点，不放宽语义或改写原文。

## S1-1E 最终复验：边界保护与真实成功路径

- 定位规则对精确匹配与句末标点容忍匹配统一做 token 边界校验：claim 首/尾为 ASCII 字母或数字时，匹配片段前后不得紧邻 ASCII 字母或数字，防止 "6." 命中 "2006."、"art." 命中 "start"。
- 母稿/目标稿 Prompt 明确 claim_text 必须逐字复制实际标题/正文的一段连续原文，禁止改写、缩写或改动片段内部标点。
- 真实 GLM-5.2 经原生 JSON Mode 完成两阶段；母稿与目标稿均为真实模型原始输出，未人工改写；候选引用保持 NOT_EVALUATED，C06 保持 PENDING/不可发布。

## S1-4C 证据判定的两个入口

1. 在正式工作台，`/plan/generate` 逐个审查方向。用户通过 `POST /plan` 仅提交 `candidate_id`，服务端用 `select_reviewed` 核对任务、基础版本和证据包，再把审查结论绑定到保存后的版本。反馈经 `POST /feedback` 重新审查，合格后也走同一保存路径。
2. 已存方案的检查入口 `POST /gate-a/check`（保留旧 `POST /gate-b/check`） 只接受空对象或无请求体。服务端在满足前置条件时调用 `run_gate_b_check`。工作台不会在用户确认后再次触发该接口。

两条路径共用 `StorySessionStore.record_trusted_evidence_check`。写入所需的版本和证据包 ID 由服务端提供。Gate A 审查证据充分性，Gate B 记录用户联合确认。

`/confirm` 与 `/enter-create` 均要求页面所见版本。刷新和查看阻断原因只读。进入 CREATE 与 `POST /api/story-tasks/{id}/create` 分开验收。后者由 `api/story_router.py` 调用正式生成服务，依赖未绑定时返回 503。独立生成接口处理 `task_id` 的旧规则不适用于推断正式路由的结果。
