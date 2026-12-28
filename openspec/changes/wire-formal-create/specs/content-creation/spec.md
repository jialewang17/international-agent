# Content Creation 规范（正式 Create 上下文）

## Purpose

定义 Create 阶段如何从已确认的 Narrative Plan 与证据基础生成中文 Content Master，再经 Transcreation 生成为目标语内容并完成体裁与平台适配。本 delta 只增加正式 Create 接线前的可信上下文要求，不把内容生成标记为已实现。

## ADDED Requirements

### Requirement: 正式 Create 可信上下文

系统 SHALL 在正式 Create 前从服务端 canonical Store 读取一致的 TaskContext、NarrativePlan 与 EvidencePack，并校验：阶段处于 CREATE；任务身份一致；Plan 版本、Gate B 确认版本与 Gate A 检查版本一致；Gate B 为显式人类联合确认；Gate A 为可信 `system` 判定且 `evidence_status` 为 `SUFFICIENT`；Gate A 判定绑定到当前 EvidencePack；Plan 的 evidence_id 均可在该包中找到且有非空 statement 与有效 source。

#### Scenario: 合法上下文可读取

- **WHEN** 正式任务已完成 Plan、Gate A、Gate B 并进入 CREATE，且所有版本与证据绑定一致
- **THEN** 系统 SHALL 返回与 Store 隔离的 TaskContext、NarrativePlan、EvidencePack、Plan 版本与 EvidencePack id 快照

#### Scenario: 任一绑定或版本不一致

- **WHEN** Plan 版本、Gate A 版本、Gate B 版本或 EvidencePack 绑定有任何不一致
- **THEN** 系统 SHALL 拒绝读取 CreateContext，并返回机器可读错误码，不返回部分上下文

#### Scenario: 不可由客户端伪造上下文

- **WHEN** 客户端传入 Plan、EvidencePack 或 Gate 判定试图替代服务端状态
- **THEN** 系统 SHALL 忽略该输入并仅依据服务端 Store 判定；不得接受客户端自证

#### Scenario: 上下文读取不执行生成

- **WHEN** CreateContext 被成功读取
- **THEN** 系统 SHALL 不调用模型、不生成文案、不写 ContentVersion/Claim、不推进工作流阶段

### Requirement: Gate A 证据包绑定失效

系统 SHALL 在 Plan 更新或新的证据判定写入时清除旧的 EvidencePack 绑定；旧 Gate A 结果 MUST NOT 继续用于正式 Create 放行。

#### Scenario: Plan 更新清除绑定

- **WHEN** 已通过 Gate A 的 Plan 被修订为新版本
- **THEN** 系统 SHALL 清除该判定对应的 EvidencePack 绑定，并要求重新确认与重新检查

#### Scenario: 新判定清除旧绑定

- **WHEN** 服务端写入新的证据状态
- **THEN** 系统 SHALL 先清除旧绑定；只有明确提供版本与 EvidencePack 的可信写入才可重新绑定

### Requirement: 中文 Content Master 候选生成

系统 SHALL 在正式 Create 中先读取可信 CreateContext，再复用已确认体裁的唯一方法卡与 always_on 规则生成中文母稿候选。系统 MUST NOT 重新检索证据、建立替代 EvidencePack、调用 Legacy 完整生成入口，或把中文母稿冒充最终目标语平台稿。

#### Scenario: 中文母稿与最终目标语区分

- **WHEN** 已确认任务的最终目标语言为非中文时生成中文母稿
- **THEN** 系统 SHALL 保持 TaskContext 中的目标语言、受众、体裁与平台不变，并把中文稿仅标为母稿

#### Scenario: 候选证据引用确定性校验

- **WHEN** 模型返回候选 evidence_map
- **THEN** 系统 SHALL 只接受当前 EvidencePack 内的 evidence_id、母稿正文中可定位的 claim_text，并用 canonical source 覆盖模型提供的来源、摘录与定位字段

#### Scenario: 单任务生成预约与二次校验

- **WHEN** 同一 Story Task 已有母稿生成在执行
- **THEN** 系统 SHALL 拒绝第二次模型调用；模型执行结束后 MUST 重新读取可信上下文，任何任务、Plan、EvidencePack 或阶段变化都使旧结果失效

#### Scenario: 审计不冒充完整生成

- **WHEN** 本轮只执行到中文母稿候选
- **THEN** 系统 SHALL 通过独立 StepAudit 记录未执行的 Transcreation、目标语成稿与版本保存步骤，不得标记完整生成成功

### Requirement: 目标语 Transcreation 候选生成

系统 SHALL 在同一可信 CreateContext 下，基于中文 Content Master、已确认 NarrativePlan、canonical EvidencePack、对应体裁方法卡、always_on 规则和实际加载的 Transcreation 方法正文，生成已确认目标语言与平台的目标稿候选。系统 MUST NOT 重新检索、重新建立 EvidencePack、使用原始 user_materials 作为事实源、写 ContentVersion/Claim、推进阶段或声称事实核验/发布批准。

#### Scenario: 中文母稿到目标稿

- **WHEN** 中文母稿候选生成成功且可信上下文仍有效
- **THEN** 系统 SHALL 以同一任务、Plan revision 与 EvidencePack 生成目标语言候选稿，并保持目标语言、受众、体裁和平台为已确认值

#### Scenario: 目标稿契约按体裁校验

- **WHEN** 目标稿返回
- **THEN** post SHALL 只接受 `post`，news SHALL 只接受 `article`，feature/indepth/script/faq SHALL 只接受 `body`；不得用其他体裁兼容键冒充成功

#### Scenario: Transcreation 方法真实注入

- **WHEN** 目标稿 Prompt 构造
- **THEN** 系统 SHALL 注入实际加载的 `transcreation.md` 正文与对应唯一体裁方法卡，并受共享注入预算约束；缺失、空、错误路径或超预算 MUST 失败

#### Scenario: 候选引用与语言边界

- **WHEN** 目标稿 evidence_map 返回
- **THEN** 所有 claim_text SHALL 能在目标稿正文定位，evidence_id 来自当前 EvidencePack，support_status 保持 `NOT_EVALUATED`；明显不符合已确认目标语言的正文 MUST 被拒绝

#### Scenario: 两阶段上下文失效

- **WHEN** 中文母稿生成后或目标稿生成期间 Plan、EvidencePack、任务身份或工作流状态发生变化
- **THEN** 系统 SHALL 拒绝旧结果，不返回貌似完整的两阶段成功结果，并释放本次预约

### Requirement: 正式 Create 持久化、版本绑定与推进

系统 SHALL 在可信上下文、中文母稿、目标稿及最终校验均通过后，于同一生成预约内保存真实的中文母稿 ContentVersion 与目标稿 ContentVersion，抽取两版各自对应的 canonical Claim 快照，并把正式目标版本绑定到任务后推进 CREATE → REVISE_AUDIT。两版均保持 Draft，母稿使用 `content_role=master`、目标稿使用 `content_role=target`，目标稿 `master_ref` 指向同一任务、Plan revision、EvidencePack 的母稿版本，不得与 `parent_version_id` 混用。

#### Scenario: 成功保存两版并推进

- **WHEN** 正式生成与最终校验完成且当前仍持有预约、处于 CREATE、Plan/Gate/证据未变
- **THEN** 系统 SHALL 只保存一对母稿/目标稿版本、各自 Claim 快照，并将工作流推进至 REVISE_AUDIT

#### Scenario: 保存失败与补偿

- **WHEN** 母稿版本、目标稿版本、Claim 写入或阶段推进任一步失败
- **THEN** 系统 SHALL 回滚本次新增的版本、Claim 与工作流绑定，恢复到 CREATE 且释放预约，不得删除本轮之前已有的数据

#### Scenario: 重复或并发生成

- **WHEN** 成功后的任务再次请求生成，或同一任务已有生成预约在执行
- **THEN** 系统 SHALL 拒绝重复/并发请求，不创建第二对初始版本，不调用第二次模型

#### Scenario: 通用推进与母稿批准保护

- **WHEN** 正式任务尚未保存目标版本却调用通用 advance，或尝试把母稿版本作为最终目标批准
- **THEN** 系统 SHALL 拒绝推进/批准；Legacy 工作流行为保持不变

### Requirement: 正式 Create HTTP 入口与兼容适配

系统 SHALL 提供 `POST /api/story-tasks/{task_id}/create` 仅触发生成，不读取客户端提供的 Plan、EvidencePack、Gate、母稿、目标稿、版本 ID 或 Claim；现有 `POST /api/posts/generate` 对正式 Story Task  SHALL 转发到同一正式服务并拒绝与已确认任务冲突的参数，Legacy 调用保持原行为。

#### Scenario: 正式 HTTP 成功响应

- **WHEN** 正式接口或兼容入口完成生成与保存
- **THEN** 响应 SHALL 提供 task_id、plan_revision、evidence_pack_id、母稿与目标版本 ID、master_ref、目标语言/genre/format、候选 Claim ID/引用和真实工作流状态

#### Scenario: 错误与安全边界

- **WHEN** 任务未知、阶段/门禁不符、生成中、上下文失效、模型不可用、输出非法或保存失败
- **THEN** 系统 SHALL 返回安全机器错误码，不泄露凭据或用户资料，不落半完成版本，且不调用 Legacy 生成器替代正式 Create

### Requirement: 正式展示正文与两阶段审计闭环

中文母稿保存/审计的内容 SHALL 包含已验证标题与正文（不重复标题）；目标稿 SHALL 把该体裁实际展示的标题/钩子/新闻标题与日期栏并入统一正文后再做语言、证据定位、Claim 提取与保存。母稿与目标稿的 StepAudit SHALL 分别作为独立 sidecar 保存；只有正式两版保存并成功推进后，才为两者实际记录 C06 人工审核移交（`human_review=PENDING`，不自动发布），`verdict=COMPLETE` 不代表事实核验或人工批准。

#### Scenario: 标题与展示内容进入保存和 Claim 快照

- **WHEN** 中文母稿或目标稿包含标题/钩子/新闻标题/日期栏
- **THEN** 系统 SHALL 将其纳入保存正文和 Claim 提取范围，目标语言与环境校验覆盖最终展示内容

#### Scenario: C06 真实记录与 sidecar 保存

- **WHEN** 正式 Create 的两版版本、Claim 与工作流推进全部成功
- **THEN** 系统 SHALL 分别为母稿/目标稿记录 C06 移交并以版本 ID 保存两份 StepAudit；保存失败或未推进时 MUST NOT 标记 C06 完成
