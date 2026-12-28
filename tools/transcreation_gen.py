"""Transcreation target-draft generation (S1-1C).

Consumes one trusted CreateContext and the Chinese Content Master, then
re-creates the story for the confirmed target language / audience / platform.
It does not retrieve evidence, write ContentVersion/Claim, or approve content.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Mapping

from tools.content_master_gen import (
    ContentMasterDraft,
    _evidence_projection,
    _task_projection,
)
from tools.generation_support import (
    GenerationSkillBundle,
    formal_output_rules,
    require_untagged_draft,
    GenerationSupportError,
    validate_evidence_map,
)

if TYPE_CHECKING:
    from api.create_service import CreateContext

OUTPUT_KEY_BY_GENRE = {
    "post": "post",
    "news": "article",
    "feature": "body",
    "indepth": "body",
    "script": "body",
    "faq": "body",
}
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:[-’'][A-Za-z]+)*")
ALLOWED_NON_CJK_SCRIPTS = ("LATIN", "CYRILLIC", "ARABIC", "HIRAGANA", "KATAKANA", "HANGUL")

TRANSCREATION_SYSTEM_PROMPT = "\n".join([
    "You are a deterministic cross-cultural Transcreation generator. Return JSON only.",
    "Highest priority: truthfulness > evidence scope > confirmed audience/format > style.",
    "Do not translate sentence by sentence. Re-organize the entry point, order, explanation",
    "density, structure and platform expression while preserving the master's facts and meaning.",
    "Never add years, numbers, identities, quotes, historical relations or causal claims",
    "that are absent from the canonical EvidencePack and Chinese Content Master.",
    "Do not equate Chinese cultural concepts with a foreign counterpart, and do not infer",
    "audience preference from nationality or stereotypes.",
    "Candidate evidence_map is not a fact-check result. Do not claim support, verification,",
    "Fact Lock, human approval or publication readiness.",
    "Only use the actual Transcreation method text injected in the user message.",
    "JSON string values must not contain unescaped ASCII double quotes. Escape them or use Chinese quotes “”; otherwise the JSON is invalid.",
    "Each evidence_map claim_text must be copied verbatim from one contiguous span of the actual target content. Do not paraphrase, abbreviate, or change punctuation inside the span.",
])


@dataclass(frozen=True)
class TargetDraft:
    task_id: str
    plan_revision: int
    evidence_pack_id: str
    genre: str
    format: str
    language: str
    content: str
    evidence_map: List[Dict[str, Any]] = field(default_factory=list)
    research_gaps: List[str] = field(default_factory=list)
    genre_output: Dict[str, Any] = field(default_factory=dict)


def _language_matches(content: str, language: str) -> bool:
    """Minimal obvious-script check; no model and no ratio threshold."""
    target = (language or "").strip().lower()
    if not target:
        return False
    if "chinese" in target or target in {"zh", "zh-cn", "中文"}:
        return bool(CJK_RE.search(content))
    latin_targets = ("english", "french", "spanish", "german", "portuguese", "italian")
    if target.startswith("en") or any(name in target for name in latin_targets):
        # Basic script guard only: require a real Latin phrase AND reject a
        # Chinese-dominant body that merely embeds a few English terms/names.
        latin_words = len(LATIN_WORD_RE.findall(content))
        cjk_chars = len(CJK_RE.findall(content))
        if latin_words < 3:
            return False
        if cjk_chars >= 15 and latin_words < 8:
            return False
        return True
    return sum(
        1 for char in content
        if not CJK_RE.match(char) and unicodedata.category(char).startswith("L")
    ) >= 3


def _optional_text(payload: Mapping[str, Any], key: str) -> str:
    if key not in payload or payload.get(key) is None:
        return ""
    value = payload.get(key)
    if not isinstance(value, str):
        raise GenerationSupportError("OUTPUT_INVALID", f"{key} must be a string")
    return value.strip()


def _optional_dict(payload: Mapping[str, Any], *keys: str) -> Dict[str, Any]:
    for key in keys:
        if key in payload and payload.get(key) is not None:
            value = payload.get(key)
            if not isinstance(value, dict):
                raise GenerationSupportError("OUTPUT_INVALID", f"{key} must be an object")
            return dict(value)
    return {}


def _optional_str_list(payload: Mapping[str, Any], key: str) -> List[str]:
    if key not in payload or payload.get(key) is None:
        return []
    value = payload.get(key)
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise GenerationSupportError("OUTPUT_INVALID", f"{key} must be a list of strings")
    return list(value)


def _optional_quotes(payload: Mapping[str, Any]) -> List[Any]:
    if "quotes_used" not in payload or payload.get("quotes_used") is None:
        return []
    value = payload.get("quotes_used")
    if not isinstance(value, list):
        raise GenerationSupportError("OUTPUT_INVALID", "quotes_used must be a list")
    return list(value)


def validate_genre_output(payload: Mapping[str, Any], *, genre: str, content: str) -> tuple[str, Dict[str, Any]]:
    """Validate optional companion fields and unify displayed text where needed."""
    if genre == "news":
        headline = _optional_text(payload, "headline")
        dateline = _optional_text(payload, "dateline")
        title_or_hook = _optional_text(payload, "title_or_hook") or headline
        wire_plan = _optional_dict(payload, "wire_plan")
        quotes_used = _optional_quotes(payload)
        unified = content
        if headline and not unified.startswith(headline):
            parts = [headline]
            if dateline:
                parts.append(dateline)
            parts.append(unified)
            unified = "\n\n".join(parts)
        elif dateline and dateline not in unified[:120]:
            unified = f"{dateline}\n\n{unified}"
        genre_output = {
            "headline": headline,
            "dateline": dateline,
            "wire_plan": wire_plan,
            "quotes_used": quotes_used,
            "title_or_hook": title_or_hook,
        }
        return unified, genre_output
    if genre == "post":
        title_or_hook = _optional_text(payload, "title_or_hook")
        unified = content
        if title_or_hook and not unified.startswith(title_or_hook):
            unified = f"{title_or_hook}\n\n{unified}"
        return unified, {
            "five_w": _optional_dict(payload, "5w", "five_w"),
            "hashtags": _optional_str_list(payload, "hashtags"),
            "title_or_hook": title_or_hook,
        }
    title_or_hook = _optional_text(payload, "title_or_hook")
    unified = content
    if title_or_hook and not unified.startswith(title_or_hook):
        unified = f"{title_or_hook}\n\n{unified}"
    return unified, {
        "title_or_hook": title_or_hook,
        "five_w": _optional_dict(payload, "5w", "five_w"),
        "hashtags": _optional_str_list(payload, "hashtags"),
    }


def genre_output_prompt_instruction(genre: str, output_key: str) -> str:
    """State existing contract fields without adding new required fields."""
    if genre == "news":
        return (
            f"必需字段：{output_key}（目标语正文，非空字符串）。"
            "现有可选配套字段：headline（字符串）、dateline（字符串）、"
            "title_or_hook（字符串）、wire_plan（对象）、quotes_used（数组）。"
            "仅在有依据时填写；不得编造标题、日期、引语或来源。"
        )
    if genre == "post":
        return (
            f"必需字段：{output_key}（目标语正文，非空字符串）。"
            "现有可选配套字段：five_w（对象）、hashtags（仅空数组）、"
            "title_or_hook（字符串）。仅在有依据时填写；不得编造标签、钩子或事实。"
        )
    return (
        f"必需字段：{output_key}（目标语正文，非空字符串）。"
        "现有可选配套字段：title_or_hook（字符串）、five_w（对象）、"
        "hashtags（仅空数组）。仅在有依据时填写；不得编造标题、标签或事实。"
    )


def build_transcreation_prompt(
    ctx: "CreateContext",
    master: ContentMasterDraft,
    skills: GenerationSkillBundle,
) -> str:
    target = ctx.task_context.language or "未确认"
    output_key = OUTPUT_KEY_BY_GENRE[skills.genre]
    return "\n\n".join([
        f"目标语言：{target}；体裁：{skills.genre}；格式：{skills.genre_format}。",
        "以中文母稿为事实与意义基础，按目标受众、平台和体裁做跨文化再创作，不是逐句翻译。",
        "已确认任务参数（不含用户原始资料正文）:",
        json.dumps(_task_projection(ctx), ensure_ascii=False),
        "已确认 NarrativePlan（叙事策略与结构基准）:",
        json.dumps(ctx.narrative_plan.model_dump(mode="json"), ensure_ascii=False),
        "中文 Content Master（事实/意义基准，候选事实尚未被独立核验）:",
        json.dumps({
            "title": master.title,
            "text": master.text,
            "evidence_map": master.evidence_map,
            "research_gaps": master.research_gaps,
            "master_language": master.master_language,
        }, ensure_ascii=False),
        "canonical EvidencePack（唯一事实来源）:",
        json.dumps(_evidence_projection(ctx), ensure_ascii=False),
        "实际加载的 Transcreation 方法正文（必须遵循）:",
        skills.loaded.text,
        formal_output_rules(),
        f"只输出 JSON 对象：{output_key}（目标语正文）、evidence_map、research_gaps。"
        f"{genre_output_prompt_instruction(skills.genre, output_key)}",
        "Skill 负责跨文化再创作方法与事实约束；本次返回结构只由当前目标稿子阶段 Schema 决定。"
        f"结构示例（内容仅为占位）：{{\"{output_key}\":\"目标语正文\","
        "\"evidence_map\":[{\"claim_id\":\"C1\",\"claim_text\":\"目标语正文中的原句\","
        "\"claim_type\":\"fact\",\"evidence_ids\":[\"当前EvidencePack中的id\"]}],"
        "\"research_gaps\":[]}",
        "evidence_map 的 claim_text 必须逐字复制最终目标语正文中实际存在的一段连续原文，禁止改写、缩写或改动片段内部标点；只引用当前 EvidencePack。"
        "JSON 字符串中的 ASCII 双引号必须转义为 \\\" 或改用中文引号“”；不得在字符串值内直接写未转义 ASCII 双引号。",
        "未提供依据的可选字段请省略，不得用常识填空。",
        "不得输出其它体裁正文兼容键；不得声明 language/task_id/evidence_pack_id 等系统字段。",
    ])


def parse_target_output(
    payload: Mapping[str, Any],
    *,
    ctx: "CreateContext",
    skills: GenerationSkillBundle,
) -> TargetDraft:
    output_key = OUTPUT_KEY_BY_GENRE[skills.genre]
    content = payload.get(output_key)
    if not isinstance(content, str) or not content.strip():
        other_keys = [k for k in OUTPUT_KEY_BY_GENRE.values() if k in payload and k != output_key]
        code = "OUTPUT_GENRE_KEY_MISMATCH" if other_keys else "OUTPUT_INVALID"
        raise GenerationSupportError(code, f"{output_key} must be a non-empty string")
    content = content.strip()
    target = str(ctx.task_context.language or "").strip()
    if not target:
        raise GenerationSupportError("TARGET_LANGUAGE_MISSING", "confirmed target language is required")
    gaps_raw = payload.get("research_gaps", [])
    if not isinstance(gaps_raw, list) or any(not isinstance(item, str) for item in gaps_raw):
        raise GenerationSupportError("OUTPUT_INVALID", "research_gaps must be a list of strings")
    gaps = [item.strip() for item in gaps_raw if item.strip()]
    content, genre_output = validate_genre_output(
        payload, genre=skills.genre, content=content)
    if not _language_matches(content, target):
        raise GenerationSupportError(
            "OUTPUT_LANGUAGE_MISMATCH", "target draft does not match the confirmed language")
    evidence_map = validate_evidence_map(
        payload.get("evidence_map"), text=content, evidence_pack=ctx.evidence_pack)
    require_untagged_draft(content, {**genre_output, "hashtags": payload.get("hashtags")})
    return TargetDraft(
        task_id=ctx.task_id,
        plan_revision=ctx.plan_revision,
        evidence_pack_id=ctx.evidence_pack_id,
        genre=skills.genre,
        format=skills.genre_format,
        language=target,
        content=content,
        evidence_map=evidence_map,
        research_gaps=gaps,
        genre_output=genre_output,
    )
