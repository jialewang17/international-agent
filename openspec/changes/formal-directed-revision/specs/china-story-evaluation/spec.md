# ChinaStory Evaluation 规范（正式定向修订闭环）

## Purpose

定义 S1-4A Generation Skill 与 Evaluation Skill 的正式定向修订闭环：可信 Revision Input、结构化 Revision Plan、受限修订生成、新 ContentVersion 与重新评价、版本不可变与循环上限。不改变 Rubric v2.1 维度/评分口径/总分口径或人工批准权限。

## ADDED Requirements

### Requirement: 可信 Revision Input

系统 SHALL 仅从服务端 canonical Store 组装 Revision Input，并校验 EvaluationResult 与当前正式 target ContentVersion、任务、母稿、Plan revision、EvidencePack、Rubric 版本、原稿 SHA-256 及 Part 1 PASS 准确匹配。客户端 MUST NOT 提交评分、修改建议、事实核验状态或证据。过期评价、跨任务评价、错误版本关联、Part 1 阻断/上下文不足评价 MUST 被拒绝；母稿修订 MUST 明确不支持。

#### Scenario: 接受完整真实评价驱动修订

- **WHEN** 正式 target 版本存在匹配任务的完整 Part 1 PASS + Part 3 六维评价、EvaluationAuditStore sidecar 与当前 Plan/母稿/证据包一致
- **THEN** 系统 SHALL 返回不可变 Revision Input（含维度问题/定位/优先问题/建议、Claim 快照、Part 1 结果与任务上下文，且剥离 user_materials）

#### Scenario: 拒绝不合格评价

- **WHEN** 评价属于其他任务/版本、内容 SHA 或 Plan/证据包/Rubric 不匹配，或评价为 RETURN_TO_PART1（如苏绣 Part 1 阻断样本）/INSUFFICIENT_CONTEXT
- **THEN** 系统 MUST 拒绝进入修订，不创建版本、不调用模型

### Requirement: 结构化 Revision Plan

系统 SHALL 合并 `dimensions[].problems`、`dimensions[].evidence_spans`、`dimensions[].revision_suggestion`、`priority_issues` 与 `revision_suggestions` 生成结构化修改目标、优先级、正文范围和必须保留约束，不得仅依赖 `revision_suggestions`。所有正文定位 MUST 与原稿精确匹配。suggestion 缺失 problem/preserve 时 MUST 用对应维度的实际评价问题、span 与固定全局约束补全，不得编造评价依据。

#### Scenario: 精确 span 校验

- **WHEN** 任一维度或 priority issue 的 span `content[start:end] != span.text` 或越界
- **THEN** 系统 MUST 以 `REVISION_SPAN_MISMATCH` / `REVISION_SPAN_INVALID` 拒绝

### Requirement: 定向修订生成与事实保护

系统 SHALL 复用现有模型工厂、Generation Skill、JSON Mode、输出契约与脱敏诊断执行定向修订，读取原稿、评价反馈、Revision Plan、母稿和 canonical 证据。修订 MUST 仅解决已识别问题，MUST NOT 删除关键事实、引入无证据新事实/人物/日期/数字/故事/文化习俗、未经证据采用评价建议中的新文化解释或改变确认任务/语言目标。

#### Scenario: 不采用无证据评价建议

- **WHEN** 评价建议提出证据未支持的新文化解释（如 tea 样本 `sacrifices` → `ritual offerings to ancestors`）而修订稿写入对应新词/解释
- **THEN** 系统 MUST 以 `UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED` 等确定性事实守卫拒绝，不保存新版本

#### Scenario: 原有事实丢失或漂移

- **WHEN** 修订稿删除数字/日期/专名/引语/证据来源，或无法按 Claim ID、语义判定与证据归属证明每个受保护事实完整保留
- **THEN** 系统 MUST 以 `FACT_LOSS_OR_DRIFT` / `PROTECTED_FACT_PRESERVATION_FAILED` 拒绝，原版本与原评价保持完整；MUST NOT 以 Claim 数量替代语义保留判断

### Requirement: 新版本创建与重新评价闭环

修订成功后系统 SHALL 使用既有 `ContentVersionStore.create_revision` 创建新版本而不覆盖原稿，并记录父版本、母稿关联、来源评价 ID、Plan revision、EvidencePack 与修订记录（实际目标、修改前后正文、执行诊断）；MUST 重新执行正式 Claim Extraction/Evidence Association，MUST NOT 复制旧 Claim ID、旧事实通过状态或旧评价结果作为新稿审查。对修订后版本 MUST 复用 S1-3 正式评价链路（Part 1 → 通过后 Part 3），保存修订前后两个独立 EvaluationResult 与结构化对比（六维变化、问题解决情况、事实变化），MUST NOT 新增总分公式、权重或通过阈值。Part 1 阻断时 MUST 停止 Part 3；修订失败 MUST 回滚新版本并保持原稿/原评价不变。

#### Scenario: 修订后 Part 1 阻断

- **WHEN** 修订版本重新评价 Part 1 未通过
- **THEN** 系统 SHALL 不调用 Part 3、不产生维度分，保留 blocked EvaluationResult 与 comparison 标识，状态为 `REVISION_PART1_BLOCKED`

#### Scenario: 循环次数上限

- **WHEN** 修订循环达到 max_iterations（默认 1、硬上限 3）而重评价仍 `REVISION_RECOMMENDED`
- **THEN** 系统 MUST 停止并标记 `REVISION_MAX_ITERATIONS_REACHED`，不得无限自动重试

### Requirement: 问句分类完整性

系统 MUST 在问句返回 `NOT_APPLICABLE` 但遗漏 `claim_class` 时按分类不完整处理并保留阻断，不得自动归类为 `NON_FACTUAL_EXPRESSION`。

#### Scenario: 缺少 claim_class

- **WHEN** QUESTION_FORM Claim 的判官输出只有 `verdict=NOT_APPLICABLE` 且无 `claim_class`
- **THEN** 系统 SHALL 保持 `PENDING_VERIFICATION` 与 `QUESTION_CLASSIFICATION_PENDING` 阻断

### Requirement: HTTP 触发与离线安全

系统 SHALL 提供 `POST /api/revisions/run`（`extra=forbid`）与 `GET /api/revisions/{revision_id}`；客户端 MUST NOT 直接提交评分/建议/证据/事实状态。默认离线配置（`REVISION_ENABLE_LIVE != 1`）MUST 返回 `REVISION_GENERATOR_UNAVAILABLE` 且不调用真实模型。

#### Scenario: 默认离线拒绝

- **WHEN** 未启用 live gate 时调用修订接口
- **THEN** 系统 SHALL 返回 503 受控错误，不产生版本或模型调用


### Requirement: 受保护事实语义保留检查（S1-4B）

系统 SHALL 复用同一次修订后 Part 1 语义判官调用（不新增模型调用），对原稿 `protected_fact_claims` 做语义保留检查并形成 `protected_fact_checks` 新旧事实关联，状态区分 `FULLY_PRESERVED / PARTIALLY_OMITTED / FACT_DELETED / FACT_DRIFTED / UNCONFIRMED`。词汇/数字/专名/引语检查仅作为确定性辅助守卫，MUST NOT 将词汇出现等同事实支持，MUST NOT 仅以 Claim 数量判断事实保留；MUST 允许拆句、合并句、等义改写及合法非事实互动/修辞/平台风格表达（如 `Curious?`、hashtags）。任一受保护事实遗漏、删除、偏移或无法确认时 MUST 阻断 Part 1 与 Part 3，不得赋予新稿事实通过状态。

#### Scenario: 原始事实被部分遗漏或否定偏移

- **WHEN** 修订稿删除原稿地点细节（如删除 `at work`）或把肯定事实改为否定（`is not an important part`），或判官返回 `PARTIALLY_OMITTED/FACT_DRIFTED/UNCONFIRMED`
- **THEN** 系统 MUST 阻断 Part 1，不调用 Part 3，保留 blocked EvaluationResult 与保护检查记录；原稿与原评价不变

#### Scenario: 缺少证据的文化解释仍被拒绝

- **WHEN** 修订稿采用评价反馈中未经 canonical EvidencePack 支持的 `sacrifices (ritual offerings to ancestors)` 等文化解释
- **THEN** 系统 MUST 以 `UNVERIFIED_EVALUATION_SUGGESTION_ADOPTED` 等事实守卫拒绝，即使同时带有合法 hashtags/互动表达

#### Scenario: 修订调用前后快照一致与部分写入回滚

- **WHEN** 修订调用后原稿/母稿/Plan/EvidencePack/来源评价或审计发生变更，或版本/Claim/新评价/审计/修订记录部分写入失败
- **THEN** 系统 MUST 以特定错误码拒绝，并回滚本次新增的全部版本、Claim、评价与审计；原稿、原评价及审计保持不变

### Requirement: 评价反馈与可执行指令分离

系统 SHALL 保留 `RevisionSuggestion` 的旧四字段，并兼容接收 `issue_id`、`severity`、`location`、`expected_check`、`requires_fact_recheck`；新增字段均可缺省，`location` 必须为当前稿件 Unicode 码点半开区间且逐字匹配，`requires_fact_recheck=false` MUST NOT 授权跳过复核。系统 MUST 保留 `limitations` 与建议来源供审计。向修订模型 MUST 只发送由服务端按证据构建的最小执行视图，禁止直接投递 `plan.to_dict()` 或原始自由文本评价、示例、`preserve`、`reason`、`expected_check` 与未映射项。正文定位片段仅用于找位置，MUST NOT 被当作外部证据。

#### Scenario: 未证实解释不得进入修订消息

- **WHEN** 评价建议含证据包未支持的具体文化解释或示例，即使出现在 `instruction`、`preserve` 或其他自由文本字段中
- **THEN** 系统 MUST 保留原始评价与审计可追溯，但修订 System/User 消息中该未证实解释次数为 0，并以受控动作模板保留可执行的安全部分

#### Scenario: 无可执行的证据绑定动作

- **WHEN** 服务端无法为任何修订目标构建有证据绑定的受限动作
- **THEN** 系统 MUST 明确返回原因，MUST NOT 调用修订模型、MUST NOT 创建空修订

### Requirement: 修订后独立核验与证据边界

系统 SHALL 区分原稿保留锚点与新事实依据：只有 canonical EvidencePack 的原始 span 可授权新增事实；网址、来源标题、ID、任务参数、元数据与未核实摘要 MUST NOT 授权新增事实。数字、日期与百分比 MUST 按完整单元匹配并检查语境。合法平台标签与纯互动表达可保留，但标签、同义改写、句首或附加展示文案中的事实 MUST 进入核验。前置生成拒绝 MUST NOT 创建新版本；新稿进入复评后 Part 1 语义阻断 MUST 保留 blocked 评价与对比、无维度分、`publishable=false`。

#### Scenario: URL 日期不授权正文数字

- **WHEN** 证据来源 URL 或元数据含日期 `2022-11-30`，但原始证据摘录未支持正文新增 `2022` 或 `202`
- **THEN** 系统 MUST 以 `UNSUPPORTED_NEW_FACT` 拒绝，不保存新版本

### Requirement: 评价上下文、Part 2 状态与审计

Part 3 MUST 只读接收经服务端绑定的最小证据上下文，限于当前通过事实、对应 ID 与相关原文摘录，标明缺失/截断并作为不可信文本数据传入；MUST NOT 提供全部资料、凭据或授予事实判决权。Part 2 MUST 显式记录 `NOT_CONNECTED`，不得产生分数或通过结论；母稿仅作为目标稿疑似偏移的复核参考。常规评价与修订复评 MUST 复用同一运行时校验，MUST NOT 直接用 v6.1 离线 Schema 拦截旧对象。

修订失败记录 MUST 带实际阶段、`plan_id`、诊断 ID、模型、调用次数、真实/模拟分类、可用耗时与 token、实际发送 System/User 消息各自 SHA-256/长度/版本；未知值留空。已落库失败记录的 POST 错误详情 MUST 与 GET 一致；失败记录无法写入时 MUST 显式报告，不得伪造 GET 成功。

#### Scenario: Part 2 未接入

- **WHEN** 正式评价在 P0 配置下运行
- **THEN** 系统 MUST 在上下文与审计中返回 `NOT_CONNECTED`，不得输出 Part 2 分数或通过结论

#### Scenario: 失败记录无法写入

- **WHEN** 修订过程失败且失败记录写入本身抛出异常
- **THEN** 系统 MUST 返回 `REVISION_FAILURE_RECORD_WRITE_FAILED`，GET MUST 返回不存在，不得伪造成功记录
