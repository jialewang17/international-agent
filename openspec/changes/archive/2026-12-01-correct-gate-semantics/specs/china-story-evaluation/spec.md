# ChinaStory Evaluation 规范（语义校正）

## Purpose

定义分层评价框架：Part 1 事实与证据门禁、Part 2 外部评估器、Part 3 ChinaStory 内容质量评价，以及人工/真实受众复核与修订再评价循环。评价不采用将所有指标加权成单一总分的单层方案。

本校正明确：完整目标仍为 Part 1/2/3；P0 范围是 Part 1 + Part 3 基础评价，Part 2 保持 P1，不因本轮规范校正改变开发优先级。

## MODIFIED Requirements

### Requirement: 分层评价流程

系统的完整目标 SHALL 按 Part 1 → Part 2 → Part 3 → Evaluation Report → Revision → Re-evaluation → Human Review 组织。P0 交付范围 SHALL 只要求 Part 1 与 Part 3 基础评价；Part 2 属于 P1，未接入时 MUST 明确标记为 NOT_CONNECTED，不得声称完整三段评价已经运行。

#### Scenario: 顺序执行评价

- **WHEN** 内容进入评价流程
- **THEN** 系统 SHALL 按可用范围执行 Part 1 与 Part 3（Part 2 可用时按 Part 1 → Part 2 → Part 3）并汇成报告

#### Scenario: P0 评价范围

- **WHEN** 系统按 P0 运行评价
- **THEN** 系统 SHALL 执行 Part 1 与 Part 3 基础评价，并把未接入的 Part 2 标记为 NOT_CONNECTED

#### Scenario: 完整目标顺序

- **WHEN** Part 2 已配置并可用
- **THEN** 系统 SHALL 按 Part 1 → Part 2 → Part 3 的顺序执行，并汇成评价报告

#### Scenario: 不以总分替代分层结论

- **WHEN** 评价报告生成
- **THEN** 系统 SHALL 保留各 Part 的独立结论，而非仅输出加权总分

### Requirement: Part 2 外部评估器

Part 2 外部评估器属于 P1 能力。启用时，系统 SHALL 比较中文母稿与目标语转创内容，重点检查语义损失、错译、漏译、错误新增与可疑 span，但不负责判断跨文化作品是否“写得好”。P0 不要求 Part 2 在线。

#### Scenario: 错译检测

- **WHEN** 目标语内容与母稿存在语义偏差
- **THEN** 系统 SHALL 标记可疑 span 与错译问题

#### Scenario: P0 未接入 Part 2

- **WHEN** P0 环境未配置 Part 2
- **THEN** 系统 SHALL 返回 NOT_CONNECTED 或等价显式状态，不得伪造 Part 2 结论
