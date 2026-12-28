# Tasks: Wire Formal Create

## 1. 基线与约束

- [x] 1.1 核对当前 HEAD、origin/main、工作区与 OpenSpec 状态
- [x] 1.2 核对 story_session / workflow / gate_b_service / story_router / evidence_store 接口
- [x] 1.3 建立 `wire-formal-create` Change；本轮不归档

## 2. Gate B 证据包绑定

- [x] 2.1 WorkflowState 增加 `evidence_checked_pack_id: Optional[str] = None`
- [x] 2.2 Plan 更新时清除该字段
- [x] 2.3 set_evidence_status 更新判定时先清除旧绑定
- [x] 2.4 只有明确提供 revision + pack 且通过守卫的可信写入才记录绑定
- [x] 2.5 snapshot.workflow 增加只读投影
- [x] 2.6 不开放客户端写入 Gate B 判定或该字段的接口

## 3. CreateContext 服务

- [x] 3.1 新增 `api/create_service.py`
- [x] 3.2 复用 `assert_create_ready`，校验 task/plan/evidence 身份与版本
- [x] 3.3 校验 Gate A 人类确认、Gate B system 判定与 SUFFICIENT
- [x] 3.4 校验 canonical EvidencePack、pack 绑定与 plan evidence 引用
- [x] 3.5 深拷贝返回快照，不改 Store、不调用模型、不生成内容

## 4. 测试与验收

- [x] 4.1 新增 `tests/test_create_context.py`，覆盖 22 项场景
- [x] 4.2 定向测试通过
- [x] 4.3 全量离线回归通过
- [x] 4.4 生成 S1-1A 报告与审查包

## 5. S1-1B 中文 Content Master

- [x] 5.1 复用严格 Skill 加载与 always_on 规则，不修改六体裁方法正文
- [x] 5.2 新增中文母稿 Prompt、ContentMasterDraft 与确定性输出校验
- [x] 5.3 建立单任务生成预约、模型外锁调用与前后二次校验
- [x] 5.4 使用独立 StepAudit 记录仅完成到母稿候选，不标记完整 C00–C06

## 6. 历史后续任务（已由第 9–10 节完成，保留索引）

- [x] 6.1 正式生成执行前后二次校验与并发预约（S1-1C/1D）
- [x] 6.2 ContentVersion 安全写入与 Claim 快照（S1-1D）
- [x] 6.3 Transcreation 与平台适配接线（S1-1C/1D）
- [x] 6.4 正式 HTTP 入口与兼容转发接线（S1-1D）

## 7. S1-1B-FIX 契约修正

- [x] 7.1 候选 evidence_map 不再标记 supported/unsupported，统一为 NOT_EVALUATED
- [x] 7.2 Prompt 排除原始 user_materials，事实输入仅来自 canonical EvidencePack
- [x] 7.3 严格 title/text/research_gaps/claim_id/evidence_id 字符串契约与中文母稿检测
- [x] 7.4 显式校验 always_on 注入与体裁方法卡路径，不静默截断
- [x] 7.5 未知 task_id 与真实生成预约冲突使用不同错误码

## 8. 历史后续依赖（已由第 9–11 节完成，保留索引）

- [x] 8.1 S1-1D 保护 CREATE → REVISE_AUDIT，要求实际生成并成功保存内容版本
- [x] 8.2 S1-1C 实施 Transcreation
- [x] 8.3 S1-1D 实施最终输出契约与正式 HTTP 入口
- [x] 8.4 正式入口已接线，Legacy 行为保留

## 9. S1-1C Transcreation

- [x] 9.1 复用 Skill Registry 实际加载 transcreation.md，并纳入 40000 字符共享预算
- [x] 9.2 新增目标稿内部契约与六体裁正文键严格校验
- [x] 9.3 新增同预约、同可信上下文的两阶段编排与两次模型调用
- [x] 9.4 候选 Claim 保持稳定 ID，多证据使用独立 evidence_links
- [x] 9.5 两阶段之间/目标稿后二次校验，失败释放预约且不写 ContentVersion/Claim

## 10. S1-1D 正式 Create 接线

- [x] 10.1 扩展 ContentVersion 角色/语言/master_ref/Plan/genre/配套输出/候选引用字段
- [x] 10.2 同一预约覆盖生成、保存与推进，完成前后上下文复核
- [x] 10.3 保存母稿/目标稿两版与各自 Claim 快照，失败补偿并保留既有数据
- [x] 10.4 保护正式 CREATE → REVISE_AUDIT 推进与母稿不可批准
- [x] 10.5 新增正式 HTTP 入口并让 /api/posts/generate 对正式任务安全转发
- [x] 10.6 补齐六体裁配套输出、中文主体语言检查、真实线程并发与失败恢复测试

## 11. S1-1D-FIX 审查修正

- [x] 11.1 母稿保存内容包含标题并覆盖标题候选引用；目标稿合并 post/body 展示标题
- [x] 11.2 两阶段 StepAudit 独立保存；正式保存推进后真实记录 C06（PENDING/不发布）
- [x] 11.3 正式提交锁与通用 advance 共用，防止绑定/推进间并发插队
- [x] 11.4 正式 HTTP 入口拒绝任意伪造请求字段（extra=forbid）
- [x] 11.5 补齐目标语言反例、母稿/目标稿保存、审计与推进并发测试

## 12. S1-1E 真实模型集成与成稿验收

- [x] 12.1 C06 六问自检/移交字段补齐，事实与跨语言一致性如实标待核验
- [x] 12.2 提交最终比较原始生成上下文；审计保存失败补偿回归
- [x] 12.3 语言反例、体裁 Prompt 字段与合法 CREATE 阶段 Legacy 冲突测试
- [x] 12.4 苏绣真实 HTTP 全链路执行（最终复验成功：Plan/Gate B/母稿/目标稿 4 次真实调用，版本、Claim、审计与 REVISE_AUDIT 落库）
- [ ] 12.5 实际成稿质量与人工验收（保持待完成，不自动等同于事实核验/批准）

## 13. S1-1E-FIX 结构化输出诊断与修复

- [x] 13.1 新增内容块/推理隔离的正式答案提取与严格 JSON 分类（空/非法/截断/多对象/非对象）
- [x] 13.2 新增脱敏生成诊断 Store、本地调试正式答案样本与失败 HTTP diagnostic_id
- [x] 13.3 官方确认 GLM-5.2 支持 JSON Mode；Formal Create 两阶段绑定 response_format=json_object
- [x] 13.4 Prompt 增加子阶段 Schema 说明、JSON 示例与字符串双引号转义要求
- [x] 13.5 候选 claim_text 句末标点容忍定位；实时失败根因：未转义 ASCII 双引号（已修）/句末标点（已离线修）
- [x] 13.6 真实完整复验取得母稿/目标稿与 REVISE_AUDIT（S1-1E 最终复验成功）

## 14. S1-1E 最终真实复验

- [x] 14.1 真实母稿样本离线回放 6/6 候选引用通过；标点容忍定位加词边界保护（数字/拉丁词截断不误匹配）
- [x] 14.2 母稿与目标稿 Prompt 要求 claim_text 逐字复制实际正文连续片段
- [x] 14.3 真实苏绣任务：Plan 1 + Gate B 1 + Create 母稿/目标稿 2 = 4 次调用；两版 ContentVersion、master_ref、Claim 快照、StepAudit 与 REVISE_AUDIT 成功
- [ ] 14.4 真实成稿人工质量验收（保持待完成；事实核验/批准未执行）
