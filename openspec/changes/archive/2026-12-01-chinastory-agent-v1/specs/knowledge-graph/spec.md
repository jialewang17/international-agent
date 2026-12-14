# Knowledge Graph 规范

## Purpose

定义小型文化知识图谱的 Schema、只读图谱读取与来源一致性校验，以及 Graph RAG 的研究定位。图谱建设聚焦少量深案例，其有效性须通过 Direct LLM / Vector RAG / Graph RAG 对照实验验证，而非默认“更高级”。

## ADDED Requirements

### Requirement: 图谱 Schema

系统 SHALL 以 Entity、Relation、Attribute、Source 以及需要时的 Time/Version 表达知识，并支持如“文化元素→ practiced_by →传承人”“Claim→ supported_by →EvidenceSpan”等关系。

#### Scenario: 表达文化元素关系

- **WHEN** 图谱记录一个文化元素与他相关的传承人、地点或材料
- **THEN** 系统 SHALL 以带 Source 的 Entity–Relation 三元组表达

#### Scenario: 聚焦少量深案例

- **WHEN** 规划图谱建设范围
- **THEN** 系统 SHALL 优先选择少量深案例（如苏绣），而非追求全中国文化知识图谱

### Requirement: 只读图谱读取

系统 SHALL 提供对图谱的只读读取能力，并执行 EvidenceSpan 与来源的一致性校验；读取能力在接入生产链路前 MUST 明确标记为未进入 Ground。

#### Scenario: 来源一致性校验

- **WHEN** 从图谱读取一个 EvidenceSpan
- **THEN** 系统 SHALL 校验其来源一致性并报告冲突

#### Scenario: 未接入状态明确

- **WHEN** 图谱读取尚未接入 Ground 生产链路
- **THEN** 系统 SHALL 将其标记为独立模块或未连接，且缺少凭据时停止连接

### Requirement: Graph RAG 对照实验

系统 SHALL 保留 Direct LLM、Vector RAG 与 Graph RAG 三种对照条件，以实验判定图谱是否改善证据检索、关系组织、可追溯性或生成质量。

#### Scenario: 保留对照条件

- **WHEN** 评估图谱增强效果
- **THEN** 系统 SHALL 至少保留 Direct LLM、Vector RAG 与 Graph RAG 三种条件进行对比

#### Scenario: 不预设有效

- **WHEN** 图谱尚未完成对照实验
- **THEN** 系统 SHALL 不宣称 Graph RAG 已提升质量

### Requirement: 资料库边界

系统 SHALL 将 Obsidian 文化知识资料库视为人工维护的资料主体，不得批量删除，且在未建立自动同步前 MUST 明确其与 Ground 无实时检索关系。

#### Scenario: 未同步状态说明

- **WHEN** 说明知识资源接入状态
- **THEN** 系统 SHALL 标注 Obsidian 资料库未与 Ground 自动同步，Ground 仅使用已接入的本地知识库与用户资料
