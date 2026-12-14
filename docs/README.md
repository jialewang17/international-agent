# 文档索引

> 先读根目录 `README.md` 与 [OpenSpec 行为规范](../openspec/specs/)；旧版 v2.1 总 SPEC 已归档，原文见 `history/spec-archive/`。
> 本目录区分**当前有效文档**、**研究/数据材料**与**历史归档**；历史材料不作为当前实现依据。

## 当前有效（按优先级）

| 文档 | 内容 | 维护状态 |
|---|---|---|
| [`KNOWLEDGE_RESOURCES.md`](KNOWLEDGE_RESOURCES.md) | 知识资源索引：Obsidian、Ground 本地库、Neo4j 图谱、生成/评价入口与接入状态 | 每轮核对 |
| [`requirements/ChinaStory_Agent_PRD.md`](requirements/ChinaStory_Agent_PRD.md) | 团队产品需求文档 V1.0 初稿（外部成员维护，原文不改） | 只读 |
| [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md) | 逐模块实现状态、测试证据、技术债务与下一阶段接入点 | 每轮更新 |
| [`VERSIONING.md`](VERSIONING.md) | 包 / API / 规范 / 阶段号 / 计划发布标签的口径 | 稳定 |
| [`SPEC_MIGRATION_MAP.md`](SPEC_MIGRATION_MAP.md) | 旧 SPEC v2.1 → OpenSpec 13 capability 映射、缺口与迁移记录 | 已完成 |
| [`CHINASTORY_AGENT_ARCHITECTURE_v2.1_CN.md`](CHINASTORY_AGENT_ARCHITECTURE_v2.1_CN.md) | v2.1 架构：六阶段、Gate A/B/C、三层 Evaluation | 稳定 |
| [`FRONTEND.md`](FRONTEND.md) | 工作台结构、接口、本地调试与页面入口 | 稳定 |
| [`FRONTEND_REMOTE.md`](FRONTEND_REMOTE.md) | 远程演示（ngrok）与访问注意 | 稳定 |
| [`PIPELINE_LIT_MAP.md`](PIPELINE_LIT_MAP.md) | 流水线各环节的文献与方法依据 | 稳定 |
| [`PIPELINE_OUTLINE_v1.md`](PIPELINE_OUTLINE_v1.md) | 流水线提纲 | 稳定 |
| [`architecture/CLAIM_AUDIT_ROADMAP.md`](architecture/CLAIM_AUDIT_ROADMAP.md) | Claim 审计路线 | 稳定 |
| [`submission/README.md`](submission/README.md) | 运行成果截图索引（LIVE / OFFLINE / DEMO / PROTOTYPE） | 每轮验收更新 |

## 研究、数据与语料

| 位置 | 内容 | 说明 |
|---|---|---|
| [`CHINASTORY_DATASET_DEMO_STRATEGY_v1.md`](CHINASTORY_DATASET_DEMO_STRATEGY_v1.md) | 四层案例（苏绣 / 泉州 / 茶文化 / Conflict）策略 | 研究材料，不进入运行路径 |
| [`corpus/`](corpus/) | 长文语料抓取、清洗脚本、OCR 文本与样例 | **含第三方 OCR / 抓取材料，公开范围待确认**，见下 |
| [`../obsidian-vault/`](../obsidian-vault/) | 4640 篇笔记；本地 4648 个文件，仓库跟踪 4646（2 个本地 Obsidian 配置已取消跟踪） | 人工维护；**未与 Ground 自动同步，也不是当前检索源** |
| [`chinastory_v6.1/`](chinastory_v6.1/) | v6.1 迁移期清单、步骤契约样例与测试计划 | **仍被代码/测试引用**，不可整体删除；目录内部分样例不是可执行测试 |

### `docs/corpus/` 授权提示

`corpus/nfzm_ocr/README.md` 明确写明：OCR 文本来自《南方周末写作课》扫描件，**仅限团队内部蒸馏方法，勿对外发布、勿整书入库公开仓库**。该目录目前仍随仓库公开，属于**公开发布前的待决风险**（处理建议见 `S0-5_REPOSITORY_CLEANUP_REPORT.md`，未擅自删除）。

## 历史归档

[`history/`](history/) 收录已退出运行链路的开发记录、旧规范与早期界面截图，含索引与归档标识：

- `CODE_ALIGNMENT_v2.1.md`、`CODE_REVIEW_v2.1.md`、`RUNTIME_VALIDATION_v2.1.md`
- `DEMO_周四.md`、`FRONTEND_REQUIREMENTS_FROM_MEETING_0822.md`
- `spec-archive/SPEC-国际传播智能体_v1_旧版.md`
- `early-ui-screenshots/`（7 张早期界面截图）
- `README_基线说明.md`（2026-11-02 的团队基线记录，原文保留）

历史材料**不被代码、测试与启动脚本引用**；其中的验收结论只对应当时版本。

## 相关但不在本目录

- [OpenSpec capability specs](../openspec/specs/)：行为规范维护入口（13 个 capability）。
- 根目录 `SPEC-国际传播智能体_v2.1_现阶段统一规范.md`：**兼容入口**（仅说明已归档）；原文逐字节保存在 [`history/spec-archive/SPEC-国际传播智能体_v2.1_现阶段统一规范.md`](history/spec-archive/SPEC-国际传播智能体_v2.1_现阶段统一规范.md)。
- `docs/SPEC_MIGRATION_MAP.md`：旧 §0–§25 与新 capability 的逐项映射、7 类缺口与迁移顺序。
- `eval/CHINASTORY_EVALUATION_PIPELINE_SPEC_v1.2_CN.md`：Evaluation 流水线规范。
- `eval/CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1.md`、`eval/CHINASTORY_EVALUATION_SKILL_SPEC_v1.1.md`：Rubric 与评价 Skill 规范。
- `skills/china-story-generation/`、`skills/china-story-evaluation/`：两套主 Skill 与体裁分册。
