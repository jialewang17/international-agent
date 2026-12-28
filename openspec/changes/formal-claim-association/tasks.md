# Tasks: Formal Claim Association (S1-2)

## 1. Baseline & reuse

- [x] 1.1 核对 HEAD / 原主工作区与 `wire-formal-create` Change，保留 S1-1 全部已验收代码与真实运行记录
- [x] 1.2 复核并复用 `DeterministicClaimExtractor`、`ClaimStore`、`SourceTextIndex`、`ContentVersionStore`、`EvidencePackStore`、Coverage 与 Evaluation Part 1
- [x] 1.3 将边界安全定位提取为 `api/text_anchor.py`，生成校验委托同一实现且行为不变

## 2. Formal Claim ↔ candidate evidence association

- [x] 2.1 `build_claim_evidence_association()` 仅按保存正文与 `SourceTextIndex` occurrence 做确定性关联；候选局部 ID 不进入正式 Claim ID 命名空间
- [x] 2.2 一条候选引用可映射多条正式 Claim（多句片段），一条 Claim 可关联多个 canonical evidence（多证据行/多 evidence_ids）
- [x] 2.3 候选片段完整覆盖 Claim 才建边；局部片段、无法定位、重复 candidate id、缺失/非法 evidence_ids、pack 外 evidence 均保留为 `PENDING_REVIEW`
- [x] 2.4 无候选引用的标题/问句/非事实性 Claim 全部保留在 `unlinked_claims`，不遗漏、不强行匹配、不默认通过
- [x] 2.5 `evidence_provenance` 分离证据存在、source 绑定、原始 span 可用性、语义支持（恒 `NOT_EVALUATED`）与来源核验（恒 `NOT_VERIFIED`）；禁止用 statement 伪造 `quote_original`
- [x] 2.6 真实 S1-1E 苏绣中英文样本离线回放通过（母稿 4 Claim/3 边/标题待核验；目标稿 6 Claim/5 边/问句待核验；original_span_available 全为 false）

## 3. Trusted evaluation input & HTTP integration

- [x] 3.1 `resolve_formal_evaluation_context()` 只读 Store 解析 task/version/Plan revision/master-target link/Claims/pack/association/provenance，失败关闭
- [x] 3.2 拒绝跨任务请求、错误 digest、缺失 pack/claim、未定位或跨版本 Claim、失效 master/target 关联与期间变更（`CONTENT_STALE`）
- [x] 3.3 `/api/evaluations/run` 正式版本返回 `evaluation_input`；Part 1 不因候选关联变为 PASS，无 Judge/分数/批准
- [x] 3.4 `/api/coverage/inspect` 正式版本返回 `claim_association`（同 sha 快照），legacy 返回 `None` 且行为不变
- [x] 3.5 重复执行不修改 ContentVersion/Claim/EvidencePack；不产生重复版本或 Claim

## 4. Verification

- [x] 4.1 新增 `tests/test_formal_claim_association.py` 24 项定向测试（含真实苏绣回放、多对多、无关联/部分片段、跨任务证据、版本/Claim 混用、缺失原文片段、正常原文片段夹具、并发变更模拟）
- [x] 4.2 定向测试通过（384 passed）
- [x] 4.3 全量离线回归通过（1092 passed）
- [x] 4.4 OpenSpec Change 与 specs 严格校验通过；`git diff --check` 通过
- [ ] 4.5 S1-3：接入真实 Evaluation Skill/Judge 使用本 Change 的输入契约（本轮不实施）
- [ ] 4.6 真实成稿的事实核验与人工质量批准（保持待完成）
