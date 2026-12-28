# ChinaStory Agent

> 正式 Story Task 门禁协议 v2 使用 Gate A 审查证据、Gate B 联合确认、Gate C 人工批准。历史验收记录、截图和 Legacy 独立工具保留旧编号。见 [接口迁移说明](docs/GATE_SCHEMA_V2.md)。


ChinaStory Agent 是一个以证据为基础的国际传播智能体，面向中国文化与中国故事的跨文化内容生产。项目基于 AnyClaw Agent 框架改造而来，保留其 Agent、工具注册、模型接入与 CLI 能力，并围绕「讲好中国故事」重构了工作流、证据链与审核门控。

> 当前状态：**阶段性工程原型**。六阶段工作流、Gate A/B、正式生成、Claim/ContentVersion、Coverage、Evaluation Part 1/Part 3、Fact Lock、正式修订等模块已实现并通过离线测试，工作台 LIVE 已接驳正式生成与评价；真实知识图谱未接入。**不得表述为「SPEC v2.1 已端到端完整运行」**。

> **规范入口**：行为规范以 [OpenSpec capability specs](openspec/specs/) 为维护入口；旧版 `SPEC-国际传播智能体_v2.1_现阶段统一规范.md` 已归档，原文见 `docs/history/spec-archive/`，根路径保留为兼容入口。新旧映射见 [docs/SPEC_MIGRATION_MAP.md](docs/SPEC_MIGRATION_MAP.md)；当前实现状态以 [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) 为准。

## 1. 项目定位

系统围绕「证据组织 → 跨文化表达 → 人机审核」设计，输出**人工审核草稿**，不自动发布内容。主线是主动国际传播内容生产（选题、策划、成稿）；评论理解与回复是辅助能力。

产品需求见 [docs/requirements/ChinaStory_Agent_PRD.md](docs/requirements/ChinaStory_Agent_PRD.md)（团队 V1.0 初稿，原文不改）。

## 2. 应用场景与差异化

- **场景**：面向海外受众的中国故事内容生产——社交帖文、新闻通稿、特稿、深度报道、短视频脚本、误解澄清。
- **差异化**：
  - 证据优先（**仅限已实现的 Plan / Gate A 约束**）：这两个环节只能引用当前 EvidencePack 内的 `evidence_id`，未知引用会被剔除并记为缺口。独立生成（Legacy）不消费该 EvidencePack，不适用此约束；任何环节都不等于原始事实已核验。
  - 门控显式：Gate A（方案级证据充分性）、Gate B（任务 + 方案联合确认）、Gate C（人工最终批准）都是可检查的状态，不是前端按钮。
  - 可追溯：ContentVersion → Claim → EvidencePack 三层快照，Coverage 可回查每个 Claim 在正文中的位置。
  - 失败显式：模型不可用、证据不足、门禁未过都返回明确的错误码，不用「看起来成功」的空内容兜底。

## 3. 六阶段工作流、三道 Gate 与 Evaluation 三层

```text
Define → Ground → Plan → Create → Revise & Audit → Approve
```

| 阶段 | 当前实现 |
|---|---|
| Define | `POST /api/story-tasks` 保存主题与可选材料，受众等设置在生成方向前提交 |
| Ground | 本地知识库确定性检索 + canonical EvidencePack（`api/ground_service.py`、`api/evidence_adapter.py`）；知识图谱未接入 |
| Plan | 按证据生成 1–3 个方向，经 Gate A 审查后只展示合格项。选择后分配版本并等待 Gate B（`api/plan_service.py`） |
| Create | 工作台 LIVE 已调用正式路由 `POST /api/story-tasks/{id}/create`（trigger-only，由后端读取已确认的任务/Plan/Gate/EvidencePack）；独立草稿走 `/api/posts/generate` |
| Revise & Audit | 正式评价 `POST /api/evaluations/run`（Part 1/Part 3）与正式修订 `POST /api/revisions/run` 已接入工作台；Fact Lock 快照只读展示；Coverage 只读检查已接入 |
| Approve | Gate C 校验已接入（`POST /api/posts/approve`），但缺少创建人工审核记录的 HTTP 入口 |

- **Gate A**：只回答「当前 Plan 想表达的内容是否被所引证据陈述支持」，默认离线；`GATE_B_ENABLE_LIVE=1` 才调用真实模型。`SUFFICIENT` 不等于原始事实已核验（`fact_verification_status = NOT_VERIFIED`）。
- **Gate B**：用户联合确认任务与已获证据支持的当前方案。确认时复用审查结果。方案变化需重新审查和确认。
- **Gate C**：从服务端人工审核记录校验 `(task, content_version, evaluation)` 精确绑定（当前为进程内 Store，不是数据库持久化）；客户端不能凭 `approved=true` 获批。

Evaluation 三层：

1. **Part 1 — Fact / Evidence**：Claim 提取、证据覆盖、零 Claim fail-closed（已接入 `/api/evaluations/run`）。
2. **Part 2 — External Evaluators**：XCOMET / glossary 等，**未实现**（P1 计划）。
3. **Part 3 — ChinaStory 质量评价**：模块与 Rubric 已存在，**未接入** API（当前 `judge=None`，不产出伪造维度分）。

组员合并成果（S0-7）已进入本分支代码：

- **六体裁与格式契约**：`tools/genre_router.py` 严格校验 genre/format；不支持的格式返回 `UNSUPPORTED_GENERATION`，不再静默回落 post。
- **严格 Skill 加载**：`utils/skill_registry.py` 对缺失、空、禁用、超预算、截断一律失败；`always_on` 规则强制注入。
- **步骤审计**：生成侧 C00–C06、评价侧 E00–E05（`utils/step_audit.py`）；`step_audit` 是伴生字段，`COMPLETE` 只代表子流程完成，**不等于事实核验或正式批准**。
- 这些能力目前服务独立生成与离线审计；正式生成及评价的当前绑定和版本产物须以正式路由验证为准。

## 4. 当前系统架构

```text
frontend/workbench.html          六阶段工作台（前端）
        │  fetch /api/...
        ▼
api/main.py                      FastAPI 入口：路由、CORS、静态文件
        │
        ├── api/story_router.py   Story Task（Define/Ground/Plan/Gate A/B）
        │      ├── ground_service.py → evidence_adapter.py → evidence_store.py
        │      ├── plan_service.py   （模型生成 / 修订）
        │      └── story_session.py + workflow.py（状态机与 Gate A/B）
        │
        ├── api/gate_b_service.py 方案级证据充分性（默认离线）
        ├── api/gate_c.py + human_review.py（最终批准校验）
        ├── api/versioning.py     ContentVersion（内存）
        ├── api/claim_extraction.py + claim_store.py（句子级 Claim）
        ├── api/evaluation.py + evaluation_part1/part3 + evaluation_store.py
        ├── api/coverage_service.py + source_text_index.py（词面 Coverage）
        ├── api/kg_suzhou_reader.py（Neo4j 只读读取，未接入 Ground）
        └── api/http_errors.py    统一错误文案 / 日志安全
```

存储当前**全部为进程内内存实现**（EvidencePack / Claim / ContentVersion / Evaluation / HumanReview），重启即丢失，无跨 Store 事务。

## 5. 已实现功能与待接入模块

### 已接入生产调用链（HTTP 可调用）

- Story Task 创建 / 读取、Plan 生成 / 保存 / 反馈修订 / 联合确认 / enter-create
- Gate A 检查（默认离线，真实调用需显式开关）
- 独立生成 `POST /api/posts/generate`（不消费 Plan/EvidencePack；带 `task_id` 时校验归属）
- Claim 提取与 ContentVersion 创建；`POST /api/evaluations/run`（Part 1）
- `POST /api/coverage/inspect`（只读词面映射）
- `POST /api/posts/approve`（Gate C 校验）
- 选题 / 回复 / 证据检索 / 润色 / 健康检查 / meta

### 已完成独立模块（未接线）

- `api/atomic_gold_contract.py` / `api/gold_submission_contract.py`：原子事实标注与双人金标提交合同
- `api/kg_suzhou_reader.py`：Neo4j 只读读取与 EvidenceSpan 来源一致性校验

注：`api/revision_loop.py`（Evaluation → Revision → Re-evaluation 循环）与正式修订 `POST /api/revisions/run` 已接入工作台；Evaluation Part 3 由正式评价路由在 Part 1 通过后调用（`EVALUATION_ENABLE_LIVE=1` 时使用真实评估器）。

### 独立生成（Legacy）的边界

`/api/posts/generate` 只执行旧版五步：主题解析 → 资料检索 → 主题-证据对齐 → Skill 选择 → 草稿生成。

- 它**不产出 NarrativePlan**，因此 Gate A（任务 + 方案联合确认）、方案级 Gate B、Gate C 都**未执行**；接口返回的 `gates` 中 A/C 为 `n/a`，B 为 `legacy`（仅表示主题-证据对齐预检）。
- 页面上以独立面板列出「本次实际执行」，与六阶段状态栏分开，成功生成**不等于**任何门禁通过。
- 历史验收中的「Create 200」只表示成功进入 CREATE 阶段，**不代表**已生成正式内容。

### 已通过离线替身测试 / 真实模型验证

- 离线：全部 913 项测试（0 模型调用、0 数据库连接）
- 真实模型：Plan 生成 + 修订（GLM-5.2，2 次调用）；Gate B 单场景（GLM-5.2，1 次调用）
- 真实模型**未**覆盖：成稿生成、回复、润色、Part 3 评价、Revision Loop

### 尚未完成真实系统集成

- Story Task Create 与正式 Generation Skill
- 真实知识图谱进入 Ground
- Evaluation Part 2/3 与 Revision Loop 接线
- 持久化、鉴权、多用户隔离、事务一致性

## 6. 代码目录与核心模块

```text
api/          FastAPI 入口与后端核心（24 个业务端点：16 个 app 路由 + 8 个 story 路由）
agent/        ReAct Agent 与工具调用封装
tools/        生成、检索、体裁识别、回复、证据等工具
skills/       ChinaStory 主 Skill 与体裁分册
config/       tools / skills / model 配置
model/        模型工厂（profile → provider/model/key）
knowledge/    本地证据 JSON、写作知识与 Chroma 索引目录
obsidian-vault/ 文化知识资料库：4640 篇笔记（人工查阅与知识整理；未与 Ground 自动同步）
openspec/      OpenSpec 行为规范（13 个 capability；远程 main，待本地同步）
docs/         架构、前端、版本口径、实现状态、规范迁移映射、运行截图与历史归档
  history/    历史文档/旧规范/早期截图（无运行依赖）
  submission/ 运行成果截图（LIVE / OFFLINE / DEMO / PROTOTYPE）
  corpus/     长文抓取与 OCR 语料（公开范围待确认）
eval/         Evaluation 规范、Rubric 与评测材料
frontend/     六阶段工作台 + 旧版工具页 + 用户端原型
research/     研究草稿与方法材料
scripts/      启动、构建索引、离线测试入口与验收脚本
tests/        离线回归测试（FakeDriver / 模型替身，无外部调用）
```

知识资料边界：

- `obsidian-vault/` 是文化知识与内部链接的主体，**不是重复垃圾文件**，不得批量删除；新增/修改应保持目录层级与来源信息。它目前是**人工维护的资料库**，没有与 Ground 建立自动同步或实时检索；Ground 仍只使用已接入的本地知识库（`knowledge/diplomacy/evidence.json` 等）与用户资料。
- `docs/corpus/` 含第三方 OCR（《南方周末写作课》）与抓取长文，`docs/corpus/nfzm_ocr/README.md` 明确要求“勿对外发布、勿整书入库公开仓库”。该目录的公开范围**待负责人确认**，本轮未删除、未改写。
- `docs/chinastory_v6.1/` 仍被代码与测试引用，**不得整体删除**。
- 知识资源（Obsidian、Ground 本地库、Neo4j 图谱、生成/评价入口、接入状态）见 [docs/KNOWLEDGE_RESOURCES.md](docs/KNOWLEDGE_RESOURCES.md)。

核心文件：

- `api/main.py`：REST 入口、CORS 白名单校验、独立生成与 task 绑定
- `api/story_session.py` / `api/workflow.py`：会话、Plan 版本、Gate A/B 状态机
- `api/evidence_adapter.py`：内容寻址的 Source / Evidence / EvidencePack ID
- `api/versioning.py`：ContentVersion 与版本号
- `api/source_text_index.py`：Claim 到正文的精确 Unicode offset 映射
- `docs/IMPLEMENTATION_STATUS.md`：逐模块实现状态、测试证据与下一阶段接入点

## 7. 环境依赖与安全配置

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt          # 运行依赖
python -m pip install -r requirements-dev.txt      # 开发/测试（含运行依赖）
python -m pip install -r requirements-optional.txt # 可选：Chroma / Neo4j
```

- 模型配置在 `config/model.yaml`（profile → provider / model / `api_key_env`），Key 从环境变量读取。
- 复制 `.env.example` 为 `.env` 后填写；`.env` 已被 `.gitignore` 忽略。
- `GATE_B_ENABLE_LIVE` 默认 `0`；只有显式设为 `1` 才会发起真实 Gate A 模型调用。
- `CHINASTORY_CORS_ORIGINS` 只接受明确的 `http(s)://host[:port]`；通配符、路径、裸域名会在启动时报错，不会静默放开跨域。
- Neo4j 为可选依赖（本机安装 6.4.1，仅离线导入/只读构造测试），**未完成真实连接兼容性验证**，当前 Ground 不读取真实图谱。
- 不要把真实 Key、数据库凭据或个人连接信息写进代码、README 或 Git。

## 8. 本地启动

```powershell
# 默认仅监听 127.0.0.1:8000
.\scripts\start_frontend.ps1

# 或直接启动
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

需要同一 WiFi 下的组员访问时，显式开启局域网监听（仅在可信网络中使用）：

```powershell
.\scripts\start_frontend.ps1 -Lan
# 或  scripts\start_frontend.bat --lan
```

远程演示可使用 `scripts\start_frontend_ngrok.bat`（ngrok 指向本机 8000）。公开暴露前请自行确认访问控制与内容风险。

## 9. 用户界面、工程工作台与 Swagger

- `GET /`：六阶段工作台（`frontend/workbench.html`）
- `GET /tools`：旧版单页工具（发帖 / 选题 / 回复）
- `GET /prototype`：用户端交互演示原型（`frontend/prototype/user-story-demo.html`，预置案例、不调用后端）
- `GET /docs`：Swagger UI（自动生成，含全部业务端点）
- `GET /api/meta`：前端使用的阶段、Gate、体裁与预设主题元数据

工作台 LIVE 已接驳正式生成（`frontend/js/workbench/generation-adapter.js`，trigger-only 契约：请求只携带 `task_id` 与 `expected_content_sha256` 等绑定字段，门禁状态、证据包与稿件一律由后端读取）；正式稿件在 LIVE 下只读，编辑接口未接通前不会在前端改写正式版本文本。生成成功后自动触发正式评价并展示 Fact Lock 快照。DEMO 模式展示的内容标注为示例。

## 10. 离线测试

```bash
python scripts/run_offline_tests.py                 # 全量离线回归
python scripts/run_offline_tests.py tests/test_plan_error_safety.py
```

该入口会在当前进程内清空所有模型 Key、强制 `GATE_B_ENABLE_LIVE=0`，并固定排除：

- `_ai_handoff/`：整仓评审副本（gitignored），重复收集会报错
- `scripts/test_chroma_retrieve.py`：需要本地已构建的 Chroma 索引
- `docs/chinastory_v6.1/`：规范文档中的样例，不是可执行测试

它解决的是「`.env` 回填导致真实模型调用」这一类风险，**不是网络隔离**：如果被测代码自己向固定地址发请求，本脚本不会拦截；真正阻止联网的是测试替身与个别测试自带的 socket 阻断。

S1-4C STEP1-FIX1 隔离副本全量离线回归为 **1419 passed**（包含专项 28 项）。这份记录不覆盖后续修改。

历史基线为 **913 passed**（2026-12-01，S0-7 验收 + S0-8 C05 修复，隔离全量，0 failed / 0 skipped / 0 warnings）。KG Reader 单文件 50 passed。依赖安装与 `pip install .` 的打包可行性未在虚拟环境外验证。

## 11. 阶段性真实验证成果

| 项目 | 结果 | 证据 |
|---|---|---|
| Plan 生成 + 修订（GLM-5.2） | 2 次真实调用成功，输出 3 个方向与修订版；质量评审待人工 | `P0-1_GLM_LIVE_SMOKE_V2_REPORT.md` |
| Gate B 真实评估（GLM-5.2） | 1 次调用；场景 A 确定性 `MISSING_CRITICAL` + Create 409（0 调用），场景 B `SUFFICIENT` + Create 200 | `P0-2_GATEB_LIVE_ACCEPTANCE_REPORT.md` |
| Gate B 离线两场景 | 全部通过，0 真实调用 | `P0-2_GATEB_TWO_SCENARIOS_RESULT.json` |
| KG-1B AuraDB 只读 | **未执行**：本机缺 `NEO4J_*` 凭据，按规则停止（0 连接） | `KG1B_AURA_READONLY_REPORT.md` |
| KG-1A 图谱 Reader | 离线 50 项测试通过；来源一致性校验完成；**未进入 Ground** | `KG1A_SUZHOU_GRAPH_READER_REPORT.md`、`KG1A_FINAL_PROVENANCE_REPORT.md` |
| 离线全量回归 | 913 passed，0 外部调用 | S0 历史报告 |

运行截图按 LIVE / OFFLINE / DEMO / PROTOTYPE 分组，见 [docs/submission/README.md](docs/submission/README.md)；历史真实模型与图谱验证见其中的文字索引（无截图）。

### 11.1 运行成果截图（S0-4 / 2026-11-30）

| 类型 | 预览 | 说明 |
|---|---|---|
| LIVE · Ground | ![Ground](docs/submission/live-local/02-ground-live.png) | 本机后端真实返回 3 条证据 / 2 个来源，证据状态 `NOT_EVALUATED` |
| PROTOTYPE · 故事方向 | ![方向](docs/submission/prototype/02-directions-knowledge.png) | 苏绣三个方向 + 知识关系 + 可追溯事实 |
| DEMO · Gate A | ![GateA](docs/submission/demo-interaction/04-gate-a-confirmed.png) | 演示数据，页面标注 DEMO，不代表后端门禁通过 |

完整 24 张截图与分类说明见 [docs/submission/README.md](docs/submission/README.md)。

## 12. 当前限制与下一阶段路线

**已知限制**

- 存储为内存实现，重启丢失；无跨 Store 事务；无鉴权与多用户隔离。
- `task_id` 只用于存在性与生成归属校验，**不是用户归属鉴权**：任何调用者仍可按 id 读取其他任务的会话。
- 工作台 LIVE 已调用正式生成接口（trigger-only）；独立生成不消费已确认 Plan 与 Ground EvidencePack，其产物是 Legacy 独立草稿，Gate A/C 为 `n/a`、Gate B 为 `legacy`，不代表门禁通过。
- 证据 ID 边界：Plan/Gate A 只能引用当前 EvidencePack 内的 `evidence_id`，未知引用会被剔除并记为缺口；但这不等于原始事实已核验，Claim 仍是句子级（`spans=[]`）。
- Claim 目前是句子级、`spans=[]`；Coverage 只做词面映射，不做语义支持判断。
- Gate C 的校验已实现，但生产端没有创建人工审核记录的 HTTP 入口。
- 真实知识图谱未进入 Ground；Evaluation Part 2 未接线（恒为 `NOT_CONNECTED`）。
- Gate C 的校验已实现，但生产端没有创建人工审核记录的 HTTP 入口，前端批准按钮保持禁用。
- 内容版本与证据包只读接口服务于当前服务会话内的版本查看；Store 为内存实现，不声称跨重启持久化。

**下一阶段**

1. 持久化与 Store 抽象：统一 task_id、事务边界、审计台账。
2. Gate C 人工审核入口与身份验证；用户自由文本修改意见通道。
3. S1-5C 主动补证（未验收，未集成）；Evaluation Part 2。
4. KG：真实 AuraDB 只读验收 → Ground 图谱增强。
5. 权限与部署：鉴权、来源白名单、部署形态与密钥管理。

完整清单见 [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md)。

## 13. 版本口径

仓库同时存在包版本、API/META 版本、规范版本与内部阶段号，它们描述不同层面，**不代表已发布**：

| 层面 | 当前值 | 说明 |
|---|---|---|
| Python 包 | `anyclaw 0.1.0` | 继承自 AnyClaw 底座，改名前需评审 |
| API / META | `0.7.0-v6.1-six-genre` | 对外契约版本，变更需同步 `/api/meta`、前端与测试 |
| 规范 | `v2.1` | 研究架构口径 |
| 内部阶段 | `S0-5` | 团队里程碑，不是 Git tag |
| 计划发布（建议） | `v0.9.0-s0.5` | 需批准后手工创建；当前不存在该 tag/Release |

详见 [docs/VERSIONING.md](docs/VERSIONING.md)。

## 14. 项目来源与致谢

ChinaStory Agent 在 AnyClaw Agent 框架基础上进行领域化改造与扩展。AnyClaw 提供了 Agent、工具注册、模型接入和 CLI 等基础能力；ChinaStory 的 evidence-grounded workflow、国际传播 Skill、内容门控与评价体系属于本项目的领域化建设。

许可证与署名要求以 [LICENSE.txt](LICENSE.txt) 为准。
