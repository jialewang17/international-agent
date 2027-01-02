"""Reusable, deterministic support for formal Generation paths (S1-1B).

These helpers are intentionally independent from the Chinese content-master
prompt so later direct-target-language experiments can reuse them without
rewriting trusted context, Skill loading, model execution or output checks.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping

import yaml

from api.schemas import EvidencePack
from api.text_anchor import CLAIM_TRAILING_PUNCT, locate_claim_text_spans
from tools.story_post_gen import MAX_INJECTED_SKILL_CHARS
from utils.genre_contracts import check_selection, contract_for, skill_ids_for
from utils.path import get_config_path
from utils.skill_registry import (
    LoadedSkillSet,
    SkillLoadError,
    load_required_skills,
    resolve_always_on,
)

ALLOWED_CLAIM_TYPES = frozenset({
    "fact", "quote", "number", "causal", "interpretation", "scene_detail",
})
REQUIRED_ALWAYS_ON: tuple[str, ...] = ("intl_comm", "evidence_user_materials")
TRANSCREATION_SKILL_ID = "china_story_transcreation"
CLAIM_ID_RE = re.compile(r"^C[1-9][0-9]*$")


class GenerationSupportError(RuntimeError):
    def __init__(self, code: str, reason: str, *, category: str = ""):
        self.code = code
        self.reason = reason
        self.category = category
        self.answer_chars = None
        self.response_info = None
        super().__init__(reason)


def formal_output_rules() -> str:
    """All formal writing prompts use the same contract as the parser."""
    return (
        "本轮成稿不添加社交话题标签。资料、知识库、母稿或旧稿中的标签只作输入，"
        "不得自动沿用，也不得根据平台自行补标签。保留有原文依据的事实与专名。"
        "标题、正文、配套文案均不写话题标签；兼容字段 hashtags 省略或为空数组 []。"
        "不要为标签创建证据映射，也不要把标签伪装为事实。"
        "evidence_map 的 claim_type 只能取以下值之一：" + ", ".join(sorted(ALLOWED_CLAIM_TYPES)) + "。"
    )


# Match ordinary social tags, including Unicode letters and full-width hash.
# Do not confuse Markdown headings, C#, URI fragments or #123 with tags.
_SOCIAL_TAG = re.compile(r"(?<![a-zA-Z0-9_/#＃])[#＃](?=\w*[^\W\d_])\w+")


def require_untagged_draft(content: str, display: Mapping[str, Any]) -> None:
    """Check only proposed public text, never evidence, audit records or research gaps."""
    def tagged(value: Any) -> bool:
        if isinstance(value, str):
            return bool(_SOCIAL_TAG.search(value))
        if isinstance(value, Mapping):
            return any(tagged(k) or tagged(v) for k, v in value.items())
        if isinstance(value, (list, tuple)):
            return any(tagged(v) for v in value)
        return False

    if display.get("hashtags") or tagged(content) or tagged(display):
        raise GenerationSupportError(
            "OUTPUT_INVALID", "generated copy must omit social hashtags and leave hashtags empty"
        )


@dataclass(frozen=True)
class GenerationSkillBundle:
    genre: str
    genre_format: str
    skill_ids: tuple[str, ...]
    loaded: LoadedSkillSet
    method_skill_id: str


def _load_bundle(genre: str, *, include_transcreation: bool = False) -> GenerationSkillBundle:
    selected_genre, selected_format, issue = check_selection(genre, None)
    if issue is not None or not selected_genre:
        raise GenerationSupportError("INVALID_GENRE", "confirmed genre is not supported")
    contract = contract_for(selected_genre)
    genre_ids = skill_ids_for(selected_genre)
    if len(genre_ids) != 1 or genre_ids[0] != contract.skill_id:
        raise GenerationSupportError(
            "GENRE_CARD_AMBIGUOUS", "genre must map to exactly one method card")
    always_on, problems = resolve_always_on()
    missing = [sid for sid in REQUIRED_ALWAYS_ON if sid not in always_on]
    if problems or missing:
        raise GenerationSupportError(
            "ALWAYS_ON_MISSING",
            "required always_on skills are unavailable: " + (", ".join(sorted(missing)) or "registry problems"),
        )
    required = ["china_story_generation", genre_ids[0]]
    if include_transcreation:
        required.append(TRANSCREATION_SKILL_ID)
    required.extend(sid for sid in REQUIRED_ALWAYS_ON if sid not in required)
    try:
        loaded = load_required_skills(*required, max_total_chars=MAX_INJECTED_SKILL_CHARS)
    except SkillLoadError as exc:
        code = "SKILL_BUDGET_CONFLICT" if "budget" in str(exc.reason) else "SKILL_LOAD_FAILED"
        raise GenerationSupportError(code, str(exc)) from exc

    if contract.skill_id not in loaded.skill_ids:
        raise GenerationSupportError(
            "GENRE_CARD_MISSING", "confirmed genre method card was not injected")
    if contract.method_path not in loaded.files:
        raise GenerationSupportError(
            "METHOD_CARD_PATH_MISMATCH",
            f"loaded method card does not match contract: {contract.method_path}",
        )
    if include_transcreation and TRANSCREATION_SKILL_ID not in loaded.skill_ids:
        raise GenerationSupportError(
            "TRANSCREATION_MISSING", "transcreation method was not injected")
    for sid in REQUIRED_ALWAYS_ON:
        if sid not in loaded.skill_ids or f"TeamSkill::{sid}" not in loaded.text:
            raise GenerationSupportError(
                "ALWAYS_ON_NOT_INJECTED", f"required rule was not injected: {sid}")
    return GenerationSkillBundle(
        genre=selected_genre,
        genre_format=selected_format or contract.default_format,
        skill_ids=tuple(required),
        loaded=loaded,
        method_skill_id=contract.skill_id,
    )


def load_generation_skills(genre: str) -> GenerationSkillBundle:
    """Load the master-generation bundle with the shared injected-Skill budget."""
    return _load_bundle(genre)


def load_transcreation_skills(genre: str) -> GenerationSkillBundle:
    """Load master + transcreation reference with the same 40k budget."""
    return _load_bundle(genre, include_transcreation=True)


def get_model_profile_metadata(profile: str = "text_generation") -> Dict[str, str]:
    """Return non-secret configured provider/model/profile for diagnostics."""
    path = Path(get_config_path("model.yaml"))
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        block = cfg.get(profile) if isinstance(cfg.get(profile), dict) else {}
        return {
            "profile": profile,
            "provider": str(block.get("provider") or ""),
            "model": str(block.get("model") or ""),
        }
    except Exception:
        return {"profile": profile, "provider": "", "model": ""}


def _response_metadata(raw: Any) -> Dict[str, Any]:
    meta = getattr(raw, "response_metadata", None)
    return dict(meta) if isinstance(meta, Mapping) else {}


def response_diagnostics(raw: Any) -> Dict[str, Any]:
    """Safe, non-secret response metadata (never includes reasoning text)."""
    meta = _response_metadata(raw)
    usage = getattr(raw, "usage_metadata", None)
    if usage is None:
        usage = meta.get("token_usage") or meta.get("usage")
    finish = meta.get("finish_reason") or meta.get("stop_reason")
    additional = getattr(raw, "additional_kwargs", None)
    reasoning_present = bool(
        (isinstance(additional, Mapping) and (
            additional.get("reasoning_content") or additional.get("reasoning")))
        or (meta.get("reasoning_content") or meta.get("reasoning"))
        or getattr(raw, "reasoning_content", None)
    )
    return {
        "response_type": type(raw).__name__,
        "finish_reason": finish,
        "usage_metadata": dict(usage) if isinstance(usage, Mapping) else usage,
        "reasoning_metadata_present": reasoning_present,
    }


def extract_formal_answer(raw: Any) -> tuple[str, Dict[str, Any]]:
    """Extract only the formal answer from a model response.

    Supports plain string content, text content blocks (LangChain/OpenAI
    formats), and ignores reasoning/thinking fields or blocks. Never falls
    back to reasoning/hidden text.
    """
    content = getattr(raw, "content", None)
    if content is None and isinstance(raw, Mapping) and "content" in raw:
        content = raw.get("content")
    if content is None and isinstance(raw, (str, list, Mapping)):
        content = raw
    parts: List[str] = []
    block_types: List[str] = []
    ignored_reasoning_blocks = 0
    content_type = type(content).__name__

    def _take_block(block: Any) -> None:
        nonlocal ignored_reasoning_blocks
        if isinstance(block, str):
            parts.append(block)
            return
        if isinstance(block, Mapping):
            btype = str(block.get("type") or "")
            block_types.append(btype or "mapping")
            if btype in {"reasoning", "thinking", "redacted_reasoning", "reasoning_content"}:
                ignored_reasoning_blocks += 1
                return
            if btype in {"text", "output_text", "json"} or not btype:
                value = block.get("text")
                if isinstance(value, str):
                    parts.append(value)
            return
        btype = str(getattr(block, "type", "") or type(block).__name__)
        block_types.append(btype)
        if getattr(block, "type", "") in {"reasoning", "thinking", "redacted_reasoning", "reasoning_content"}:
            ignored_reasoning_blocks += 1
            return
        value = getattr(block, "text", None)
        if isinstance(value, str):
            parts.append(value)

    if isinstance(content, str):
        parts.append(content)
        source = "string"
    elif isinstance(content, list):
        for block in content:
            _take_block(block)
        source = "text_blocks" if parts else "empty"
    elif isinstance(content, Mapping):
        _take_block(content)
        source = "text_block" if parts else "empty"
    else:
        source = "empty"
    text = "".join(parts)
    info = {
        "content_type": content_type,
        "answer_source": source,
        "content_block_types": block_types,
        "ignored_reasoning_blocks": ignored_reasoning_blocks,
        "answer_chars": len(text),
        "answer_blocks_present": bool(parts),
    }
    info.update(response_diagnostics(raw))
    return text, info


def _contains_json_object(suffix: str) -> bool:
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        idx = suffix.find("{", pos)
        if idx < 0:
            return False
        try:
            obj, _ = decoder.raw_decode(suffix, idx)
            if isinstance(obj, dict):
                return True
        except Exception:
            pass
        pos = idx + 1


def _json_error(category: str, answer_chars: int, info: Dict[str, Any]) -> GenerationSupportError:
    exc = GenerationSupportError(
        "OUTPUT_INVALID", f"unparseable model JSON: {category}", category=category)
    exc.answer_chars = answer_chars
    exc.response_info = dict(info)
    return exc


_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"^\s*<think\b[^>]*>.*", re.DOTALL | re.IGNORECASE)


def _strip_think_blocks(text: str) -> str:
    """Remove reasoning-model <think> blocks that some providers inline in content."""
    text = _THINK_BLOCK.sub("", text).strip()
    if "<think" in text.lower() and not re.search(r"</think\s*>", text, re.IGNORECASE):
        text = _THINK_OPEN.sub("", text).strip()
    return text


def parse_model_json(raw: Any) -> Dict[str, Any]:
    """Parse one formal JSON object from extracted answer text.

    Categories: empty_output, invalid_json, truncated_json,
    multiple_json_objects, json_not_an_object.
    """
    answer, info = extract_formal_answer(raw)
    cleaned = _strip_think_blocks(answer.strip())
    if not cleaned:
        raise _json_error("empty_output", len(answer), info)
    fenced = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    parsed_ok = True
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed_ok = False
        parsed = None
    if parsed_ok:
        if isinstance(parsed, dict):
            return parsed
        raise _json_error("json_not_an_object", len(answer), info)
    start = cleaned.find("{")
    if start >= 0:
        try:
            obj, end = json.JSONDecoder().raw_decode(cleaned, start)
        except json.JSONDecodeError:
            stripped = cleaned.rstrip()
            category = (
                "truncated_json"
                if stripped.startswith("{") and not stripped.endswith(("}", "]"))
                else "invalid_json"
            )
            raise _json_error(category, len(answer), info)
        if _contains_json_object(cleaned[end:]):
            raise _json_error("multiple_json_objects", len(answer), info)
        if isinstance(obj, dict):
            return obj
        raise _json_error("json_not_an_object", len(answer), info)
    category = (
        "truncated_json"
        if cleaned.startswith("[") and not cleaned.rstrip().endswith("]")
        else "invalid_json"
    )
    raise _json_error(category, len(answer), info)


def _claim_text_locates(text: str, claim_text: str) -> bool:
    """Locate an exact candidate span, tolerating sentence-final punctuation.

    Delegates to the shared boundary-safe anchor; see ``api.text_anchor``.
    """
    return bool(locate_claim_text_spans(text, claim_text))


def _canonical_span(item: Any) -> Any | None:
    for span in item.spans or []:
        if isinstance(span.text, str) and span.text.strip() and span.source_id == item.source_id:
            return span
    return None


def validate_evidence_map(
    value: Any,
    *,
    text: str,
    evidence_pack: EvidencePack,
) -> List[Dict[str, Any]]:
    """Validate candidate references without producing semantic support verdicts.

    One claim keeps one stable claim_id and may link several canonical evidence
    items through evidence_links. The top-level source fields are filled only
    when exactly one evidence item is present; multi-evidence rows must not
    pretend all evidence came from one source.
    """
    if not isinstance(value, list) or not value:
        raise GenerationSupportError("EVIDENCE_MAP_MISSING", "evidence_map is required")
    by_id = {item.evidence_id: item for item in evidence_pack.items}
    sources = {source.source_id: source for source in evidence_pack.sources}
    result: List[Dict[str, Any]] = []
    seen_claim_ids: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, Mapping):
            raise GenerationSupportError("EVIDENCE_MAP_INVALID", f"evidence_map[{index}] is not an object")
        claim_id = raw.get("claim_id")
        claim_text = raw.get("claim_text")
        claim_type = raw.get("claim_type")
        if (not isinstance(claim_id, str) or not CLAIM_ID_RE.match(claim_id.strip())
                or not isinstance(claim_text, str) or not claim_text.strip()):
            raise GenerationSupportError("EVIDENCE_MAP_INVALID", f"evidence_map[{index}] has invalid claim_id or claim_text")
        if not isinstance(claim_type, str) or claim_type not in ALLOWED_CLAIM_TYPES:
            raise GenerationSupportError(
                "EVIDENCE_MAP_INVALID",
                f"evidence_map[{index}].claim_type must be one of: " + ", ".join(sorted(ALLOWED_CLAIM_TYPES)),
            )
        claim_id = claim_id.strip()
        claim_text = claim_text.strip()
        if claim_id in seen_claim_ids:
            raise GenerationSupportError("DUPLICATE_CLAIM_ID", f"duplicate claim_id: {claim_id}")
        seen_claim_ids.add(claim_id)
        if not _claim_text_locates(text, claim_text):
            raise GenerationSupportError("CLAIM_TEXT_UNLOCATED", f"evidence_map[{index}] is not in master text")
        evidence_ids = raw.get("evidence_ids")
        if not isinstance(evidence_ids, list) or not evidence_ids:
            raise GenerationSupportError("EVIDENCE_ID_MISSING", f"evidence_map[{index}] has no evidence_id")
        if any(not isinstance(eid, str) or not eid.strip() for eid in evidence_ids):
            raise GenerationSupportError("EVIDENCE_ID_MISSING", f"evidence_map[{index}] has invalid evidence_id")
        if len(set(evidence_ids)) != len(evidence_ids):
            raise GenerationSupportError("DUPLICATE_EVIDENCE_ID", f"evidence_map[{index}] repeats evidence_id")
        links = []
        for eid in evidence_ids:
            item = by_id.get(eid)
            if item is None:
                raise GenerationSupportError("EVIDENCE_ID_MISSING", f"unknown evidence_id: {eid}")
            source = sources.get(item.source_id)
            if source is None:
                raise GenerationSupportError("SOURCE_MISSING", f"canonical source missing for {eid}")
            span = _canonical_span(item)
            notes = ["candidate linkage only; semantic support NOT_EVALUATED; Part 1 pending"]
            if span is None:
                notes.append("ORIGINAL_SPAN_MISSING; statement is evidence summary")
            if not source.source_type:
                notes.append("SOURCE_TYPE_UNKNOWN")
            if not source.uri:
                notes.append("SOURCE_LOCATOR_MISSING")
            links.append({
                "evidence_id": item.evidence_id,
                "source_id": item.source_id,
                "source_type": source.source_type or "",
                "source_name": source.title or "",
                "locator": source.uri or "",
                "quote_original": span.text.strip() if span is not None else "",
                "statement": item.statement,
                "original_span_available": span is not None,
                "notes": "; ".join(notes),
            })
        single = links[0] if len(links) == 1 else None
        notes = ["candidate linkage only; semantic support NOT_EVALUATED; Part 1 pending"]
        if len(links) > 1:
            notes.append("MULTI_EVIDENCE_USE; see evidence_links")
        if single is None:
            notes.append("SOURCE_FIELDS_NOT_COLLAPSED")
        result.append({
            "claim_id": claim_id,
            "claim_text": claim_text,
            "claim_type": claim_type,
            "evidence_ids": list(evidence_ids),
            "evidence_links": links,
            "quote_original": single["quote_original"] if single else "",
            "source_type": single["source_type"] if single else "",
            "source_name": single["source_name"] if single else "",
            "locator": single["locator"] if single else "",
            "scope": raw.get("scope") if isinstance(raw.get("scope"), str) else "",
            "support_status": "NOT_EVALUATED",
            "action": "needs_human",
            "notes": "; ".join(notes),
        })
    return result
