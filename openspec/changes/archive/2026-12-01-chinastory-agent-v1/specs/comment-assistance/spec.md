# Comment Assistance 规范

## Purpose

定义评论理解与回复作为主动内容生产主流程的辅助能力，保留立项范围内的评论语义理解、风险识别、基于证据的回应与人工审核，但不作为现阶段创新中心。

## ADDED Requirements

### Requirement: 评论语义理解与风险识别

系统 SHALL 提供评论语义理解与风险识别能力，用于识别需要关注的评论内容。

#### Scenario: 识别高风险评论

- **WHEN** 输入一条含风险信号的评论
- **THEN** 系统 SHALL 输出其语义理解结果与风险标记

### Requirement: 基于证据的回应

系统 SHALL 基于证据生成评论回应，而非凭空编造事实，且回应须经过人工审核。

#### Scenario: 生成有据回应

- **WHEN** 系统为评论生成回应
- **THEN** 系统 SHALL 引用可追溯证据，并将回应提交人工审核

#### Scenario: 禁止无据回应

- **WHEN** 没有可用证据支持某个回应中的事实
- **THEN** 系统 SHALL 不生成该事实性回应或明确标记为待核验

### Requirement: 辅助优先级

系统 SHALL 将评论理解与回复定位为辅助能力，其优先级低于图谱增强、Claim–Evidence、证据门禁、Fact Lock、Transcreation、评价与人工批准。

#### Scenario: 主线优先

- **WHEN** 分配开发或研究资源
- **THEN** 系统 SHALL 优先保障主线创新能力，再安排评论辅助能力
