"""Unverified creative draft fallback for topics missing from the evidence base.

This is an explicit, user-initiated escape hatch when Ground returns zero
verifiable evidence. It NEVER fabricates sources, statistics, quotes, official
statements or links, NEVER writes an EvidencePack, NEVER changes the workflow
stage, and NEVER runs Gate A. The result is labelled UNVERIFIED_DRAFT so both
the API and the UI make its status unmistakable.
"""
from __future__ import annotations

import json
from typing import Any, Dict

from api import plan_service
from api.model_output import extract_json_object

DISCLAIMER = (
    "这是未经证据核验的创作灵感草稿：仅供构思参考，不能直接作为事实发布。"
    "正式成稿请补充带来源的权威资料，或改用知识库/图谱已覆盖的主题。"
)

_PROMPT = """你是中国故事国际传播的写作助手。用户选择的主题在当前已核验知识库与非遗图谱中
没有可溯源证据，用户明确选择先要一份【未核验创作灵感草稿】。

硬性规则：
1. 只基于通识提供叙事框架、表达角度与写作建议；不得编造具体年份、统计数字、
   人名、机构名称、引文、官方表态或来源链接。
2. 凡是不确定的事实，只写进 open_questions 并标注「待核实」，绝不在正文里
   当作已确认事实陈述。
3. 正文用目标语言撰写，语气客观、克制，不使用夸张宣传语。
4. 只输出严格 JSON，不要任何其他文字：
{{"title":"...","central_message":"...","body":"...","open_questions":["..."]}}

【任务简报】
{brief}

【用户补充要求】
{requirements}
"""


def generate_unverified_draft(session: Any) -> Dict[str, Any]:
    """Return a clearly labelled unverified draft; side-effect free."""
    task = session.task
    brief = plan_service._task_brief(task) or f"- 主题 topic：{task.topic}"
    prompt = _PROMPT.format(
        brief=brief,
        requirements=(task.user_requirements or "（无）").strip(),
    )
    model = plan_service._default_model()
    raw = plan_service._call_model(model, prompt)
    payload = extract_json_object(raw)
    try:
        title = str(payload.get("title") or "").strip()
        central = str(payload.get("central_message") or "").strip()
        body = str(payload.get("body") or "").strip()
        questions = payload.get("open_questions") or []
        if not isinstance(questions, list):
            questions = [str(questions)]
        questions = [str(q).strip() for q in questions if str(q).strip()][:8]
    except Exception as exc:  # noqa: BLE001 - malformed payload must not fake a draft
        raise plan_service.PlanServiceError(
            "MODEL_OUTPUT_INVALID", "草稿输出字段不合法，未生成草稿，请重试。"
        ) from exc
    if not body:
        raise plan_service.PlanServiceError(
            "MODEL_OUTPUT_INVALID", "草稿正文为空，未生成草稿，请重试。"
        )
    return {
        "draft": {
            "title": title or task.topic,
            "central_message": central,
            "body": body,
            "open_questions": questions,
        },
        "verification_status": "UNVERIFIED_DRAFT",
        "evidence_pack_id": None,
        "gate_a": "NOT_RUN",
        "disclaimer": DISCLAIMER,
    }
