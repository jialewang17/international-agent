# Content Creation 规范

## Purpose

定义 Create 阶段如何从已确认的 Narrative Plan 与证据基础生成中文 Content Master，再经 Transcreation 生成为目标语内容并完成体裁与平台适配。Transcreation 是跨文化再创作而非机械翻译。

## ADDED Requirements

### Requirement: 中文母稿生成

系统 SHALL 先生成中文 Content Master，承载核心事实稳定、证据映射、文化语境完整与主要叙事结构。

#### Scenario: 消费已确认计划

- **WHEN** 正式 Create 能力已接线且计划已通过门禁确认
- **THEN** 系统 SHALL 基于该计划与证据包生成中文 Content Master

#### Scenario: 保存内容版本

- **WHEN** 中文母稿生成完成
- **THEN** 系统 SHALL 创建 ContentVersion 并保留当时的 Claim 快照

### Requirement: 跨文化再创作

系统 SHALL 通过 Transcreation 调整认知入口、信息顺序、解释方式、叙事结构、文化桥接与平台表达，但不得擅自改变已核验事实。

#### Scenario: 允许的再创作调整

- **WHEN** 目标语表达需要调整信息顺序或文化桥接方式
- **THEN** 系统 SHALL 允许调整，且不改变已核验的关键事实

#### Scenario: 禁止改变已核验事实

- **WHEN** Transcreation 会改变某个已核验事实
- **THEN** 系统 SHALL 拒绝该改变并将其视为风险信号

### Requirement: 术语一致性

系统 SHALL 在必要时使用 Cultural Glossary 或 Terminology Rules 保持关键术语在目标语中的一致性。

#### Scenario: 术语规则生效

- **WHEN** 存在术语规则且内容包含受约束术语
- **THEN** 系统 SHALL 按规则输出目标语术语

### Requirement: Legacy 独立生成边界

系统 SHALL 明确区分 Legacy 独立生成与正式 Story Task 生成：独立生成不消费已确认计划、不执行正式 Gate A/B/C，且其成功不得被表述为门禁通过。

#### Scenario: 独立生成门禁标记

- **WHEN** 通过独立生成接口成功产出草稿
- **THEN** 系统 SHALL 将 Gate A/C 标记为 n/a、Gate B 标记为 legacy，并说明其不代表正式门禁通过
