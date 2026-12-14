# 历史开发资料（归档区）

> 本目录保存**已退出当前运行链路**的开发记录、旧版规范与早期界面截图。
> 内容按原样保留（仅在文首增加归档标识），其中的验收结论只代表当时版本，不随本项目升级而更新。

## 索引

| 文件 | 内容 | 对应时期 | 状态 |
|---|---|---|---|
| [`CODE_ALIGNMENT_v2.1.md`](CODE_ALIGNMENT_v2.1.md) | 代码从旧 G1–G7 迁移到 v2.1 六阶段的改动记录 | 2026-10（v2.1 对齐期） | 历史记录，无运行依赖 |
| [`CODE_REVIEW_v2.1.md`](CODE_REVIEW_v2.1.md) | v2.1 逐文件验收报告（Node 语法、契约联调） | 2026-10 | 历史记录，结论仅对应当时版本 |
| [`RUNTIME_VALIDATION_v2.1.md`](RUNTIME_VALIDATION_v2.1.md) | v2.1 本机运行验证与依赖限制说明 | 2026-10 | 历史记录；文中“未完成真实模型”为当时事实 |
| [`DEMO_周四.md`](DEMO_周四.md) | 早期 CLI 演示话术与步骤 | 2026-09 | 历史演示资料；本地路径已不适用 |
| [`FRONTEND_REQUIREMENTS_FROM_MEETING_0822.md`](FRONTEND_REQUIREMENTS_FROM_MEETING_0822.md) | 2026-08-22 会议的前端需求记录 | 2026-08 | 已被当前前端实现覆盖 |
| [`spec-archive/SPEC-国际传播智能体_v1_旧版.md`](spec-archive/SPEC-国际传播智能体_v1_旧版.md) | v1 版统一规范 | 2026-08 | 已废弃；行为规范见 [OpenSpec capability specs](../../openspec/specs/) |
| [`spec-archive/SPEC-国际传播智能体_v2.1_现阶段统一规范.md`](spec-archive/SPEC-国际传播智能体_v2.1_现阶段统一规范.md) | v2.1 总规范（拆分来源，原文逐字节保留） | 2026-10 至 2026-12 | 已归档；现行行为规范为 OpenSpec v1（13 capability） |
| [`early-ui-screenshots/`](early-ui-screenshots/) | 早期工作台/工具界面截图（7 张） | 2026-09 | 仅供历史对照，不代表当前界面 |
| [`README_基线说明.md`](README_基线说明.md) | 2026-11-02 团队基线记录（来源、文件数、测试数、技能状态） | 2026-11-02 | 历史记录；已被当前 README 与 `IMPLEMENTATION_STATUS` 取代，原文未改 |

## 使用边界

- 本目录**不被代码、测试、启动脚本引用**；移动或删除不影响运行。
- 不要依据这里的状态描述判断当前能力；当前实现以 `docs/IMPLEMENTATION_STATUS.md` 和根目录 README 为准。
- 历史验收结论（例如“全部测试通过”）只对应当时的代码版本，不能作为当前版本的验收证据。

## 归档记录

- 2026-11-30：S0-5 仓库治理将根目录 5 份历史文档、`archive/` 旧 SPEC 与 `docs/效果图/` 迁入本目录，并补充归档标识；原始正文未改写。
- 2026-12-01：S0-6 将远程 `README_基线说明.md`（2026-11-02）按原字节归档到本目录；PRD 不归档，见 `docs/requirements/`。
