# Fact Lock 与改稿规范

## Purpose

定义 Revise & Audit 阶段如何在首版通过事实审核后建立 Fact Lock，允许多轮改稿改变表达而保持已核验事实稳定，并对新增 Claim 重新进入证据核验与门禁。

## Requirements

### Requirement: Fact Lock 建立

系统 SHALL 在首版内容通过事实审核后建立 Fact Lock，锁定已核验的关键事实。

#### Scenario: 审核通过后锁定

- **WHEN** 首版内容通过事实与证据审核（Part 1 为 PASS 且语义裁判结果为 APPLIED）
- **THEN** 系统 SHALL 建立 Fact Lock 并记录被锁定的关键事实集合、证据 ID、来源与真实原文片段

#### Scenario: 首稿的保留状态

- **WHEN** 首版内容没有父版本与来源评价
- **THEN** 系统 SHALL 以两项保留状态均为 NOT_APPLICABLE 建立初始锁，不得要求 FULLY_PRESERVED

#### Scenario: 未审核不得锁定

- **WHEN** 内容尚未通过事实审核
- **THEN** 系统 SHALL 不建立 Fact Lock

#### Scenario: 证据原文缺失不得锁定

- **WHEN** 已核验事实证明无法定位到规范证据包内的真实原文片段
- **THEN** 系统 SHALL 不建立 Fact Lock，并记录缺失原因；不得凭空补造锁，也不得后续静默补锁

#### Scenario: 每个目标稿版本仅有一份有效事实锁

- **WHEN** 目标稿版本第一次通过事实核验且成功提交
- **THEN** 系统 SHALL 为此版本保存唯一、不可变的有效事实锁和建锁评价 ID，保留其他评价与审计记录
- **AND** 任何不同来源的写入 SHALL 被拒绝，不得覆盖原锁或产生第二份锁

#### Scenario: 相同条件下重复提交已通过的首稿

- **WHEN** 同一目标首稿重复或并发提交，可信版本、评价、证据与审计一致
- **THEN** 系统 SHALL 复用同一成功评价与同一份锁，避免重复调用裁判及重复写入
- **AND** 修订稿 SHALL 继续执行已有的绑定评价保护，禁止降级为首稿

#### Scenario: 读取与复用有明确出处

- **WHEN** 读取事实锁或发起修订
- **THEN** 系统 SHALL 按版本和指定来源评价核对唯一锁，拒绝来源不符的请求
- **AND** 若核验依据发生变化或所需记录缺失，系统 SHALL 阻断当前复用并保留历史，不得静默换锁或采用最新评价

#### Scenario: 无法建立可靠的初始锁

- **WHEN** 目标首稿 Part 1 为 PASS 但无法建立可信锁
- **THEN** 系统 SHALL 拒绝提交该次成功评价并给出可诊断原因，不得留下孤立的评价、审计或锁
- **AND** 正常 BLOCKED 仍可保留评价和审计，不建锁

### Requirement: 修订版本继承 Fact Lock

系统 SHALL 在修订时按父版本与来源评价精确读取父锁，并在修订通过后建立新版本锁，保留父锁与版本关系。

#### Scenario: 修订前读取父锁

- **WHEN** 一次正式修订开始
- **THEN** 系统 SHALL 以父版本 ID 与来源评价 ID 读取对应父锁，并核对其任务、内容摘要、证据包与规划版本

#### Scenario: 父锁缺失不得降级

- **WHEN** 修订的父版本没有可核验的 Fact Lock
- **THEN** 系统 SHALL 拒绝该次修订，且不得生成新版本、不得调用裁判

#### Scenario: 修订通过后锁定新版本

- **WHEN** 修订稿通过 Part 1 且父事实全部 FULLY_PRESERVED
- **THEN** 系统 SHALL 建立新版本锁，记录父版本 ID、来源评价 ID 与保留的父事实集合，并保留父锁不变

#### Scenario: 锁写入失败不影响既有锁

- **WHEN** 新锁核验或写入失败
- **THEN** 系统 SHALL 回滚本次评价与审计写入，并使既有父锁保持原样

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
