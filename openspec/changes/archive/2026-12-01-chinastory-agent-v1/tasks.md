# Tasks: ChinaStory Agent v1 规范基线

## 1. 规范来源核对

- [x] 1.1 从 GitHub 仓库抓取 v2.1 总规范、PRD、实现状态、版本口径原文，并核对关键能力清单；以本地 `tmp_spec_pages/ghdocs/` 中的原文为准
- [x] 1.2 确认每条 requirement 可追溯到原文，禁止新增未经支持的行为；验证方式：逐条比对 SPEC v2.1 章节编号

## 2. Proposal 与 Design

- [x] 2.1 编写 proposal.md，覆盖 Why / What Changes / Capabilities / Impact 四段；验证方式：四个二级标题齐全且 Capabilities 列出全部 13 项
- [x] 2.2 编写 design.md，覆盖 Context / Goals-NoGoals / Decisions / Risks-Trade-offs / Migration；验证方式：每个决策含“理由 + 备选”

## 3. Capability 规范（delta）

- [x] 3.1 编写 story-workflow 与 content-creation 的 Requirement + Scenario；验证方式：每条 Requirement 含 SHALL/MUST 且至少一个 4 井号 Scenario
- [x] 3.2 编写 evidence-grounding、evidence-conflict、human-gates 的规范；验证方式：覆盖 Claim–Evidence–Source、冲突类型、三 Gate
- [x] 3.3 编写 cross-cultural-planning、fact-lock-revision、knowledge-graph 的规范；验证方式：覆盖受众变量、Fact Lock、Graph RAG 对照
- [x] 3.4 编写 china-story-evaluation、human-approval、workbench-visibility 的规范；验证方式：覆盖 Part 1/2/3、批准记录、可视化审计链
- [x] 3.5 编写 comment-assistance、research-validation 的规范；验证方式：覆盖证据回复、对照实验与状态宣称边界

## 4. 校验与归档

- [x] 4.1 运行 `openspec validate --specs --strict`，确认主 specs 全部通过；验证方式：输出为 13 passed, 0 failed
- [x] 4.2 运行 `openspec validate chinastory-agent-v1`，确认 change 四件套格式通过；验证方式：无 ERROR 级问题
- [x] 4.3 评审通过后执行 `openspec archive chinastory-agent-v1`，将 delta 合并为主规范；验证方式：archive 后主 specs 数量为 13 且校验仍通过（2026-12-01 已归档）

## Workflow follow-up

- 本 change 为规范基线，归档前需老师 / 负责人确认 capability 拆分粒度与实现状态标注口径。
- 归档后不得删除 `openspec/specs/`，它是项目长期维护的行为规范来源。
- 后续代码变更必须先建 change，禁止直接改主 specs。
