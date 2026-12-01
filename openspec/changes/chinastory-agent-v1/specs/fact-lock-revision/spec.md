# Fact Lock 与改稿规范

## Purpose

定义 Revise & Audit 阶段如何在首版通过事实审核后建立 Fact Lock，允许多轮改稿改变表达而保持已核验事实稳定，并对新增 Claim 重新进入证据核验与门禁。

## ADDED Requirements

### Requirement: Fact Lock 建立

系统 SHALL 在首版内容通过事实审核后建立 Fact Lock，锁定已核验的关键事实。

#### Scenario: 审核通过后锁定

- **WHEN** 首版内容通过事实与证据审核
- **THEN** 系统 SHALL 建立 Fact Lock 并记录被锁定的关键事实集合

#### Scenario: 未审核不得锁定

- **WHEN** 内容尚未通过事实审核
- **THEN** 系统 SHALL 不建立 Fact Lock

### Requirement: 允许的改稿范围

系统 SHALL 允许修改结构、长度、语言、语气、叙事方式与平台风格，同时禁止未经核验新增年份、数字、人物事实、历史判断或改变已确认关键事实。

#### Scenario: 允许风格修改

- **WHEN** 改稿仅调整叙事方式或平台风格且不改变事实
- **THEN** 系统 SHALL 允许修改并继续

#### Scenario: 禁止新增未经核验事实

- **WHEN** 改稿新增一个未经核验的年份或数字
- **THEN** 系统 SHALL 阻断该修改并将其标记为风险

### Requirement: 新 Claim 重新核验

系统 SHALL 对改稿产生的 New Claim 执行证据检索、Claim–Evidence 检查并重新进入证据门禁。

#### Scenario: 新 Claim 触发重查

- **WHEN** 改稿引入一个新的可核查 Claim
- **THEN** 系统 SHALL 执行证据检索与 Claim–Evidence 检查，并重新进入证据门禁

#### Scenario: 事实漂移检测

- **WHEN** 改稿使已核验事实发生 Fact Drift
- **THEN** 系统 SHALL 阻断改动并报告漂移

### Requirement: 版本差异与审计记录

系统 SHALL 保存每次改稿的版本差异与审计记录，使修改前后可被比较与追溯。

#### Scenario: 记录改稿差异

- **WHEN** 一次改稿完成
- **THEN** 系统 SHALL 保存版本差异、时间与触发原因供审计
