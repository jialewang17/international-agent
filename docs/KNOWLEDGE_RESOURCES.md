# 知识资源索引（以仓库实际文件为准）

> 本文件回答“知识在哪里、代码怎么读、哪些已接入、哪些还没接”。
> 最后核对：2026-12-01（S0-7），对应 `integration/s0-5` 合并分支。
> 不以预期架构描述代替实际实现；未接入的部分明确标注。

## 1. Obsidian 文化资料库

| 项 | 实际值 |
|---|---|
| 路径 | `obsidian-vault/` |
| 笔记 | **4640 篇 Markdown**（`find obsidian-vault -name '*.md' \| wc -l`） |
| 本地文件总数 | 4648（4640 md + 6 个 `.obsidian/*.json` + 2 个 `.gitkeep`） |
| Git 跟踪数 | **4646**；`workspace.json`、`trust-author.json` 已按本地配置取消跟踪（文件仍在本地） |
| 目录 | `01 主题`、`02 传承人`、`03 政策法规`、`04 门类`、`05 泉州`、`06 文化地图`、`07 跨文化`、`08 对外交流`、`10 国家级名录` 等 |
| 链接方式 | Obsidian 双链 `[[笔记名]]` 与相对链接；不是 HTTP 链接 |
| 读取方法 | 文件系统检索（`rg` / Glob）或 Obsidian 客户端打开；**代码中没有读取该目录的模块** |

**边界**：它是人工维护的文化知识与内部链接库，**没有与 Ground 自动同步，也不是当前检索源**。修改笔记不需要重建索引，也不会自动改变生成结果。

## 2. 本地运行知识库（Ground 实际使用）

| 路径 | 内容 | 是否进入运行 |
|---|---|---|
| `knowledge/diplomacy/evidence.json` | 按 category 组织的证据条目（标题、来源、陈述等） | **是**，Ground/独立生成的主数据源 |
| `knowledge/diplomacy/*.md`（culture/food/sports/…） | 分类知识长文与口径参考 | 人工参考；代码不解析 |
| `knowledge/diplomacy/CHROMA.md` | Chroma 构建说明 | 可选索引说明 |
| `knowledge/personas.yaml` | 身份 / 语气 / 国家画像 | **是**，`build_persona` 读取 |
| `knowledge/content_formats.md`、`genre_format_map.md`、`format_examples.md` | 体裁 / 格式对照 | 方法参考；部分被 Skill 引用 |
| `knowledge/storytelling_framework.txt`、`writing_methodology.txt` | 写作方法 | 方法参考 |
| `knowledge/longform_corpus/catalog_100.json` | 长文语料目录 | 研究数据，不进入运行 |
| `knowledge/intangible_heritage/*.md` | 非遗分类资料 | 人工参考 |
| `knowledge/diplomacy/chroma_db/` | 本地向量库（若已构建） | 可选；`scripts/build_chroma_kb.py` 生成，Git 忽略 |

加载入口：`tools/kb_local.py` 的 `_load_evidence()` / `_load_personas()`；缺文件时返回空结构，不伪造。

## 3. Ground 检索调用路径（当前真实链路）

```text
POST /api/story-tasks
  → api/story_router.py
  → api/ground_service.py:run_ground(topic, user_materials, audience…)
      ├─ tools/user_materials.py:normalize_user_materials
      ├─ tools/kb_local.py:guess_categories
      ├─ tools/kb_local.py:retrieve_statements(categories, query)   # 读 evidence.json
      ├─ tools/user_materials.py:merge_evidence                     # 用户资料优先
      └─ api/evidence_adapter.py:build_evidence_pack                # canonical EvidencePack
```

- 证据状态固定 `NOT_EVALUATED`；Ground 不判断“事实已核验”。
- 同一输入 → 同一 `evidence_pack_id`（内容寻址）。
- 独立生成 `POST /api/posts/generate` 走同一检索/对齐链路，但**不消费** Story Task 的 Plan/EvidencePack。
- 目标：`ground_service.py` 顶部注释与 `run_ground`。

## 4. Neo4j 苏绣图谱（历史验证，未接入 Ground）

| 项 | 实际值 |
|---|---|
| Reader | `api/kg_suzhou_reader.py`（只读，driver 由调用方注入） |
| 图版本 | `GRAPH_CASE_ID = "suxiu-mini-v1"`，所有查询按 `case_id` 固定 |
| 根节点 | `ROOT_ENTITY_ID = "sx:suxiu"`，最大 3 跳 |
| Schema | `CulturalElement -[*0..3]- CulturalElement`；`Claim -[:ABOUT]-> CulturalElement`；`Claim -[:SUPPORTED_BY]-> EvidenceSpan -[:FROM_SOURCE]-> Source` |
| 查询 | 参数化 Cypher（`GRAPH_RECORDS_QUERY`），READ 访问模式，`LIMIT ≤ 40` |
| 来源白名单 | `www.ihchina.cn`、`dfzb.suzhou.gov.cn`；越界视为数据错误，不扩权 |
| 启用主题 | 仅“苏绣 / 苏州刺绣 / suzhou embroidery / su embroidery”，其他主题直接返回空，不打开会话 |
| 凭据 | **仓库中没有连接工厂与 `NEO4J_*` 读取代码**；需要调用方传入已认证 driver |
| 历史图谱规模 | **120 个节点、157 条关系、39 项 Claim**（历史查询与交付记录，非当前仓库内实时数据） |
| 验证状态 | KG-1A 离线 50 项测试；KG-1B 真实 AuraDB **未执行**（缺凭据） |
| 报告 | `KG1A_SUZHOU_GRAPH_READER_REPORT.md`、`KG1A_FINAL_PROVENANCE_REPORT.md`、`KG1B_AURA_READONLY_REPORT.md`（仓库外） |

**边界**：克隆 GitHub 只得到读取代码与测试，**不包含 Neo4j 数据库数据、导入脚本或导出文件**；这些属于外部交付物，当前仓库未提供，需负责人补充。图谱**没有进入 Ground 生产链路**。

**两件不同的事**：负责人此前通过 HTTP API 查询图谱成功，只能说明查询端点/数据在当时的服务环境中可用；这**不等于** `api/kg_suzhou_reader.py` 已完成正式 Driver 接入验收（KG-1B 仍未执行）。前者是历史查询记录，后者是代码接入状态。

## 5. Generation（六体裁）

| 层 | 路径 |
|---|---|
| 主 Skill | `skills/china-story-generation/SKILL.md` |
| 六体裁方法卡 | `skills/china-story-generation/references/genres/{post,news,feature,indepth,script,faq}.md` |
| 步骤契约 | `skills/china-story-generation/references/step-contracts.md`（C00–C06） |
| 代码入口 | `tools/story_post_gen.py:run_story_post_generation` / `generate_china_story_post` |
| 路由与契约 | `tools/genre_router.py`、`utils/genre_contracts.py` |
| 严格加载 | `utils/skill_registry.py:load_required_skills` + `config/skills.yaml` |
| 步骤审计 | `utils/step_audit.py`；结果字段 `step_audit` |

当前 `run_story_post_generation` 是**独立单次生成（Legacy）**：不产出 NarrativePlan，Gate A/C 为 `n/a`，Gate B 仅主题-证据对齐预检；`step_audit` 的 COMPLETE 只表示生成子流程完成，不代表事实核验或正式批准。

## 6. Evaluation（三层边界）

| 层 | 规范 / 代码 | 实际状态 |
|---|---|---|
| Part 1 事实/证据 | `api/evaluation_part1.py`、`api/evaluation.py` | 已接入 `/api/evaluations/run`；Claim 覆盖、零 Claim 阻断 |
| Part 2 外部评测 | `eval/CHINASTORY_EVALUATION_PIPELINE_SPEC_v1.2_CN.md` 中的规划 | **未实现** |
| Part 3 质量评价 | `api/evaluation_part3.py`、`eval/CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1.md` | 模块存在，`judge=None` → `INSUFFICIENT_CONTEXT`；新增 `evaluate_part3_with_audit` 只是伴生审计 |
| 步骤契约 | `skills/china-story-evaluation/references/step-contracts.md`（E00–E05） | E05 的 `backend_schema_check=pending_backend` |

`api/evaluation.py` 在 Part 1 非 `PASS` 时直接返回阻断，不调用 Part 3/judge。子流程审计完成 ≠ 后端完整 Schema 验证 ≠ 正式 Evaluation 接入完成。

## 7. 文化事实、Evidence、Source、Claim 的关系

```text
knowledge/*（人工资料） + 用户资料
        │ retrieve_statements
        ▼
Evidence row {statement, source, category, source_type, …}
        │ build_evidence_pack（内容寻址）
        ▼
EvidencePack {evidence_id → Source/statement}
        │ Claim 提取（句子级）
        ▼
Claim {claim_id, text, evidence_ids} ── Coverage 词面映射 ──> ContentVersion 正文
```

- `Source` / `EvidenceSpan` / `Claim` 的字段与 ID 规则在 `api/evidence_adapter.py`、`api/claim_store.py`、`api/source_text_index.py`。
- Claim 是句子级、`spans=[]`；Coverage 只做词面映射，不做语义支持判断。
- 任何“证据覆盖 PASS”都不等于事实为真。

## 8. Agent 如何阅读这些资料

1. **按目录检索**：`rg "<关键词>" knowledge docs/chinastory_v6.1 obsidian-vault`，或按分类直接打开 `knowledge/diplomacy/*.md`；查文化笔记时直接 `rg "苏绣" obsidian-vault/`，无需构建索引。
2. **按索引读**：本文件、`knowledge/diplomacy/README.md`、`docs/README.md`、`docs/submission/README.md`。
3. **按代码入口读**：Ground 从 `run_ground` 追到 `retrieve_statements`；生成从 `run_story_post_generation` 追到 Skill 加载与 `step_audit`。
4. **按来源字段读**：证据行保留 `source` / `source_title` / `source_type`；没有来源的记录不应当作可引用事实。
5. **Obsidian**：用客户端或普通文本编辑器打开 `obsidian-vault/`，`[[双链]]` 需 Obsidian 解析，代码不会自动展开。

## 9. 接入状态矩阵

| 资源 | 已接入 | 独立验证 | 待接入 / 待核实 |
|---|---|---|---|
| `knowledge/diplomacy/evidence.json` | ✅ Ground / 独立生成 | — | 内容更新流程 |
| `knowledge/personas.yaml` | ✅ 生成 persona | — | — |
| `obsidian-vault/` | ❌ | 人工维护 | 与 Ground 的同步机制（未设计） |
| Chroma（可选） | ❌ 默认不启用 | 构建脚本存在 | 生产检索 |
| Neo4j 苏绣图谱 | ❌ 未进 Ground | ✅ Reader 离线测试 | 真实 AuraDB 连接、数据交付 |
| 六体裁 Skill + C00–C06 | ✅ 独立生成 | ✅ 40 项 P0 测试 | 正式 Story Task Generation |
| E00–E05 审计 | ⚠️ 伴生字段 | ✅ 21 项测试 | 正式 Evaluation 接入 |
| C06 母稿/目标稿一致性 | ❌ | — | 当前只有单语独立草稿，没有中文母稿及跨文化再创作版本链路 |
| Part 1 | ✅ `/api/evaluations/run` | ✅ 离线 | — |
| Part 2 / Part 3 judge | ❌ | 模块/规范存在 | 评价器与接线 |

## 9.1 已知审计边界

- 真实模型 SDK 抛异常时，`_llm_text` 的异常会在 C03 之后、C04 记录之前向上抛出；此时 `step_audit` 只记录到 C03，C04/C05/C06 为 `NOT_RUN`，属于**待完善**边界（不影响“异常不得当成功”的约束）。
- C06 的 `master_target_consistent` 固定为 `NOT_APPLICABLE`：当前只有单语独立草稿，**没有**完整中文母稿与跨文化再创作版本链路。
- `COMPLETE` 只代表生成子流程完成，不代表事实核验、正式 Gate 或人工批准。

## 10. 第三方语料与授权限制

| 路径 | 限制 |
|---|---|
| `docs/corpus/nfzm_ocr/` | 《南方周末写作课》扫描件 OCR；目录 README 明确“勿对外发布、勿整书入库公开仓库” |
| `docs/corpus/讲好中国故事_官媒长文语料库_约100篇.docx` | 官媒长文汇编，授权范围未见书面说明 |
| `docs/corpus/longform_fetched.jsonl`、`post/`、`script/` | 抓取正文与派生样例，公开范围待确认 |

以上文件**未删除、未改写**；公开发布前需负责人确认，必要时移出公开仓库或转私有。知识库正文不在清理范围内。
