# 前端工作台启动

> 正式 Story Task 门禁协议 v2 使用 Gate A 审查证据、Gate B 联合确认、Gate C 人工批准。历史验收记录、截图和 Legacy 独立工具保留旧编号。见 [接口迁移说明](GATE_SCHEMA_V2.md)。


## 1. 安装依赖（若未安装）

```powershell
cd D:\大创\anyclaw
pip install -r requirements.txt
```

## 2. 配置 API Key

确保 `.env` 中有 `QWEN_APIKEY=...`

## 3. 启动 Web 服务

**推荐（双击或命令行）：**

```text
D:\大创\anyclaw\scripts\start_frontend.bat
```

或 PowerShell：

```powershell
D:\大创\anyclaw\scripts\start_frontend.ps1
```

手动启动（已改为局域网可访问 `0.0.0.0`）：

```powershell
cd D:\大创\anyclaw
$env:PYTHONIOENCODING='utf-8'
python -m uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
```

- **本机**：http://127.0.0.1:8000/
- **组员（同一 WiFi）**：http://你的局域网IP:8000/（启动脚本会打印，如 `http://192.168.1.23:8000/`）

组员**不能**使用 `127.0.0.1`。不需要代理。

若组员进不去：确认服务在跑、同一局域网、Windows 防火墙允许 Python/8000 端口。

**组员不在同一 WiFi**：见 [FRONTEND_REMOTE.md](./FRONTEND_REMOTE.md)（推荐 ngrok 或云服务器）。

## 4. 功能对照

| 能力 | 界面位置 |
|------|----------|
| Hootsuite Composer | 左侧 Composer + 预设芯片 + 人工审核横幅 |
| 侧栏 AI | 右侧传播提示 / Skill 要点 |
| Sprinklr 快捷改稿 | 侧栏「更短/加 emoji/更严肃」→ `/api/posts/polish` |
| 平台预览 | 成稿区 X / Instagram 预览 Tab |
| Insert 回填 | 「Insert 回填到编辑器」按钮 |
| Floro 分场景 | 顶部：主动发帖 / 选题 / 回复 |
| 论据透明面板 | 底部卡片/列表/来源三视图 |
| 无证据即停 | 管道可视化 + 红色门控告警 |

## 5. API 端点

- `GET /api/health` `GET /api/meta`
- `POST /api/posts/generate` `POST /api/posts/topics` `POST /api/posts/polish`
- `POST /api/replies/generate` `POST /api/evidence`

## 6. 六阶段工作台的接口版本要求（S1-4C）

下表使用相对路径，前缀为 `/api/story-tasks/{id}`。先向 `POST /api/story-tasks` 提交 `topic` 和可选的 `user_materials`。创建成功后仍要检查 Ground 结果。

| 动作 | 请求 | 请求体 | 约束 |
|---|---|---|---|
| 生成方向 | `POST /plan/generate` | 任务设置和 `expected_plan_revision` | 非负整数，首次通常为 0 |
| 选择方向 | `POST /plan` | 仅 `{"candidate_id":"…"}` | 服务端检查候选与任务、方案版本、证据包的绑定。附加版本或方案全文会得到 422 |
| 提交修改意见 | `POST /feedback` | `instruction` 和 `expected_plan_revision` | 正整数，取自用户正在查看的方案 |
| 联合确认（Gate B） | `POST /confirm` | 任务设置和 `expected_plan_revision` | 使用打开确认弹窗时的版本，与已审查方案一致 |
| 进入创作 | `POST /enter-create` | 仅 `{"expected_plan_revision":1}`，1 为例值 | 正整数。已通过审查时无请求体或版本过期返回 409，空对象、类型错或额外字段返回 422 |
| 查看阻断原因或刷新状态 | `GET /api/story-tasks/{id}`（完整路径） | 无 | 不写门禁，不改阶段，不调模型 |
| 已存方案兼容检查 | `POST /gate-a/check`（旧版 `POST /gate-b/check`） | 空对象或无请求体 | 服务端读取版本和证据包。不得提交版本、证据包或结论。已评估的版本可被拒绝，工作台正常流程不调用 |
| 正式生成 | `POST /create` | 空对象或省略 | 路由只接受触发请求。LIVE 工作台已发出此请求（S1-5D）；门禁状态、证据包与稿件由后端读取，前端不得提交 |
| 正式评价 | `POST /api/evaluations/run`；`GET /api/evaluations/{evaluation_id}` | `task_id`、`content_version_id` 等真实绑定字段 | 生成成功后自动触发；已完成评价的版本优先复用已有结果 |
| Fact Lock 快照 | `GET /api/fact-locks/{version_id}/{evaluation_id}` | 无 | 只读展示；Part 2 恒为 `NOT_CONNECTED` |
| 正式修订 | `POST /api/revisions/run` | `content_version_id`、`evaluation_id`、`task_id`、`expected_content_sha256`、`max_iterations` | 同步返回各轮记录；事实安全阻断按后端原样展示 |
| 版本 / 证据只读 | `GET /api/content-versions?task_id=…`；`GET /api/evidence-packs/{pack_id}` | 无 | 仅服务当前会话查看与恢复 |

工作台在生成和确认时发送 `audience`、`genre`、`language`、`platform`、`audience_knowledge`、`user_requirements`。X 映射为 `twitter`。版本字段须为严格整数。必填字段缺失或类型非法一般返回 422，合法请求发生版本或阶段冲突时返回 409。各接口的业务前置条件仍然有效。

- 展示 0–3 个合格方向。无合格结果时提示补充材料或缩小范围。服务异常时提示检查未完成。
- 反馈会先作废旧方案。成功保存修订可能再次递增版本，始终读取响应中的版本。失败后重新读取状态，禁止沿用失效方案。
- Ground 与 Plan 刷新共用只读逻辑。切页后到达的响应要同步更新当前方案预览。确认或阶段推进可能不改变版本号，迟到的旧状态不得撤销这些操作。
- 修改工作台或接口适配脚本时，同步更新 HTML 中两处缓存版本号。
