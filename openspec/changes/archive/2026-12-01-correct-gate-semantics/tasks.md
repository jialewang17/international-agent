# Tasks: 校正 Gate 与评价规范语义

## 1. 依据核对

- [x] 1.1 核对 `api/story_session.py`：Plan 保存后才允许 `confirm()`，Plan 修订清空 `joint_confirmed`
- [x] 1.2 核对 `api/story_router.py` / `api/gate_b_service.py`：Gate B 绑定 `confirmed_plan_revision` 与 EvidencePack
- [x] 1.3 核对 `api/gate_c.py` / `api/human_review.py`：task/content_version/evaluation 三元绑定；Store 为进程内
- [x] 1.4 核对 `docs/IMPLEMENTATION_STATUS.md`：Create/Part 2/Part 3 judge/持久化未接线

## 2. Delta 规范

- [x] 2.1 `human-gates`：Gate A 移到 Plan 后；Gate B 自动/绑定/不默认通过；SUFFICIENT 边界；Gate C 三元绑定
- [x] 2.2 `story-workflow`：Define 不等于 Gate A；Plan 新版本使 Gate A/Gate B 失效
- [x] 2.3 `cross-cultural-planning`：Plan 修订使联合确认与旧 Gate B 失效
- [x] 2.4 `human-approval`：服务端记录、三元绑定、进程内 vs 数据库持久化边界
- [x] 2.5 `china-story-evaluation`：完整目标 Part 1/2/3；P0 = Part 1 + Part 3 基础；Part 2 = P1

## 3. 验证与归档

- [x] 3.1 `openspec validate correct-gate-semantics` 通过
- [x] 3.2 归档后 `openspec validate --specs --strict` 13/13 通过
- [x] 3.3 确认 `chinastory-agent-v1` 归档未被改写，新 change 单独归档
- [x] 3.4 更新 `docs/SPEC_MIGRATION_MAP.md` 的门禁语义与入口描述
- [x] 3.5 检查旧 SPEC 原文 SHA-256 与业务测试基线 913 passed
