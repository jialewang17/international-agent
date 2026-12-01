# 历史真实模型与知识图谱验证（结果索引）

> 本节**没有截图**。当时的验证通过 CLI / API / JSON 结果文件完成，没有留下浏览器画面；
> 下面列出的是仓库外可复核的报告与结果文件。为避免伪造证据，这里不放任何“示意截图”。

## 1. Plan 生成 + 修订（真实模型）

| 项 | 值 |
|---|---|
| 模型 | 智谱 GLM-5.2（`openai` 兼容接口，profile `text_generation`） |
| 验证日期 | 2026-11-03 |
| 真实调用次数 | 2（plan_generate + plan_revision） |
| 结果状态 | `API_FLOW_OK_PENDING_HUMAN_QUALITY_REVIEW` |
| 代码版本 | 分支 `feat/live-ground-integration`，历史提交 `976a979` 之前的工作区状态 |
| 证据文件 | `P0-1_GLM_LIVE_SMOKE_V2_REPORT.md`、`P0-1_GLM_LIVE_SMOKE_V2_RESULT.json` |

说明：链路走通、输出 3 个方向和 1 个修订版；**质量与语义审查当时未完成**，不能表述为质量验收通过。

## 2. Gate B 真实评估（真实模型）

| 项 | 值 |
|---|---|
| 模型 | 智谱 GLM-5.2 |
| 验证日期 | 2026-11-04 |
| 真实调用次数 | 1（仅场景 B；场景 A 由确定性检查阻断，0 调用） |
| 场景 A | `MISSING_CRITICAL` → Create 409 |
| 场景 B | 判定 `SUFFICIENT` → `gate_b_passed=true` → Create 200（仅表示进入 CREATE 阶段） |
| 证据文件 | `P0-2_GATEB_LIVE_ACCEPTANCE_REPORT.md` |

## 3. 知识图谱（只读读取，未接入 Ground）

| 阶段 | 验证日期 | 结果 | 证据文件 |
|---|---|---|---|
| KG-0 数据预检 | 2026-10 | schema 与来源盘点完成 | `KG0_SUZHOU_GRAPH_PREFLIGHT_REPORT.md` |
| KG-1A Reader | 2026-10 | 只读读取 + EvidenceSpan 来源一致性；离线 50 项测试通过 | `KG1A_SUZHOU_GRAPH_READER_REPORT.md`、`KG1A_FINAL_PROVENANCE_REPORT.md` |
| KG-1B AuraDB | 2026-10 | **未执行**：缺 `NEO4J_*` 凭据，0 连接、0 Cypher | `KG1B_AURA_READONLY_REPORT.md` |

**边界**：图谱 Reader 目前是独立模块 + 离线测试，**没有进入 Ground 生产链路**，也没有完成真实 AuraDB 兼容性验证。

## 4. 相关说明

- 上述报告与结果文件存放在仓库外，不随仓库分发；文件名与日期足以在项目档案中定位。
- 本轮 S0-4 没有调用真实模型、没有连接数据库、没有执行 Cypher。
- 需要重新做真实模型验收时，应单独提交调用次数、模型、预算与预期结果，等待负责人授权。
