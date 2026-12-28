# Proposal: Formal Claim Association (S1-2)

## Why

S1-1E 已在正式 ContentVersion 中保存真实中文母稿/目标稿、确定性提取的 Claim 快照和模型返回的候选 `evidence_map`，但这些数据尚未建立可追溯关联：候选行使用局部 `C1/C2` 编号，正式 Claim 使用稳定 `clm_...` 编号，Evaluation 与 Coverage 只能看到彼此孤立的快照。S1-2 需要在既有 DeterministicClaimExtractor、ClaimStore、SourceTextIndex、ContentVersionStore、EvidencePackStore 之上补齐确定性的候选-正式 Claim-证据关联与评价输入契约，为 Evaluation Skill 接入做准备。

## What Changes

- 新增 `api/text_anchor.py`：生成契约与 S1-2 关联共享的边界安全文本定位（精确/句末标点容忍，ASCII 词与数字边界保护）。
- 新增 `api/formal_claim_association.py`：从正式 ContentVersion、其 ClaimStore 快照与 canonical EvidencePack 计算确定性的候选 `evidence_map` → 正式 Claim 关联；保留全部待核验项与原片段/来源状态。
- 正式版本在 `/api/evaluations/run` 返回可信 `evaluation_input`（不改变 Part 1 的未绑定与阻断语义，不接入 Judge、不生成分数）；在 `/api/coverage/inspect` 返回 `claim_association`。
- 不修改生成 Skill、方法正文、六体裁方法、ClaimStore 写语义、Evaluation Judge/算法、Revision Loop、Gate C 或前端；不实现 S1-3 Evaluation Skill。

## Capabilities

### Modified Capabilities

- `content-creation`：正式版本候选引用与确定性 Claim 关联契约、原始片段与来源状态分离。
- `china-story-evaluation`：正式评价输入契约与现有 Evaluation/Coverage 接口的只读接入。

## Impact

- 源码：新增 `api/text_anchor.py`、`api/formal_claim_association.py`；更新 `api/main.py`、`tools/generation_support.py`（定位逻辑委托共享工具，行为不变）；新增 `tests/test_formal_claim_association.py`。
- 仍为单进程内存 Store；不引入数据库、不引入真实模型调用、不写 Claim/ContentVersion、不产生虚假分数或批准。
- Evaluation Skill 真实接入留待下一阶段，消费本 Change 输出的评价输入契约。
