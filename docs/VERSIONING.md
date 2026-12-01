# 版本口径说明（S0-5）

仓库里同时存在几个“版本号”，它们描述的是不同层面，**不应强行合并成一个数字**，也不代表已经发布。

| 层面 | 当前值 | 定义位置 | 含义 / 变更规则 |
|---|---|---|---|
| Python 包（底座） | `anyclaw 0.1.0` | `pyproject.toml` | 继承自 AnyClaw 底座；改名/升版会影响安装与 CLI，需单独评审 |
| API / META 契约 | `0.7.0-v6.1-six-genre` | `api/main.py`（`META["version"]`、`FastAPI(version=...)`） | 对外可见的接口与数据形状版本；变更需同步 `/api/meta`、前端与测试 |
| 规范版本 | `v2.1` | 根目录 `SPEC-..._v2.1_...md` | 研究架构与工作流口径；不随代码小改而变 |
| 内部阶段 | `S0-5` | 交付报告与提交信息 | 团队里程碑编号，**不是** Git tag，也不对外承诺 |
| 计划发布标签（建议） | `v0.9.0-s0.5` | 仅本文件与 S0-5 报告建议 | 需负责人批准后手工创建 annotated tag 与 Release；当前**不存在**该 tag/Release |

## 使用约定

- README、Swagger 标题、页面页脚只展示产品名 `ChinaStory Agent`，不展示内部阶段号。
- 对外说明“当前能力”时引用 `docs/IMPLEMENTATION_STATUS.md`，不引用内部阶段号推断完成度。
- 修改 `META["version"]` 或 `FastAPI(version=...)` 视为契约变更，必须同时更新测试与交付说明。
- `pyproject.toml` 的包版本暂不与 API 版本对齐；打包发布前再统一（当前 `pip install .` 未验证）。

## 与远程的关系

`origin/main @ e7188d1` 已在 `integration/s0-5` 本地工作区完成合并准备（冲突已解决、测试 904 passed），但**尚未创建 merge commit、未推送**。在负责人确认并生成最终提交前，**不得**以任何一方的版本号宣称“已发布”。
