# Tasks: Formal directed revision closure (S1-4A)

- [x] 1.1 核对 HEAD/origin/main/工作区/active Change；阅读 Generation Skill、Evaluation Skill、revision-feedback references、ContentVersion、Fact Safety、Revision Loop、OpenSpec 规范
- [x] 1.2 修正 S1-3B 契约：问句 NOT_APPLICABLE 缺 claim_class 不再自动 non-factual，保留 PENDING_VERIFICATION；补定向测试
- [x] 2.1 `api/revision_input.py` 可信 Revision Input（任务/版本/评价/审计/母稿/Plan/EvidencePack/Claim/Part1/Rubric 校验；拒绝过期/跨任务/错误版本/Part1 阻断）
- [x] 3.1 `api/revision_plan.py` 合并五类评价反馈、优先级、preserve/constraints、精确 span 校验、缺失 suggestion 字段补充
- [x] 4.1 `tools/revision_gen.py` Generation Skill 定向修订 Prompt/JSON Mode/输出校验/脱敏诊断 + 事实守卫（禁止删除/偏移/新事实/未验证评价建议）
- [x] 5.1 `api/formal_revision.py` + `api/revision_store.py` 新版本（父/母稿/评价ID/Plan/EvidencePack/修订记录）、fresh Claim Extraction/Association、S1-3 重新评价、对比、回滚、循环上限
- [x] 5.2 ContentVersion 可选修订 provenance 字段与 versioning 透传；`POST /api/revisions/run` / `GET /api/revisions/{id}`；默认 live 关闭
- [x] 6.1 S1-3B 真实茶文化内容/EvaluationResult/EvidencePack/诊断离线回放夹具
- [x] 6.2 `tests/test_formal_revision.py` 覆盖合法修订、多维修订建议合并、缺失字段、精确 span、未支持新事实、事实丢失/偏移、原稿/评价不可变、版本/母稿关联、修订前后对比、过期/跨任务拒绝、模型异常、Part1 阻断、循环上限、HTTP
- [x] 7.1 定向测试、全量离线回归、OpenSpec strict 校验；真实模型 0、Neo4j 0；不 commit/push/archive

## S1-4B-FIX 补充任务

- [x] 6.1 先写离线失败测试：评价示例泄漏、可执行快照、空保护事实、扩展字段、Part 3 证据上下文、URL 日期、无可执行动作
- [x] 6.2 受保护事实四层绑定、空集 fail-closed、修订后独立事实资格与保留检查
- [x] 6.3 评价反馈与受限执行视图分离，保留原始评价与审计
- [x] 6.4 修订后证据边界与失败审计（阶段/消息哈希/调用分类/回滚/POST-GET 一致）
- [x] 6.5 Part 3 最小证据上下文与 Part 2 NOT_CONNECTED
- [x] 6.6 OpenSpec 对齐、定向测试、全量离线回归、严格校验与审查包
