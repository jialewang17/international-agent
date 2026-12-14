# 旧 SPEC v2.1 → OpenSpec 能力规范映射（迁移评估）

> 状态：**迁移已完成（2026-12-01）**；OpenSpec v1 与旧 SPEC 原文均已归档，未修改业务代码
> 对照对象：
> - 旧版总规范原文：`docs/history/spec-archive/SPEC-国际传播智能体_v2.1_现阶段统一规范.md`（根路径保留兼容 stub）
> - 新规范基线：[`openspec/specs/`](https://github.com/jialewang17/international-agent/tree/main/openspec/specs)（远程 main，13 个 capability）
> - 第一次变更归档：[`openspec/changes/archive/2026-12-01-chinastory-agent-v1/`](../openspec/changes/archive/2026-12-01-chinastory-agent-v1/)
> - 语义校正归档：[`openspec/changes/archive/2026-12-01-correct-gate-semantics/`](../openspec/changes/archive/2026-12-01-correct-gate-semantics/)
> - 实现状态权威：`docs/IMPLEMENTATION_STATUS.md`

## 1. 结论

OpenSpec 不是另起一套架构，而是把 v2.1 总规范拆成 13 个可验收的 capability 行为规范。自 2026-12-01 起，它是**行为规范**的维护入口；旧 SPEC 作为拆分来源归档保留：

1. `chinastory-agent-v1` 已于 **2026-12-01 归档**，13 份 `specs/` 通过 `openspec validate --specs --strict`（13/13）。
2. 旧 SPEC 中仍有一批内容没有对应的 capability：项目定位与立项约束、MVP 优先级、核心数据对象目录、全局 TBD 参数、仓库规范文件关系、API/架构契约。
3. 新规范只回答“系统应该表现成什么样”；当前实现到哪一步仍以 `docs/IMPLEMENTATION_STATUS.md` 为准。

**现行口径**：OpenSpec 作为行为规范入口；旧 SPEC 原文逐字节保存在 `docs/history/spec-archive/`，根路径保留兼容 stub；架构文档继续作为架构参考，不当规范删除。

## 2. 旧 SPEC 章节 → capability

| 旧 SPEC 章节 | 对应 capability | 覆盖度 | 说明 |
|---|---|---|---|
| §0 为什么替换旧 SPEC | proposal / design | 部分 | 迁移理由在 proposal 的 Why，不在 capability |
| §1 项目定位 | 全部 capability 的上下文 | 部分 | 新规范不重复写定位，保留在 README 与旧 SPEC |
| §2 项目需求与设计依据 | `research-validation` | 部分 | 立项书、代码起点、PRD 依据未单列 |
| §2.1 立项书最高约束 | — | **缺口** | 项目约束仍只在旧 SPEC |
| §2.2 已有代码与成果 | `docs/IMPLEMENTATION_STATUS.md` | 非规范 | 实现状态不属于行为规范 |
| §2.3 团队研究设想 | `research-validation` | 部分 | 研究设想的方法细节仍在旧 SPEC/研究文档 |
| §2.4 老师 PRD | 全部 capability 的来源 | 非规范 | PRD 原文不复制进 specs |
| §2.5 用户研究 | `research-validation` | 部分 | 访谈计划与问题清单未逐条迁移 |
| §2.6 对照实验 | `research-validation` | 部分 | 只保留实验口径，不保留旧章节的全部参数 |
| §3 Primary User | `story-workflow` | 部分 | 用户假设未单列 capability |
| §4 Context Model（Stable/Task/Dynamic） | `story-workflow` | 是 | 三层分离与任务上下文已覆盖 |
| §5.1 Define | `story-workflow` | 是 | 任务上下文、阶段推进、拒绝乱序 |
| §5.2 Ground | `evidence-grounding` | 是 | EvidencePack、Claim 映射、引用范围、充分性 |
| §6 Knowledge Graph / Graph RAG | `knowledge-graph` | 是 | Schema、只读读取、对照实验、资料库边界 |
| §7.1 Claim–Evidence | `evidence-grounding` | 是 | Claim→EvidenceSpan→Source |
| §7.2 Evidence Conflict | `evidence-conflict` | 是 | 冲突类型、人工裁决、结构化状态 |
| §8 Human Gates | `human-gates` | 是 | Gate A/B/C 触发条件与阻断行为 |
| §9 Risk Policy（Green/Yellow/Red） | `human-gates` | 部分 | 风险分级保留，具体阈值仍 TBD |
| §10 Plan | `cross-cultural-planning` | 是 | 多方向、版本、受众变量、反馈修订 |
| §11 Create（Master → Transcreation） | `content-creation` | 是 | 中文母稿、再创作、术语一致性、Legacy 边界 |
| §12 Revise & Audit / Fact Lock | `fact-lock-revision` | 是 | Fact Lock、允许改稿、新 Claim、漂移与审计 |
| §13 Evaluation Framework | `china-story-evaluation` | 是 | Part 1/2/3、人工复核、再评价循环 |
| §14 Rubric 研究与版本迭代 | `china-story-evaluation` | 部分 | Rubric 文件与权重仍由 `eval/` 维护 |
| §15 Approve | `human-approval` | 是 | 状态流转、批准记录、版本绑定 |
| §16 评论理解与回复 | `comment-assistance` | 是 | 风险识别、有据回应、辅助优先级 |
| §17 当前 vs 目标状态 | `docs/IMPLEMENTATION_STATUS.md` | 非规范 | 新规范不维护实现状态表 |
| §18 MVP 优先级（P0/P1/P2） | — | **缺口** | 路线图与优先级仍只在旧 SPEC |
| §19 用户研究计划 | `research-validation` | 部分 | 方法保留，具体访谈材料未迁移 |
| §20 核心实验（6 组） | `research-validation` | 部分 | 对照/消融/Fact Lock/叙事/校准/Revision 口径保留 |
| §21 前端展示原则 | `workbench-visibility` | 是 | 创新链、阶段状态、LIVE 与未接入区分 |
| §22 核心数据对象 | 多个 capability 交叉 | **缺口** | 对象目录与关系图没有独立 capability |
| §23 当前不应写死的参数 | `human-gates` / `china-story-evaluation` | 部分 | 阈值仍 TBD，但全局参数清单未迁移 |
| §24 仓库规范文件关系 | 本文档 / README | **缺口** | 需要新的规范层级说明 |
| §25 一句话定位 | README | 非规范 | 保留在 README |

## 3. capability → 旧 SPEC 来源

| # | capability | 主要旧 SPEC 来源 | 新规范补充的内容 |
|---|---|---|---|
| 1 | `story-workflow` | §3、§4、§5.1 | 阶段乱序拒绝、计划版本过期、Create 未接线显式失败 |
| 2 | `evidence-grounding` | §5.2、§7.1 | 句子级 Claim 边界、未知引用剔除、关键 Claim 缺证据 |
| 3 | `evidence-conflict` | §7.2 | 数字/新旧资料冲突、禁止自动裁决、结构化审计状态 |
| 4 | `human-gates` | §8、§9 | Gate C 缺记录/有效记录、Green/Red 场景 |
| 5 | `cross-cultural-planning` | §10 | 避免刻板印象、计划越界引用 |
| 6 | `content-creation` | §11 | 术语一致性、Legacy 独立生成边界 |
| 7 | `fact-lock-revision` | §12 | 未审核不得锁定、事实漂移、版本差异审计 |
| 8 | `china-story-evaluation` | §13、§14 | 不以总分替代分层、证据不足不伪造维度分、Rubric TBD |
| 9 | `knowledge-graph` | §6 | 未接入状态明确、不预设 Graph RAG 有效 |
| 10 | `human-approval` | §15 | 不得自动批准、批准与版本绑定 |
| 11 | `workbench-visibility` | §21 | DEMO 标识、LIVE 与未接入区分 |
| 12 | `comment-assistance` | §16 | 高风险评论识别、禁止无据回应 |
| 13 | `research-validation` | §2.3、§2.5、§2.6、§19、§20 | 访谈不证明方案有效、实验不预设结论、逐维校准 |

## 4. 七类未迁移内容的最终归属

原则：**原文逐字节保存在归档，未迁入 OpenSpec 的有效约束继续有效，不视为废弃**。下表只记录归属与维护位置，不复制原文。

| # | 类别 | 原 SPEC 位置 | 当前保留位置 | OpenSpec 是否覆盖 | 后续维护位置 | 状态 |
|---|---|---|---|---|---|---|
| 1 | 项目定位与立项约束 | §1、§2.1、§2.4 | `docs/requirements/ChinaStory_Agent_PRD.md`；`README.md` §1；归档 SPEC | 部分（只作为 capability 上下文，不重复立项约束） | PRD、立项材料 | 已保留 |
| 2 | MVP 优先级（P0/P1/P2） | §18 | 归档 SPEC §18；`docs/IMPLEMENTATION_STATUS.md` §10；`docs/architecture/CLAIM_AUDIT_ROADMAP.md`（仅 Claim 线） | 否（路线图不属于行为规范） | 开发任务与路线图；当前无独立路线图文件，原文保留在归档与 STATUS | 部分保留，缺独立路线图 |
| 3 | 核心数据对象 | §22 | `docs/CHINASTORY_AGENT_ARCHITECTURE_v2.1_CN.md`；`api/schemas.py`；归档 SPEC §22 | 部分（对象散落在各 capability，无统一目录） | 架构文档、数据契约/Schema | 部分保留，缺统一对象目录 |
| 4 | 全局 TBD 参数 | §23 | 归档 SPEC §23；`docs/IMPLEMENTATION_STATUS.md` §10；OpenSpec 的 TBD Scenario（Gate/Rubric 等） | 部分（只保留“不得写死”的边界，未列全量清单） | 待确认事项清单；当前无独立文件，原文保留在归档 | 部分保留，缺独立清单 |
| 5 | 仓库规范文件关系 | §24 | `docs/README.md`；`docs/SPEC_MIGRATION_MAP.md`；`openspec/config.yaml` | 是（OpenSpec 结构 + 本文档） | `docs/README.md` | 已覆盖 |
| 6 | API 与架构契约 | §5、§22、§24 及架构文档 | `docs/CHINASTORY_AGENT_ARCHITECTURE_v2.1_CN.md`；`docs/FRONTEND.md`；OpenAPI/`api/schemas.py` | 否（capability 只写行为，不写接口字段） | 架构文档、Design 文档、现有 Schema | 已保留，规范不替代 |
| 7 | 持久化与鉴权边界 | §17、§22 及工程限制 | `docs/CHINASTORY_AGENT_ARCHITECTURE_v2.1_CN.md`；`docs/IMPLEMENTATION_STATUS.md` §9；OpenSpec design 的 Non-Goal | 仅边界（明确“未实现”，不定义方案） | 架构文档、后续开发规范 | 已保留为边界，方案未定 |

说明：

- “当前保留位置”均引用已有文档；本轮没有为同一内容新建重复文件。
- 第 2、3、4 类虽然缺独立目录/清单，但原文与约束仍在归档中有效；后续建立路线图、数据契约或待确认清单时，应以归档原文为准，不得删改。
- 第 6、7 类本就不应由行为 capability 承担；OpenSpec 只定义“系统应表现成什么样”，接口字段、存储与鉴权方案仍在架构/Design 文档。

### 4.1 关键行为约束覆盖核对

| 旧 SPEC 约束 | OpenSpec 位置 | 结论 |
|---|---|---|
| Gate A 在 Plan 后联合确认 | `human-gates`、`story-workflow` | 已校正 |
| Gate B 自动执行并绑定 revision + evidence | `human-gates`、`story-workflow` | 已校正 |
| Gate C 精确绑定 task/content_version/evaluation | `human-gates`、`human-approval` | 已校正 |
| Gate C 必须有人工批准记录 | `human-gates`、`human-approval` | 已覆盖 |
| Plan 版本一致性/确认版本过期 | `story-workflow` | 已覆盖 |
| 批准与内容版本绑定 | `human-approval` | 已覆盖 |
| Claim–EvidenceSpan–Source 可追溯 | `evidence-grounding` | 已覆盖 |
| 证据冲突与人工裁决 | `evidence-conflict` | 已覆盖 |
| Fact Lock / Fact Drift | `fact-lock-revision` | 已覆盖 |
| Create 未接线时显式失败 | `story-workflow`、`content-creation` | 已覆盖 |
| KG 未接入 Ground 的边界 | `knowledge-graph` | 已覆盖 |
| 不把演示/LIVE 混为一谈 | `workbench-visibility` | 已覆盖 |

未发现旧 SPEC 的关键行为约束被 OpenSpec 遗漏，因此本轮没有向 capability 规范添加新业务要求。

## 5. 新规范相对旧 SPEC 的增量

- 每条 Requirement 配 Scenario，变成可验收的行为契约；旧 SPEC 多为原则描述。
- 明确写入“Create 未接线显式失败”“KG 未接入 Ground”“DEMO 标识”等实现边界，降低过度宣称风险。
- 把 Evidence Conflict、Fact Lock、Human Approval、Workbench Visibility、Research Validation 拆成独立能力，便于后续逐项验收。
- 后续变更流程改为 proposal → specs → design → tasks，禁止直接改主 specs。

## 6. 已执行的迁移

1. 从远程 `ab9a335` 取得 OpenSpec 全部 33 个文件；本地 `origin/main` 尚未同步该提交。
2. 13 个 capability 通过 `openspec validate --specs --strict`（13 passed, 0 failed）；`chinastory-agent-v1` 通过 change 校验。
3. 执行 `openspec archive chinastory-agent-v1 -y`，归档为 `openspec/changes/archive/2026-12-01-chinastory-agent-v1/`；主 specs 已同步（+0/~0/−0）。
4. 旧 SPEC 逐字节归档到 `docs/history/spec-archive/`（SHA-256 `99dbf7aa…`），根路径改为兼容 stub。
5. 更新 README、`docs/README.md`、`docs/history/README.md`、`docs/VERSIONING.md` 的规范入口与口径。
6. 第 4 节的 7 类缺口仍需后续决定归属；`AGENT.md` 与 `api/main.py` 的旧路径仍指向兼容 stub，未改代码。

## 7. 本轮边界

- 新增 `openspec/` 全部 33 个文件并完成归档；移动旧 SPEC 原文到历史目录；更新 spec 相关索引文档。
- 未修改业务代码；`AGENT.md`、`api/main.py` 的旧路径未改（指向根目录兼容 stub）。
- 未提交 Git、未合并远程；本地 `origin/main` 仍记录 `0e90784`，远程 main 已到 `ab9a335`。

## 8. 2026-12-01 语义校正（S0-12）

通过独立 change `correct-gate-semantics` 修正，归档于 `openspec/changes/archive/2026-12-01-correct-gate-semantics/`：

| capability | 修正 |
|---|---|
| `human-gates` | Gate A 移到 Plan 后；Gate B 自动执行/绑定/不默认通过；SUFFICIENT 边界；Gate C 三元绑定 |
| `story-workflow` | Define 不等于 Gate A；Plan 新版本使 Gate A 与旧 Gate B 失效 |
| `cross-cultural-planning` | Plan 修订使确认与旧 Gate B 失效 |
| `human-approval` | 服务端记录、三元绑定、进程内 vs 数据库持久化边界 |
| `china-story-evaluation` | P0 = Part 1 + Part 3 基础；Part 2 = P1；完整目标仍为 1/2/3 |

旧 `chinastory-agent-v1` 归档原文未改写；本次校正作为第二个归档记录保留差异与理由。
