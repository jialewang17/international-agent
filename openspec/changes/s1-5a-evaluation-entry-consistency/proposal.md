# Proposal: 评价入口一致性与正式评价写入回滚（S1-5A）

## Why

S1-4C 集成后，正式评价存在两条入口：`POST /api/revisions/run`（`api/formal_revision.py`，向 Part 1 传 `protected_fact_claims` 与 `after_part1=True`）与 `POST /api/evaluations/run`（`api/main.py`，两者均未传）。同一已绑定正式评价的修订子版本若再次经普通入口评价，会得到一次"没有原事实保护"的 Part 1 结论，可能把 `PARTIALLY_OMITTED` 的阻断结论翻成 `PASS`，并产生第二条结果记录，违背"修订稿受原事实约束"的既有契约。同时 `api/main.py` 的正式分支先写 `EvaluationResultStore` 再写 `EvaluationAuditStore`，审计写失败时返回 500 但结果已落库，形成"有结果无审计"的不一致状态。

## What Changes

- 修订绑定判据使用目标稿父版本、来源评价和修订元数据识别修订，按对应轮次核对父稿来源评价、子稿绑定评价与子稿审计。缺失或冲突返回 `REVISION_SOURCE_INCOMPLETE`。
- `POST /api/evaluations/run` 正式分支在解析上下文之后、调用裁判之前拒绝已绑定修订子版本：HTTP 409，`detail.code = REVISION_EVALUATION_BOUND`，返回 `evaluation_id`/`revision_id` 提示以 `GET /api/evaluations/{id}` 读取原评价；不产生结果、审计或裁判调用。
- 新增 `commit_formal_evaluation()`：在同一把写锁内按"结果 → 审计"顺序调用既有 `put_new_tracked`，任一失败释放锁前按 `undo` 逆序精确撤销本次新建对象；`EvaluationStoreError` → 409 `EVALUATION_WRITE_CONFLICT`，其他异常 → 500 `EVALUATION_WRITE_FAILED`。
- `GET /api/evaluations/{id}` 在同一把锁内读取结果与 sidecar，避免读到未完成的组合；写锁不覆盖裁判调用。

## Capabilities

### Modified Capabilities

- `china-story-evaluation`：新增"修订子版本单一评价入口绑定"与"正式评价写入原子回滚"两项契约。

## Impact

- 修改：`api/main.py`（绑定判据、409 拒绝、原子提交、GET 读取一致）。
- 新增：`tests/test_s1_5a_evaluation_entry_consistency.py`、`tests/test_s1_5a_evaluation_write_rollback.py`、`tests/test_s1_5a_fix1.py`、本 Change。
- 不变：Part 1 语义与判定、Part 2/Part 3、生成 Skill、评价 Skill、Rubric、体裁、中文母稿、Gate A/B/C 职责、Ground 检索参数与知识库、修订生成与事实守卫、新版本正式复评路径、`GET` 读回语义、首稿/master/legacy 评价路径。
- 不含：Fact Lock Store、补充证据快照与补充检索、新增事实重入 Gate A 规范、独立事实语义裁判、依赖安装、真实模型/Neo4j 调用、Git 写操作、OpenSpec 归档。
