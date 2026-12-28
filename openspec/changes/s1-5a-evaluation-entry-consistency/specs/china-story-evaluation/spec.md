# ChinaStory Evaluation 规范（S1-5A 评价入口一致性与写入回滚）

## ADDED Requirements

### Requirement: 修订子版本单一评价入口绑定

系统 SHALL 保留修订流程为每一正式 target 子版本产生的绑定评价。系统 MUST 在普通评价入口拒绝重复评价。若存在父版本引用、修订来源评价或修订元数据，系统 MUST 依据相应修订记录中唯一匹配该子版本的轮次核对绑定。来源评价属于父稿，绑定评价属于该轮子稿。系统 MUST NOT 按最新记录推断绑定，MUST NOT 将 master_ref 单独视为修订标记。

#### Scenario: 已绑定修订子版本重复调用普通入口

- **WHEN** 客户端对一个已由修订流程评价过的修订子版本调用 `POST /api/evaluations/run`
- **THEN** 系统 MUST 在调用任何裁判之前返回 HTTP 409，`detail.code = REVISION_EVALUATION_BOUND`，并给出该版本的 `evaluation_id` 与 `revision_id`；MUST NOT 新建 EvaluationResult 或审计记录，MUST NOT 改变版本内容与既有评价结论

#### Scenario: 原结论保持可读且不被翻案

- **WHEN** 修订子版本的绑定评价为 `REVISION_PART1_BLOCKED` / `PARTIALLY_OMITTED`，客户端随后调用普通评价入口并读取 `GET /api/evaluations/{evaluation_id}`
- **THEN** 系统 MUST 返回 409 拒绝重评，并且 GET MUST 仍返回原 Part 1 状态（阻断结论不得因普通入口被改为 PASS）

#### Scenario: 首稿、母稿与新修订版本不被误拦

- **WHEN** 对首稿（仅 `master_ref`）、母稿版本，或由修订流程新产生的修订子版本发起评价
- **THEN** 系统 MUST 保持原有行为：首稿与母稿按普通入口正常评价；新修订子版本由修订流程正常评价并产生其绑定评价；既有多轮修订（含 `max_iterations` 两轮）的第一轮与末轮子版本均各自绑定自己的评价

#### Scenario: 来源字段异常不被降级

- **WHEN** 仅存父版本引用，或来源评价与父稿不匹配，或绑定评价与子稿不匹配，或轮次、任务、内容摘要、子稿 Part 1 审计缺失或冲突
- **THEN** 系统 MUST 以 `REVISION_SOURCE_INCOMPLETE` 拒绝（HTTP 409），MUST NOT 按首稿路径调用裁判或写入记录

### Requirement: 正式评价写入原子回滚

系统 SHALL 把正式评价的 `EvaluationResult` 与其审计 sidecar 视为一次原子写入：先写结果、再写审计，任一失败 MUST 仅撤销本次请求新建的对象，MUST NOT 影响其他请求或历史记录。失败 MUST 返回稳定、脱敏的错误码（存储冲突 `EVALUATION_WRITE_CONFLICT`，其他异常 `EVALUATION_WRITE_FAILED`），MUST NOT 把失败写入当作成功返回。读取 `GET /api/evaluations/{evaluation_id}` MUST NOT 观察到"有结果、无审计"的中间态。

#### Scenario: 审计写入失败

- **WHEN** 审计 sidecar 写入在落盘前或落盘后抛出存储错误
- **THEN** 系统 MUST 撤销本轮新建的结果与/或审计对象，返回非 2xx 与稳定错误码；其他请求与历史记录 MUST 保持不变

#### Scenario: 结果写入失败

- **WHEN** `EvaluationResult` 写入抛出非存储类异常
- **THEN** 系统 MUST 返回 HTTP 500 `EVALUATION_WRITE_FAILED`，且 MUST NOT 留下任何审计记录

#### Scenario: 并发与读取一致

- **WHEN** 多个请求并发评价同一首稿，或写事务进行中发生 GET 读取
- **THEN** 每个成功结果 MUST 有对应审计，任一结果 ID MUST 不与另一请求的结果混用，GET MUST 只返回成对完成的数据

#### Scenario: 回滚期间并发读取

- **WHEN** 普通正式评价写入结果后审计写入失败，撤销结果尚未完成，此时 GET 查询该新 ID
- **THEN** GET MUST 等待撤销结束并返回 404，MUST NOT 返回孤立结果，已有其他记录 MUST 保持不变
