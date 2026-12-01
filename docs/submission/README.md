# 运行成果截图与说明（S0-4，2026-11-30）

本目录用于课程作业第 4 项与最终验收，按“证据类型”分组，避免把演示数据、离线替身和真实后端混在一起。

## 标识约定

| 标识 | 含义 |
|---|---|
| **LIVE** | 本机真实后端接口返回的数据（模型 Key 置空、未连接外部库；Ground 为本地知识库检索） |
| **OFFLINE** | 用离线替身（stub 模型 / 内置样本）驱动的界面，未调用真实模型 |
| **DEMO** | 前端演示适配器的预置数据，页面上有 `DEMO` 标记，不是后端生成 |
| **PROTOTYPE** | 静态交互原型，预置苏绣案例，不调用后端 |

采集环境：`feat/live-ground-integration` @ `976a979`，本机 `uvicorn`，浏览器 1920×1080 / 1440×900 / 390×844。
所有截图均不含 API Key、数据库密码、个人账号或本机绝对路径。

## 目录

### `live-local/` — 真实本地前后端运行（LIVE）

| 文件 | 内容 |
|---|---|
| `01-workbench-define-live.png` | 六阶段工作台 Define，LIVE 模式 |
| `02-ground-live.png` | 新建任务后的 Ground：3 条证据 / 2 个来源，证据状态 `NOT_EVALUATED` |
| `03-plan-not-connected.png` | Plan 阶段（未配置模型时的真实状态） |
| `04-create-blocked.png` | Create：Gate 未满足的阻断说明 |
| `05-create-blocked-reason.png` | 阻断原因展开 |
| `06-tools-page.png` | 旧版单次工具页（`/tools`） |
| `07-swagger.png` | Swagger，标题 `ChinaStory Agent` |
| `08-api-health.png` | `GET /api/health` |
| `09-api-meta.png` | `GET /api/meta` |

> `02-ground-live.png` 专门用于核实此前的“已返回 task_id 但 Ground 提示尚未创建任务”：确认是验收脚本读取过早，不是界面缺陷；界面现在会在请求期间显示“正在创建任务并检索资料…”，随后回填真实来源。

### `demo-interaction/` — DEMO 交互设计（DEMO）

Define → Ground → Plan → Gate A → Create → Audit → Approve 的演示流程。内容为前端演示适配器生成，页面标注 `DEMO`，**不代表后端生成或门禁通过**。

### `legacy-offline/` — 独立生成工具离线验收（OFFLINE）

| 文件 | 内容 |
|---|---|
| `01-blocked.png` | 无可用资料时被拦截：GROUND/B 为 `!`，其余阶段 `n/a`，0 个绿色 Gate |
| `02-success.png` | 独立草稿成功：A/C 为 `n/a`、B 为 `legacy`，并显示“本次实际执行”五步 |

### `prototype/` — 用户端原型（PROTOTYPE）

| 文件 | 内容 |
|---|---|
| `01-stage1-entry.png` | 文化分类与主题输入 |
| `02-directions-knowledge.png` | 苏绣三个故事方向 + 知识关系图 + 可追溯事实 |
| `03-generated-story.png` | 预置成稿、参考依据、发布侧栏 |
| `04-evidence-source.png` | 证据来源弹窗（摘录 / 来源 / 公开链接） |

原型位于 `frontend/prototype/user-story-demo.html`，访问 `GET /prototype`。

### `engineering/` — 测试与工程质量

| 文件 | 内容 |
|---|---|
| `workbench-1440.png` / `workbench-390.png` | 桌面与窄屏布局（无横向溢出） |
| `layout-metrics.json` | 两档宽度的 `overflowX`、远程字体请求、旧版 Gate 颜色计数、原型证据条数 |
| `TEST_SUMMARY.md` | 最终测试命令与结果 |

### `historical-live-model-kg/`

历史真实模型 / 图谱验证的**文字索引**（无截图，避免伪造）。详见该目录 README。

## 复现方式

```bash
python -m venv .venv
python -m pip install -r requirements-dev.txt
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
# 打开 http://127.0.0.1:8000/ , /tools , /prototype , /docs
python scripts/run_offline_tests.py
```

截图采集脚本：`scripts/frontend_e2e_capture.py`（工作台 DEMO 全流程 + LIVE 门禁），其余页面与原型由本轮临时 CDP 脚本采集，未纳入仓库。
