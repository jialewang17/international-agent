# Tasks: 评价入口一致性与正式评价写入回滚（S1-5A）

- [x] 1.1 核对原树 `D:\dachuang\S1-1A-worktree` 基线（5156 文件）与两个探针 `--expect baseline`，记录修复前复现（`--expect fixed` 在原树失败）
- [x] 1.2 列出受影响接口与调用方：`POST /api/evaluations/run`（`api/main.py`，仅测试调用，前端无调用方）、`GET /api/evaluations/{id}`、`api/formal_revision.py` 修订后评价路径；相关活动规范为 `formal-evaluation-skill` 与 `formal-claim-association`
- [x] 2.1 在树外新建完整副本（5156 文件）并校验基线
- [x] 2.2 `bound_revision_evaluation_id()`：识别修订标记，来源字段缺失/矛盾 fail-closed，`master_ref` 不算修订
- [x] 2.3 `POST /api/evaluations/run` 在解析上下文后、调用 provider 前返回 409 `REVISION_EVALUATION_BOUND`，提示以 GET 读取原评价
- [x] 3.1 `commit_formal_evaluation()`：结果 → 审计顺序写入，失败按 `put_new_tracked` 的 undo 逆序撤销，仅撤销本次新建对象
- [x] 3.2 错误映射：`EvaluationStoreError` → 409 `EVALUATION_WRITE_CONFLICT`；其他异常 → 500 `EVALUATION_WRITE_FAILED`；日志脱敏
- [x] 3.3 `GET /api/evaluations/{id}` 与写入共用同一把锁，回滚期间的并发读取另见 7.2；锁不覆盖裁判调用
- [x] 4.1 `tests/test_s1_5a_evaluation_entry_consistency.py`：首稿/master 正常评价、绑定子版本 409 且零写入零裁判、GET 读回原结论、阻断结论不可翻案、两轮修订首末子版本均绑定、来源字段四种异常 fail-closed、受保护事实列表可重建
- [x] 4.2 `tests/test_s1_5a_evaluation_write_rollback.py`：审计写前/写后失败均零残留、结果写失败无审计残留、成功写入配对、并发首稿评价无孤立结果、失败不影响既有记录
- [x] 5.1 副本上两个探针 `--expect fixed` 通过、`--expect baseline` 历史记录保留
- [x] 5.2 副本全量离线回归（原基线 1430 项 + 新增 17 项）
- [ ] 5.3 OpenSpec CLI 严格校验：本机无 `openspec` 可执行文件（PATH 与 `node_modules/.bin` 均无），未执行
- [x] 6.1 复核原树未被修改（`check_tree.py`）
- [ ] 6.2 回传 `S1-5A_REVIEW.zip`、`.zip.sha256`、`00_REPORT.md`、`01_UNRESOLVED.md`

## FIX1 隔离验证

- [ ] 7.1 检查父稿、子稿、逐轮来源、两份评价与子稿审计，验证仅剩父版本引用的异常
- [ ] 7.2 验证锁覆盖撤销结束、结果写后故障、ID 冲突及六个并发重复请求
- [ ] 7.3 记录新增专项修复前后结果、原有专项、两份探针、完整离线测试、基线复核与 CLI 状态
