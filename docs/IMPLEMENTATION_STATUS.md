# ChinaStory Agent — 实现状态与开发交接说明

> 正式 Story Task 门禁协议 v2 使用 Gate A 审查证据、Gate B 联合确认、Gate C 人工批准。历史验收记录、截图和 Legacy 独立工具保留旧编号。见 [接口迁移说明](GATE_SCHEMA_V2.md)。

> **S1-5D 前后端接驳（2026-12-28）**：工作台 LIVE 已接驳正式生成 `POST /api/story-tasks/{id}/create`（trigger-only）、正式评价（Part 1/Part 3）、Fact Lock 只读快照与正式修订 `POST /api/revisions/run`；新增内容版本/证据包/评价/事实锁只读接口。全量离线回归见第 3 节。真实模型 LIVE 苏绣案例（2 个任务）：Ground（本地确定性检索 3 来源）→ Plan → Gate A `SUFFICIENT` → Gate B 联合确认 → Create 200（真实 master/target 版本与 claim_ids）→ Part 1 如实 `BLOCKED`（模型未提供可追溯证据引用，Claim 判 `NOT_TRACEABLE`）→ 修订按契约 409 拒绝（`Part 1 blocked evaluation cannot be a revision input`）→ Gate C 保持阻断。模型输出偶发 `invalid_json` / 503 属真实模型抖动，前端以手动重试恢复，未放宽任何事实安全规则。Part 1 未通过时无 Part 3 分数，符合 fail-closed。


> S1-4C STEP1-FIX1 隔离副本已记录 1419 项离线回归通过，含 28 项专项。前端验收 64 项、边界检查 27 项均使用模型替身。后续修改须重新验收。
>
> 以下为 S0 历史基线（2026-12-01）
> 代码库：仓库根目录 `international-agent-main/`（下文路径均相对仓库根）
> 分支 / HEAD：`integration/s0-5`；本地合并提交 `02c57c9`（父：`f6bb0bc` + `e7188d1`），最终文档收尾提交紧随其后
> Git 状态：本地 `0e90784` 已通过 S0-10 推送；团队后续将 main 更新到 `ab9a335`（新增 OpenSpec）；本轮规范迁移在独立工作树，**尚未提交/推送**（历史基线 `976a979` 保留；本文件不声称存在 Release / Tag）
> 测试基线：**913 passed**（隔离全量，0 failed / 0 skipped / 0 warnings；其中 KG Reader 50 项）

本文件保留 S0 的交接信息。关于规划、门禁和生成，优先参考第 1、4 节的 S1-4C 状态。第 8 节及旧合并记录属于历史审查。

---

## 1. 本阶段工作流实现范围

v2.1 六阶段 `Define → Ground → Plan → Create → Revise & Audit → Approve` 中：

| 阶段 | 实现程度 | 说明 |
|---|---|---|
| Define | ✅ 已接入 | `POST /api/story-tasks`；`DraftTaskContext` 仅内存 |
| Ground | ✅ 已接入（本地确定性检索） | 生成 canonical EvidencePack 并绑定到会话；真实 KG 未接入 |
| Plan | STEP1 已正式集成，STEP2 编号迁移待完整验收 | 展示前按方向审查，0–3 个可选结果。旧模型记录只适用于旧流程 |
| Create | ✅ 工作台已接驳正式生成 | LIVE 调用 `POST /api/story-tasks/{id}/create`（trigger-only），由后端读取已确认任务/Plan/Gate/EvidencePack；展示 master/target 与版本 ID |
| Revise & Audit | ◐ 大部分接入 | 正式评价（Part 1/Part 3）与正式修订 `POST /api/revisions/run` 已接入；Fact Lock 快照只读展示；Part 2 恒为 `NOT_CONNECTED` |
| Approve | ◐ 部分 | Gate C 校验已接入；缺少创建人工审核记录的 HTTP 入口 |

三道 Gate：

- **Gate A**：`api/gate_b_service.py`；默认离线，`GATE_B_ENABLE_LIVE=1` 才调用模型；正式工作台在展示前逐项评估，选定时锁内核对任务、版本与证据内容。独立已存方案检查入口保留原契约。
- **Gate B**：`story_session.confirm()` 写入；校验收敛在 `workflow._require_ready`（确认版本 == 当前 Plan 版本）。
- **Gate C**：`api/gate_c.py` + `api/human_review.py`；只认服务端共享 Store 中的人工 ACCEPT（当前为进程内实现，不是数据库持久化），客户端不能自证批准。

---

## 2. 主要模块与代码位置

| 模块 | 代码位置 | 状态 |
|---|---|---|
| REST 入口 / CORS / 静态资源 | `api/main.py` | 已接入 |
| Story Task 路由 | `api/story_router.py` | 已接入 |
| 会话 / Plan 版本 / Gate B | `api/story_session.py` | 已接入（内存） |
| 状态机 / `_require_ready` | `api/workflow.py` | 已接入（内存） |
| Ground 确定性检索 | `api/ground_service.py` | 已接入 |
| canonical EvidencePack | `api/evidence_adapter.py`、`api/evidence_store.py` | 已接入（内存） |
| Plan 生成 / 修订 | `api/plan_service.py` | 已接入（真实模型已验证） |
| Gate A 评估 | `api/gate_b_service.py` | 已接入（默认离线） |
| ContentVersion | `api/versioning.py` | 已接入（内存） |
| Claim 提取 / 存储 | `api/claim_extraction.py`、`api/claim_store.py` | 已接入（句子级，`spans=[]`） |
| Evaluation Part 1 | `api/evaluation_part1.py`、`api/evaluation.py` | 已接入 |
| Evaluation Part 3 | `api/evaluation_part3.py` | 已实现，未配置 judge → `INSUFFICIENT_CONTEXT` |
| Evaluation 存储 | `api/evaluation_store.py` | 已接入（内存） |
| Coverage（词面映射） | `api/coverage_service.py`、`api/source_text_index.py` | 已接入（只读） |
| Gate C | `api/gate_c.py`、`api/human_review.py` | 校验已接入，录入入口缺失 |
| 错误文案 / 日志安全 | `api/http_errors.py` | 已接入 |
| 原子事实标注合同 | `api/atomic_gold_contract.py` | 独立模块（离线） |
| 双人金标提交合同 | `api/gold_submission_contract.py` | 独立模块（离线） |
| KG 只读读取 | `api/kg_suzhou_reader.py` | 独立模块（离线 50 项；未连真实库） |
| Revision Loop | `api/revision_loop.py`、`api/formal_revision.py` | 已接入（`POST /api/revisions/run`，同步返回 iterations） |
| 前端工作台 | `frontend/workbench.html`、`frontend/js/workbench/*` | 六阶段可视化；LIVE 已接驳正式生成/评价/Fact Lock/修订 |
| 用户端原型（静态） | `frontend/prototype/user-story-demo.html`、`GET /prototype` | 预置苏绣案例，不调用后端 |

---

## 3. 当前测试结果与历史真实运行证据

### S0 离线回归（历史）

- 命令：`python scripts/run_offline_tests.py`
- 结果：**913 passed**，0 failed / 0 skipped / 0 warnings
- 保证：模型 Key 进程内置空、`GATE_B_ENABLE_LIVE=0`、无外部数据库连接、无 Cypher
- 排除项：`_ai_handoff/`（整仓副本）、`scripts/test_chroma_retrieve.py`（需本地索引）、`docs/chinastory_v6.1/`（文档样例）

### 历史真实运行（仓库外报告，均为历史事实，不代表本轮重跑）

| 项目 | 结果 | 证据文件 |
|---|---|---|
| Plan 生成 + 修订（GLM-5.2） | 2 次真实调用成功，`API_FLOW_OK_PENDING_HUMAN_QUALITY_REVIEW` | `P0-1_GLM_LIVE_SMOKE_V2_REPORT.md` |
| Gate B 真实评估（GLM-5.2） | 1 次调用；A 场景确定性 `MISSING_CRITICAL` + 409，B 场景 `SUFFICIENT` + Create 200 | `P0-2_GATEB_LIVE_ACCEPTANCE_REPORT.md` |
| Qwen 冒烟 | `STOPPED / DIRTY_WORKTREE`，0 次调用 | `P0-1_QWEN_LIVE_SMOKE_REPORT.md` |
| KG-1B AuraDB 只读 | 未执行：缺 `NEO4J_*`，0 连接 | `KG1B_AURA_READONLY_REPORT.md` |

> 上表只收录当时的历史样本。后续生成、评价与修订的验收记录应按各自轮次核实。
>
> 上表的「2 次 Plan」「1 次 Gate B」属于 **S1-4C 之前的旧流程**（一次生成 2 个方向、Gate B 按单个已存方案复检）。S1-4C 起改为"每个方向展示前先审查"，调用次数随方向数变化，不能与旧数字直接比较。STEP1 浏览器测试替换了候选审查函数。FIX1 浏览器测试只替换规划和裁判的模型响应，保留审查与聚合逻辑，真实调用次数为 **0**，不得把隔离结果记成 LIVE。

### 历史图谱建设成果（仓库外报告索引）

| 阶段 | 成果 | 报告 |
|---|---|---|
| KG-0 | 苏州图谱数据预检与 schema 盘点 | `KG0_SUZHOU_GRAPH_PREFLIGHT_REPORT.md` |
| KG-1A | 只读图谱 Reader + EvidenceSpan 来源一致性（含最终冲突校验） | `KG1A_SUZHOU_GRAPH_READER_REPORT.md`、`KG1A_FINAL_PROVENANCE_REPORT.md` |
| KG-1B | AuraDB 只读预检脚本与凭据检查 | `KG1B_AURA_READONLY_REPORT.md`（**未执行连接**：缺 `NEO4J_*`） |

这些成果目前是**独立模块 + 离线测试**（KG Reader 50 项），**未进入 Ground 生产链路**，也未完成真实 AuraDB 连接兼容性验证。

---

## 4. 独立生成与 Story Task 的区别

| 维度 | `POST /api/posts/generate`（独立生成） | Story Task（`/api/story-tasks`） |
|---|---|---|
| 输入 | 主题 / 体裁 / 平台 / 用户资料 | 主题 → Ground → Plan → 确认 |
| 是否消费已确认 Plan | ❌ | 正式生成应读取服务端已确认方案，需核对本机绑定 |
| 是否消费 Ground EvidencePack | 工具内部自建 EvidencePack | 使用会话绑定的 canonical pack |
| 是否过 Gate A/B | ❌（只校验 task_id 归属） | ✅ |
| 产物 | Draft + ContentVersion + Claim 快照 | 本轮网页未请求正式生成，无法据此判定接口产物 |
| 定位 | 过渡期可用的单发生成 | 正式六阶段链路 |

关键边界：

- 带 `task_id` 调用独立生成时，未知 id → `404 TASK_NOT_FOUND`；真实 Story Task → 门禁检查通过后 `409 GENERATION_NOT_WIRED`。两种情况都**不调用模型、不写 Store**。
- 旧前端不传 `task_id` 时行为保持不变：服务端分配 `uuid4()` 并创建 V1。这是临时方案，见技术债务 T1。
- 独立生成的 `pipeline_steps` / `gates` 是 **Legacy 语义**：Gate A/C 为 `n/a`，Gate B 为 `legacy`（仅主题-证据对齐预检）；响应里的 `legacy.executed_steps` 列出真实执行的主题解析、检索、对齐、Skill 选择与草稿生成。成功生成**不等于**任何正式门禁通过。
- 历史验收里的「Create 200」只表示成功进入 CREATE 阶段，**不代表**已生成正式内容。

### Create 的五种状态不可混用

| 状态 | 当前事实 | 判据 |
|---|---|---|
| 可进入 CREATE 阶段 | 已实现：可信 Gate A + 已确认 Gate B（`decided_by=system`、revision/pack 绑定）+ 页面所见版本一致 | `POST /enter-create` 返回 200，`stage=CREATE` |
| 正式生成接口 | `POST /api/story-tasks/{id}/create` 已定义。缺依赖时返回 503 `FORMAL_CREATE_UNAVAILABLE`，依赖齐备后调用 `create_formal_task` | 检查主应用绑定、服务结果及版本和 Claim 写入 |
| 页面实际发出 `/create` | **不会发出**：工作台进入 CREATE 后不自动调用正式生成 | 浏览器网络记录为 0 个 `/create` 请求 |
| 内容评价（Part 1 三问 / Part 3 judge） | 候选方向的 NOT_VERIFIED 只表示该阶段没有独立核验成稿事实。已有 Part 1，当前正式调用链待核对 | 对照版本、Claim、证据与评价记录 |
| 最终批准（Gate C） | 代码校验存在，缺人工审核记录入口；`human_review=PENDING` | `WorkflowState.gates.C` |

「进入 CREATE」与「已生成内容」是两个不同事实，任何报告、验收记录和演示都不得把前者写成后者。

---

## 5. LIVE、DEMO 与未接入功能的区别

| 标记 | 含义 | 当前实例 |
|---|---|---|
| **LIVE** | 真实外部调用（模型 / 数据库），有调用记录 | Plan 生成/修订（2 次）、Gate B（1 次） |
| **OFFLINE** | 真实业务代码 + 模型/驱动替身，无外部调用 | 913 项测试、KG Reader 50 项 |
| **DEMO** | 界面预设 / 演示素材，不产生真实结论 | `/api/meta` 的 `preset_chips`、`docs/` 示例主题、`/prototype` 用户端原型（内嵌苏绣案例） |
| **NOT_CONNECTED** | 代码存在但不在调用链上，调用时明确报错 | Evaluation Part 2（恒为 `NOT_CONNECTED`）、KG→Ground |

隔离原则：

- 测试替身（`FakeDriver`、`_FakePlanModel`、monkeypatch 的 `invoke`）只存在于 `tests/`，生产模块不引用测试代码。
- Demo 预设只通过 `/api/meta` 提供 UI 选项，不会被后端自动用于生成。
- 未接入功能必须显式失败（409/503/`NOT_CONNECTED`），不得返回空成功或伪造内容。

---

## 6. 技术债务与后续迁移清单

| ID | 债务 | 现状 / 影响 | 迁移方向 |
|---|---|---|---|
| T1 | **统一服务端 Task ID** | 独立生成在 `task_id` 为空时用 `uuid4()` 新建任务；Story Task 与 ContentVersion 各自持有 id，缺少全局命名空间 | 由服务端统一发放 task_id；生成必须绑定已存在任务；迁移期保留 legacy 空白路径 |
| T2 | **业务数据持久化** | 所有 Store 为进程内字典，重启丢失；无法恢复审计链 | 引入数据库/文件持久层，保留现有 Store 接口 |
| T3 | **Store 抽象** | 各 Store 独立内存、无统一接口、无跨 Store 查询 | 抽出 Store Protocol；Claim 增加按 pack 批量查询；避免直接暴露活对象引用 |
| T4 | **事务一致性** | EvidencePack → Claim → ContentVersion 分步写入，中途失败会留下孤儿数据（代码已做冲突预检，但不是事务） | 写入顺序 + 补偿/回滚；或单事务 Unit of Work |
| T5 | **新旧接口治理** | `/api/posts/generate`（独立生成）与 `/api/story-tasks`（正式链路）并存；前端同时存在工作台与旧工具页 | 明确 deprecated 时间表；Create 接线后独立生成降级为调试入口 |
| T6 | **用户访问权限** | 无鉴权、无 reviewer 身份校验，`identity_verified` 恒为 `False` | 接入登录/角色；审核记录绑定可信身份；CORS 与部署边界同步收紧 |
| T7 | **Claim 粒度** | 句子级 Claim、`spans=[]`、复合句不拆；Coverage 只做词面映射 | 原子事实级提取；span offset 写入；语义支持单独评估 |
| T8 | **依赖与运行形态** | Neo4j 未做真实连接验证；Chroma 索引需本地构建；单进程 uvicorn | 固化可选依赖验证流程；生产部署形态与健康检查 |

---

## 7. 环境变量与读取位置

| 变量 | 读取位置 | 用途 / 缺失时行为 |
|---|---|---|
| `QWEN_APIKEY` | `config/model.yaml` → `utils/env_loader.py` → `model/factory.py` | main / element_extraction / code_generation；缺失 → `MODEL_UNAVAILABLE` |
| `ZHIPU_APIKEY` | 同上（`text_generation` profile） | Plan 生成/修订、Gate A、成稿；缺失 → `MODEL_UNAVAILABLE` |
| `OPENAI_APIKEY` / `GEMINI_APIKEY` / `DASHSCOPE_APIKEY` / `DEEPSEEK_APIKEY` / `KIMI_APIKEY` | `utils/env_loader.py` | 可选 provider；未配置则对应 profile 不可用 |
| `TOKEN_PLAN_API_KEY` / `TOKEN_PLAN_BASE_URL` / `TOKEN_PLAN_MODEL` | `api/token_plan_client.py` | Claim 评估客户端；`BASE_URL` 为空时 fail-closed，不发请求 |
| `GATE_B_ENABLE_LIVE` | `api/gate_b_service.py` | 仅值 `1` 时允许真实 Gate A 模型调用；默认 `0` |
| `CHINASTORY_CORS_ORIGINS` | `api/main.py` | 额外 CORS 来源；非法配置在启动时报错 |
| `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` / `NEO4J_DATABASE` | **当前生产代码不读取** | 下一阶段接线与只读验收预留 |

模板见根目录 `.env.example`（只含变量名与安全占位值）。

---

## 8. 为「临时跑通」而存在的代码审查

本轮按要求审查了生产代码中可能仅为演示而写的部分，结论如下（未擅自重构）：

| 位置 | 性质 | 影响 | 处理 |
|---|---|---|---|
| `api/main.py::_bind_generation_task` → `409 GENERATION_NOT_WIRED` | 过渡性 seam | 明确拒绝，不伪造成功 | 保留；Create 接线时替换 |
| `api/main.py::generate_post` 的 `uuid4()` 兜底 | 过渡性 | 任务 id 与服务端不统一（T1） | 保留；列入迁移清单 |
| `frontend/js/workbench/generation-adapter.js` `endpoint: null` | 占位 | 前端点击显示未接入 | 保留；接线时赋值 |
| `api/main.py::PRESET_CHIPS` | 演示数据 | 仅作为 UI 选项，不参与生成 | 保留；可迁至前端配置 |
| `api/evaluation.py` 以 `judge=None` 调用 Part 3 | 未配置评估器 | 返回 `INSUFFICIENT_CONTEXT`，不产出假分数 | 保留；接线真实 judge |
| `frontend/js/app.js` 的「标记为本地定稿」 | 本地书签 | 不再调用 Gate C 批准，只改页面状态 | 保留；正式批准走六阶段工作台 |
| `frontend/js/app.js` 的 step kind 类名 | 已修复 | 曾与布局 `.stage` 冲突，把状态芯片撑到 100vh | 改名 `pipe-stage` / `pipe-gate` |
| `api/gate_c.py` 在缺少 review 记录时 fail-closed | 安全设计 | 生产无法完成批准（录入入口缺失） | 保留；补录入 API |

未发现硬编码生成结果、伪造证据、伪造评价或绕过 Gate 的生产代码。

---

## 8.0 仓库结构治理（S0-5）

- 根目录 5 份历史文档、`archive/` 旧 SPEC、`docs/效果图/` 已迁入 `docs/history/`，并在文首加归档标识；索引见 `docs/history/README.md`。原始正文与当时验收结论未改写。
- `docs/README.md` 重写为导航索引（当前文档 / 研究数据 / 历史归档 / 外部规范）；`docs/VERSIONING.md` 统一说明包版本、API/META 版本、规范版本、内部阶段号与计划发布标签。
- 根 README 增加知识库边界（`obsidian-vault/` 4640 篇）、`docs/corpus/` 授权提示与运行截图入口。
- 修复 12 处历史文档内部链接（`chinastory_v6.1` 内相对路径错误），全部 Markdown 链接复检 0 失效。
- 知识库 4648 个文件（4640 md + 6 obsidian 配置 + 2 `.gitkeep`）保持原样；未发现绝对路径、邮箱、手机号或密钥。`docs/corpus/` 的第三方 OCR 公开范围**待负责人确认**，未删除。
- 远程 `origin/main` 已 fetch（只读）：本地 feature 与 main 在 `79e3581` 分叉，远程多 24 个文件（含 `README_基线说明.md`、PRD、步骤契约与测试），合并方案见 S0-5 报告。

---

## 8.1 提交材料

运行截图与说明位于 `docs/submission/`：`live-local/`（LIVE）、`demo-interaction/`（DEMO）、`legacy-offline/`（OFFLINE）、`prototype/`（PROTOTYPE）、`engineering/`（布局度量与测试记录）、`historical-live-model-kg/`（历史报告索引，无截图）。

---

## 8.2 S0-7 团队合并结果（已推送）

- 远程 `origin/main @ e7188d1` 已合入 `integration/s0-5`，merge commit `02c57c9` 已通过 S0-10 推送为 `0e90784`（父：`f6bb0bc` + `e7188d1`）。
- 冲突仅 2 个文件：`api/schemas.py`（换行差异 + 双方字段不重叠）、`tools/story_post_gen.py`（远程新结构 + 本地 Legacy 语义，已人工融合）。
- 已保留远程：六体裁/format 严格路由、`load_required_skills`、`always_on`、输出契约、C00–C06、`step_audit`、E00–E05、`evaluate_part3_with_audit` 及 61 项测试。
- 已保留本地：`_pipeline_state` 的 Legacy 语义（Gate A/C `n/a`、B `legacy`）、工具层异常脱敏、选题去 seed 评分、任务绑定（未知 404 / 正式链路 409）、前端状态兼容。
- 新增修正：`_failure_result` 按真实 `step_audit` 保留已执行证据状态；C06 的 `every_fact_citable` 改为 `NOT_VERIFIED`；`evaluate_part3_with_audit` 在 Part 1 非 PASS 时返回 `RETURN_TO_PART1` 且不调用 judge；E05 仍为 `pending_backend`。
- 测试：**913 passed**（831 + 远程 61 + 新增 21：S0-7 合并契约 12 + S0-8 C05 契约 9）。
- PRD 仅保留 `docs/requirements/ChinaStory_Agent_PRD.md`（SHA `79acac57…`）；根目录重复副本已移除；`README_基线说明.md` 仅保留 `docs/history/` 版本。
- Obsidian `workspace.json` / `trust-author.json` 已加入 `.gitignore` 并 `git rm --cached`，本地文件与哈希不变。
- 正式 Story Task Generation/Evaluation、Neo4j 进 Ground、持久化仍未接入。

---

## 9. 已知工程限制

1. 无持久化、无鉴权、单进程；多用户并发不安全。
2. 本轮浏览器验证截至进入 CREATE。正式生成接口与后续评价需单独验证。（S1-5D 工作台已接驳正式生成/评价/修订；真实模型 LIVE 案例验收状态见本文件顶部验收记录。）
3. Gate C 校验存在但无法在生产创建审核记录。
4. Coverage 是词面映射（`CLAIM_MAPPED`），`semantic_support_status` 恒为 `NOT_EVALUATED`。
5. 真实 KG 未进入 Ground；`api/kg_suzhou_reader.py` 只有离线测试。
6. Evaluation Part 2 未实现；Part 3 已接入正式评价链路（Part 1 通过后调用，`EVALUATION_ENABLE_LIVE=1` 时使用真实评估器）。
7. 前端 Create 生成按钮已接驳正式生成（S1-5D）；Gate C 批准按钮保持禁用（无审核记录入口）。
8. 合并提交 `02c57c9` 已通过 S0-10 推送为 `0e90784`；团队随后将远程 main 更新到 `ab9a335`（仅新增 OpenSpec 文件）。
9. 未预期异常的服务端日志只含操作名、异常类型与调用链，不含异常消息；定位具体配置/网络原因需本地复现（这是为避免上游 SDK 文本泄漏而做的取舍）。
10. `task_id` 只做存在性与生成归属校验，**不是用户归属鉴权**：任何调用者仍可按 id 读取其他任务的会话。
11. 旧版生成器的 Gate 状态为 `n/a` / `legacy`；历史「Create 200」只表示进入 CREATE 阶段，不代表正式内容已生成。
12. 真实模型 SDK 在 `_llm_text` 抛异常时，`step_audit` 只记录到 C03，C04 未记录（C04 审计待完善）；异常仍不会返回成功或创建内容版本。

---

## 10. 下一阶段接入点

| 方向 | 接入位置 | 待解决问题 |
|---|---|---|
| Generation / Create | `api/story_router.py`、`api/main.py`、`api/create_service.py` | 已接入（S1-5D trigger-only）。待解决：跨重启持久化、生成失败诊断导出 |
| Knowledge Graph | `api/ground_service.py`、`api/kg_suzhou_reader.py` | 真实 AuraDB 只读验收（需 `NEO4J_*`）；`enrich_pack_with_graph` 接入 Ground；跨源 provenance 校验已就绪 |
| Evaluation | `api/evaluation.py`、`api/evaluation_part3.py` | Part 3 已接入；Part 2 外部评估器；结果持久化 |
| Revision Loop | `api/revision_loop.py`、`api/formal_revision.py` | 已接入（S1-5D）。待解决：用户自由文本修改意见通道 |
| Gate C | `api/human_review.py`、`api/main.py` | 新增人工审核记录入口；reviewer 身份与权限 |
| 持久化 / 权限 | 全部 Store | T1–T6 |
