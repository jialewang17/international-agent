# Design: ChinaStory Agent v1 规范基线

## Context

规范基线直接对应 docs/IMPLEMENTATION_STATUS.md 描述的工程现状：FastAPI 作为 REST 入口，Story Task 会话与 Plan 版本存于进程内内存，Ground 使用本地确定性检索生成 canonical EvidencePack，Gate B 默认离线、Gate C 只认持久化的人工 ACCEPT。存储全部为内存实现，重启即丢失，无跨 Store 事务。规范内容来源为 v2.1 总规范、PRD 与实现状态文档（见 proposal.md 的 Why）。

## Goals / Non-Goals

**Goals**

- 把 v2.1 的六阶段流程、三 Gate、Claim–Evidence–Source、Fact Lock、分层评价固化为可验收的行为契约。
- 让每条 requirement 都能映射到一个可测试的 Scenario。
- 显式标注实现状态，使读者不会把“独立模块 / 未接线”误读为“已上线”。

**Non-Goals**

- 不改变任何现有代码、API 契约或数据模型。
- 不把 TBD 参数（Gate 阈值、Rubric 权重、自动改稿轮数等）写死。
- 不设计持久化、鉴权、多用户隔离（属下一阶段工程，不在规范基线内）。

## Decisions

### 决策 1：按 capability 拆分，而非按代码模块拆分

规范以稳定的系统行为边界组织（如 evidence-grounding、human-gates），而不是按 api/story_router.py 这类文件组织。理由：文件会重构，行为边界更持久；老师表格也要求 spec 只回答“系统应该表现成什么样”。备选是按目录拆，放弃——那样规范会随代码结构调整而失效。

### 决策 2：中文正文 + 英文 SHALL/MUST

每条 requirement 用中文描述，但保留 SHALL/MUST 规范关键词。理由：OpenSpec 校验器要求 requirement 含 SHALL 或 MUST；中文正文便于团队与老师阅读。备选是全英文，放弃——与项目文档语言不一致。

### 决策 3：把实现状态写进规范文本

对 Create 未接线、KG 未进 Ground、Part 3 未配置 judge 等，规范用 Scenario 明确“显式失败 / 标记为未连接”。理由：项目强调“不得把计划写成已实现”；把边界写进验收场景，可防止未来实现者或答辩者过度宣称。备选是只在 design 里说明，放弃——那样 spec 读者看不到边界。

### 决策 4：评价采用 Part 1/2/3 分层，不加权成总分

规范保留三个 Part 的独立结论与 Human Review。理由：v2.1 明确“所有指标加权成总分”的单层方案已废弃，严重事实问题不能被“故事有趣”抵消。备选是单一总分，放弃——与研究目标冲突。

### 决策 5：研究验证单列 capability

把访谈与对照实验写成独立规范（research-validation），而非散落在各能力里。理由：项目的核心命题是“验证技术方案是否带来价值”，不是“证明大模型能写”；单列能保证实验口径不被实现细节淹没。

## Risks / Trade-offs

- **规范与代码漂移**：规范是目标行为，代码是当前实现（Create 未接线等）。缓解：每条边界用 Scenario 显式标注状态，引用实现状态文档；后续功能上线时同步更新对应 spec。
- **TBD 参数过多**：Gate 阈值、Rubric 权重等未定。权衡：保持 TBD 是刻意的，避免把未实验校准的值写成既定事实；代价是规范暂不能直接作为阈值配置。
- **13 个 capability 粒度偏细**：老师提示“课程项目不必建立沉重文档体系”。权衡：本项目较大且涉及多方评审，保留细粒度；若为课堂小项目可合并为 3–5 个能力。

## Migration Plan

1. 本 change 归档后，13 个 delta 合并为 `openspec/specs/` 主规范（已在当前工作区预置）。
2. 后续每次功能变更，新建 change，先写 proposal/specs/design/tasks，评审通过再动代码。
3. 功能上线导致状态边界变化时，同步更新对应 spec 的 Scenario 与实现状态文档。

## Open Questions

无。本次为文档规范化，不改变行为，可安全关闭。
