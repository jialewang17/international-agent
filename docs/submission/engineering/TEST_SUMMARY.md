# 最终测试记录（S0-4，2026-11-30）

环境：`feat/live-ground-integration` @ `976a979`，Python 3.12.14，pytest 9.1.1，Node 22（仅前端规则校验）。
运行方式：`python scripts/run_offline_tests.py`（进程内清空模型 Key、`GATE_B_ENABLE_LIVE=0`、`testpaths=tests`）。
外部调用：真实模型 0 次、数据库连接 0 次、Cypher 0 次。

| 组 | 命令（省略 `run_offline_tests.py`） | 结果 |
|---|---|---|
| 本轮新增缺陷 | `-q tests/test_frontend_rendering_safety.py` | **7 passed** |
| 前端契约 | `-q tests/test_frontend_s0_2d.py tests/test_midterm_frontend_contract.py tests/test_frontend_platform_and_layout.py tests/test_v21_contract_static.py` | **45 passed** |
| KG Reader | `-q tests/test_kg_suzhou_reader.py` | **50 passed** |
| 隔离全量 | `-q` | **829 passed** |

0 failed / 0 skipped / 0 xfail / 0 warnings。

## 相对 S0-2D 的测试变化

- 新增 `tests/test_frontend_rendering_safety.py`（7 项）：`esc` 转义合成 HTML、`safeHttpUrl` 拒绝 `javascript:`/`data:`/`file:`/裸标识、结构化 `detail` 不出现 `[object Object]`、证据面板“生成参考资料”语义、本地编辑状态与提交锁、Ground 链接协议校验、无远程字体、Swagger 标题与 AnyClaw 署名。
- `tests/test_frontend_s0_2d.py`、`tests/test_v21_contract_static.py`：本地定稿文案由“不改变 Gate 状态”更新为更明确的“不写入正式审核状态”，仍禁止客户端伪造 Gate C。
- 未删除任何既有断言，未新增 skip/xfail。

## 新增测试覆盖的真实缺陷

1. 旧版 `innerHTML` 直接拼接模型/用户/知识库文本（6 处渲染函数）。
2. Evidence 来源 `href` 只做 HTML 转义、未做协议校验。
3. 结构化 HTTP 错误（`detail` 为对象）显示为 `[object Object]`。
4. 全部检索资料被标为“已用于成稿”，与逐 Claim 支持/事实核验无关。
5. 本地修改/润色后仍沿用生成时的证据与审核语义。
6. 生成按钮与 Ctrl+Enter 可重复提交。
7. 远程 Google Fonts 请求。

## 历史基线

- S0-2C：793 passed → S0-2D：822 passed → 本轮：**829 passed**。
- KG Reader 始终为 50 项，未减少。
