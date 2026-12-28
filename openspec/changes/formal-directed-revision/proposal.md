# Proposal: Formal directed revision closure (S1-4A)

## Why

S1-3B 已完成真实 Evaluation API 验收，但 EvaluationResult 的维度问题、正文定位与修改建议尚未形成 Generation Skill 可执行的受控修订闭环：旧 P0.7 `RevisionLoopRunner` 仅编译 `revision_suggestions` 单一字段，且使用 Legacy Evaluation。S1-4A 在既有 `ContentVersionStore`、正式 Evaluation、Generation Skill 与模型工厂之上补齐「可信 Revision Input → 结构化 Revision Plan → 定向修订 → 新 ContentVersion → 正式重新评价」闭环，不重建版本/评价/修订框架。

## What Changes

- 修正 S1-3B 门禁契约：问句返回 `NOT_APPLICABLE` 但遗漏 `claim_class` 时不再自动归类为 `NON_FACTUAL_EXPRESSION`，保留 `PENDING_VERIFICATION` 阻断。
- 新增 `api/revision_input.py`：从 canonical Store 读取并交叉校验当前正式 target ContentVersion、EvaluationResult + EvaluationAuditStore、任务/Plan/受众/语言/平台/体裁、母稿实际正文、canonical EvidencePack、Claim 快照、Part 1 PASS、原稿 SHA-256、Rubric 版本；拒绝过期/跨任务/错误版本/Part 1 阻断评价。
- 新增 `api/revision_plan.py`：合并 `dimensions[].problems / evidence_spans / revision_suggestion / priority_issues / revision_suggestions`，校验全部 span 精确匹配，输出结构化 target / priority / preserve / protected facts。
- 新增 `tools/revision_gen.py`：复用模型工厂、Generation/Transcreation Skill 加载、JSON Mode、输出校验与脱敏诊断；生成定向修订并执行确定性事实保护（禁止删除/改写关键事实、新增数字/专名/引语或未经验证采用评价建议中的文化解释）。
- 新增 `api/formal_revision.py` / `api/revision_store.py`：创建新 ContentVersion（不覆盖原稿）、记录父版本/母稿/评价/Plan/EvidencePack/修订元数据；重新执行正式 Claim Extraction、Evidence Association 与正式评价（Part 1 门禁 → Part 3）；保存修订前后两个独立 EvaluationResult 与六维对比/问题解决/事实变化记录；修订失败回滚新版本，不改变原稿和原评价；执行上限默认 1 轮、硬上限 3 轮。
- 扩展 `ContentVersion` 可选 `revision_of_evaluation_id` / `revision_metadata`；新增 `RevisionRecordStore` sidecar；新增 `POST /api/revisions/run`、`GET /api/revisions/{revision_id}`（`extra=forbid`，默认 `REVISION_ENABLE_LIVE!=1` 返回 503，不发起真实调用）。
- 不修改 Skill/Rubric 方法正文、前端、知识库、Neo4j；不实施 Fact Lock、Gate C 或人工批准；不新增总分/权重/通过阈值。

## Capabilities

### Modified Capabilities

- `china-story-evaluation`：新增可信 Revision Input、结构化 Revision Plan、定向修订生成、新版本与重新评价闭环、循环上限与失败回滚要求。

## Impact

- 新增：`api/revision_input.py`、`api/revision_plan.py`、`api/formal_revision.py`、`api/revision_store.py`、`tools/revision_gen.py`、`tests/test_formal_revision.py`、`tests/fixtures/s1_3b_tea_live_replay.json`、本 Change。
- 修改：`api/formal_evaluation_part1.py`（问句分类契约）、`api/schemas.py`（ContentVersion 修订 provenance 可选字段）、`api/versioning.py`（透传修订字段）、`api/main.py`（修订 HTTP 接口与 live gate provider）、`scripts/run_offline_tests.py`（关闭 `REVISION_ENABLE_LIVE`）、`tests/test_formal_evaluation_skill.py`（新增 1 项契约测试）。
- 仍为单进程内存 Store；本轮真实模型调用 0、Neo4j 调用 0；未 commit/push/archive。
