# ChinaStory Evaluation 规范

## Purpose

定义分层评价框架：Part 1 事实与证据门禁、Part 2 外部评估器、Part 3 ChinaStory 内容质量评价，以及人工/真实受众复核与修订再评价循环。评价不采用将所有指标加权成单一总分的单层方案。

## ADDED Requirements

### Requirement: 分层评价流程

系统 SHALL 按 Part 1 → Part 2 → Part 3 → Evaluation Report → Revision → Re-evaluation → Human Review 的顺序组织评价。

#### Scenario: 顺序执行评价

- **WHEN** 内容进入评价流程
- **THEN** 系统 SHALL 依次执行各 Part 并汇成评价报告

#### Scenario: 不以总分替代分层结论

- **WHEN** 评价报告生成
- **THEN** 系统 SHALL 保留各 Part 的独立结论，而非仅输出加权总分

### Requirement: Part 1 事实证据门禁

系统 SHALL 在 Part 1 检查 Claim–Evidence Coverage、Evidence Entailment、Source Traceability、Evidence Conflict、Fact Drift、New Claim 与 Fact Lock，且严重问题属于不可被“故事有趣”抵消的硬门禁。

#### Scenario: 严重问题硬阻断

- **WHEN** Part 1 发现不可接受的证据问题
- **THEN** 系统 SHALL 将其判定为硬门禁失败并阻断

#### Scenario: 证据不足时不伪造维度分

- **WHEN** 评价器未配置或上下文不足
- **THEN** 系统 SHALL 返回 INSUFFICIENT_CONTEXT 而非产出伪造的维度分

### Requirement: Part 2 外部评估器

系统 SHALL 在 Part 2 比较中文母稿与目标语转创内容，重点检查语义损失、错译、漏译、错误新增与可疑 span，但不负责判断跨文化作品是否“写得好”。

#### Scenario: 错译检测

- **WHEN** 目标语内容与母稿存在语义偏差
- **THEN** 系统 SHALL 标记可疑 span 与错译问题

### Requirement: Part 3 内容质量评价

系统 SHALL 在 Part 3 按六个维度评价内容质量：跨文化可理解性、文化表达质量、受众契合、叙事吸引力潜力、体裁与平台契合、自然度与非口号化，并使用独立 Rubric 与评价 Skill 规范。

#### Scenario: 维度化评价

- **WHEN** 内容通过前序 Part 且质量评价器可用
- **THEN** 系统 SHALL 输出六个维度的评价结果

#### Scenario: 真实效果须人工验证

- **WHEN** 需要判断真实传播效果
- **THEN** 系统 SHALL 说明自动评价仅评估潜在质量，真实效果须由目标受众验证

### Requirement: 修订再评价循环

系统 SHALL 支持 Evaluation → Revision Instruction → 新版本 → Re-evaluation 的循环，并对 V1 与 V2 做比较验证。

#### Scenario: 生成修订指令

- **WHEN** 评价报告指出可改进问题
- **THEN** 系统 SHALL 生成修订指令并驱动新版本生成后重新评价

#### Scenario: 未接线时显式不可用

- **WHEN** Revision Loop 尚未接入调用链
- **THEN** 系统 SHALL 明确标记为 NOT_CONNECTED，而非返回空成功

### Requirement: Rubric 迭代口径

系统 SHALL 将 Rubric 视为可迭代的研究产物，而非最终真理；阈值与权重在未由实验校准前 MUST 保持为 TBD，不得写成既定事实。

#### Scenario: 阈值未校准

- **WHEN** 某评价阈值尚未经过实验校准
- **THEN** 系统 SHALL 将其标记为 TBD 而非写入固定数值
