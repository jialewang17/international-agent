# S1-4C 第一阶段 · 展示前审查传播方向

## Why

用户可以选中尚未检查的叙事角度。旧版检查的输入还缺少整篇标题与角度。规划提示收到的任务条件也晚于用户填写时间。前移审查能减少无据方案在用户决策时的暴露。

## What Changes

- 在正式 Plan 入口提交任务设置，以相关证据规划，展示前复用 Gate A 评估每个候选。
- **BREAKING** 正式 HTTP 的 plan/generate、plan、confirm、feedback 请求体及确认时序改变。工作台和后端需配套升级。
- 维持 B 表示系统判定，A 表示人工联合确认，C 表示批准。编号互换需要另行决策。
- 不增加门禁，不改变正式内容评价、修订、体裁、知识图谱接入或批准逻辑。

## Capabilities

### Modified Capabilities

- evidence-grounding
- cross-cultural-planning
- human-gates
- story-workflow

## Impact

工作台、正式 Story Task HTTP 接口、会话存储、Gate A、Create 上下文校验和本地类别补齐。需核对现有调用方及活动变更 wire-formal-create。旧接口有兼容风险。
