# 正式门禁协议 v2

本次变更适用于正式 Story Task、当前工作台和通用 workflow 状态机。协议版本与方案版本各自独立。

| 角色 | v1 | v2 | 可信来源 |
|---|---|---|---|
| evidence_sufficiency | B | A | 服务器审查候选，选定后写入 system 记录 |
| joint_confirmation | A | B | 用户确认已审查的任务和方案，绑定相同的 Plan 版本 |
| final_approval | C | C | 继续执行正式人工审批校验 |

正式流程由 Define 进入 Ground 和 Plan。方向在展示前审查。展示时没有任务级通过记录，用户选择方向后记录 A，确认后记录 B。正式创建还要求方案、证据快照、当前版本和页面版本一致。反馈或新版本使旧审查和确认失效。确认、刷新和进入创作禁止重复调用证据裁判。

## 对接

- GET /api/meta 的 gate_schema_version 为 2，gates 按 A、B、C 排列。使用 role 识别职责。Gate A 位于 Plan 内部，展示时机由 stage 和 phase 指明，不再提供 after 字段。阶段枚举保持原样。
- 正式任务快照使用 workflow.gate_schema_version。生成方向及反馈响应的快照位于 data.task，普通任务响应的快照位于 data。通用 workflow 状态在 data 内提供版本。门禁记录的键与 gate 字段必须一致。
- POST /api/story-tasks/{id}/confirm 记录 Gate B。工作台使用原有 expected_plan_revision。正式任务不允许通过通用写入接口提交 A、B、C。
- 独立 workflow 任务如需尝试 A/B 写入，须在 /api/workflow/{id}/gate 后附 ?gate_schema_version=2。不带版本或版本不匹配返回 409。此参数只标明字母语义，永远不能允许客户端写入证据判定。C 仍按原契约执行。
- POST /api/story-tasks/{id}/gate-a/check 用于独立的已存方案兼容检查。成功响应的 data 中包含 gate_schema_version=2、gate_a_passed 和 evidence_status。旧 /gate-b/check 继续作为证据检查入口，保留 gate_b_passed 及旧门禁错误码。两条路径均只允许空请求体或空对象。它们不参与正常候选流程。旧路径不会触发联合确认。勿根据字母对路径做自动重试或双发。
- v2 错误码 GATE_A_MISSING、GATE_A_NOT_TRUSTED、GATE_A_LIVE_DISABLED、GATE_A_WRITE_REJECTED 指向证据，GATE_B_MISSING、GATE_B_NOT_HUMAN、GATE_B_REQUIRED 指向联合确认。旧检查入口保留原有错误码和 detail.gate=B。错误文案仅用于展示。
- 内部 gate_b_service.py、run_gate_b_check、GateBServiceError、GATE_B_ENABLE_LIVE 和部分历史 DOM ID 仍是技术兼容名称。真实模型的开关默认保持关闭。禁止用 DOM ID 或模块名推断业务含义。

## 升级和回退

同时切换前后端，使用新进程和刷新的页面。旧版工作台不支持读取新协议。当前服务的任务在进程内，重启会丢失未保存会话。切换前要安排在途任务结束。无数据库迁移脚本。
新工作台拒绝加载旧版、无版本、未知版本及身份不匹配的任务快照。旧导出或截图仅按原版本阅读。DEMO 使用 wb.demo.state.v2，原 wb.demo.state 保留但不自动恢复。禁止以重写版本号的方式导入旧审批。
独立发帖和回复工具保留旧展示语义，其 legacy 或 n/a 状态不构成正式门禁记录。保留历史报告、模型调用记录、历史测试材料原有编号。
本轮只在隔离副本验收。回退时停止副本服务，切回未改动的原树和对应前端。请勿将旧缓存、快照或单个旧模块混入新版本。

## 范围

Gate A 的 SUFFICIENT 仅支持方案。正文的 Part 1、Fact Lock、新增事实补证策略以及 Gate C 的审批规则均不在这次迁移内。
