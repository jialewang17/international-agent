# Design: 评价入口一致性与正式评价写入回滚（S1-5A）

## 1. 现状（修复前）

`api/main.py` 的 `POST /api/evaluations/run` 正式分支直接组装 `FormalEvaluationInput` 并调用 `evaluate_formal_content()`，未向 Part 1 传 `protected_fact_claims`，也未设 `after_part1=True`；而 `api/formal_revision.py` 的修订后重评价两者都传。因此同一修订稿经不同入口得到不同 Part 1 结论。写入侧为两条相邻的 `put` 调用，无事务边界。

## 2. 修订版本的评价归属

正式 target 只要存在父版本引用、来源评价字段或修订元数据，就必须核对来源。仅有 master_ref 的首稿保持原路径。逐轮用 revision_id 和当前子版本找到唯一的 iteration，核对轮次、父子版本、两份评价、任务、内容摘要与子稿 Part 1 审计。来源评价属于父版本，绑定评价属于本轮子版本。顶层记录可能指向末轮，禁止按最后一条猜测。

关键引用缺失或冲突返回 409 REVISION_SOURCE_INCOMPLETE。绑定完整时返回 409 REVISION_EVALUATION_BOUND。两个分支均保留原记录。此检查使用服务端已保存的关系，不改变正式修订对新版本的评价。

## 3. 拒绝点位置

在 `resolve_formal_evaluation_context()` 成功之后、`evaluation_judge_provider()` 之前检查，因此：

- 版本/任务/内容哈希等既有校验不被削弱（先执行）；
- 拒绝发生在任何裁判 provider 构造与调用之前，不产生 `Part 1`/`Part 3` 调用、不写结果/审计、不修改版本；
- 返回 409 且 `detail` 携带 `gate=evaluation`、`code=REVISION_EVALUATION_BOUND`、`reason`、`evaluation_id`、`revision_id`、`hint`（以 GET 读取原评价）。

## 4. 原子写入

`commit_formal_evaluation(evaluation_id, outcome)`：

1. 取模块级 `RLock`（`EVALUATION_WRITE_LOCK`），从开始写入持有至提交或撤销结束，绝不包裹裁判调用。
2. `evaluation_result_store.put_new_tracked(outcome.result)` → 得 `undo` 句柄；`evaluation_audit_store.put_new_tracked(evaluation_id, sidecar)` → 得 `undo` 句柄。
3. 任一失败：按 `undo` 逆序回滚，只撤销本次新建对象。
4. 异常映射：`EvaluationStoreError` → 409 `EVALUATION_WRITE_CONFLICT`；其他 → 500 `EVALUATION_WRITE_FAILED`；日志只记异常类型与调用链（`log_exception`），不记消息内容。

`GET /api/evaluations/{id}` 在同一把锁内读取 result 与 sidecar，避免读到"有结果、无审计"的中间态；读路径不写、不受写锁阻塞太久。

## 5. 兼容性

- 新版本正式复评不变：修订流程产出的新版本由 `api/formal_revision.py` 正常评价，绑定其结果，不受本次判据影响。
- 保留的既有行为：首稿、master、legacy 评价；`GET` 只读语义；Part 2 `NOT_CONNECTED` 定位；Part 1/Part 3 判定口径；Gate A/B/C 职责；Ground 检索参数；知识库内容。
- 未纳入本轮（记录为后续）：带完整上下文的"主动重评"独立操作、首稿重复请求策略、历史异常记录治理、Fact Lock Store、补充证据快照与补充检索。

## 6. 残留风险

- 若父版本、来源评价和元数据三类标记全部消失，仅凭版本字段无法识别历史修订。当前不做历史迁移或正文推断。
- 存储为进程内实现，`RLock` 只保护单进程；多进程部署需外部一致性机制，本轮不涉及。
