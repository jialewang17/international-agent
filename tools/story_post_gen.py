"""主动传播：基于 5W + 本地论据 RAG，生成「讲好中国故事」海外平台帖文（供人工审核）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

from model.factory import get_text_generation_model
from tools.kb_local import (
    build_persona,
    check_theme_evidence_alignment,
    guess_categories,
    normalize_category,
    resolve_platform,
    retrieve_statements,
)
from utils.path import get_prompt_dir
from tools.genre_router import resolve_selection, skill_ids_for_genre
from tools.user_materials import merge_evidence, normalize_user_materials
from api.evidence_adapter import EvidenceAdapterError, build_evidence_pack
from utils.genre_contracts import (
    METHOD_DIR,
    OUTPUT_BODY,
    OUTPUT_POST,
    OUTPUT_WIRE,
    contract_for,
)
from utils.skill_registry import (
    LoadedSkillSet,
    SkillLoadError,
    load_required_skills,
    resolve_always_on,
)
from utils import step_audit as sa
from utils.step_audit import StepAudit


logger = logging.getLogger("chinastory.tool.story_post_gen")


STORY_THEMES = [
    "food",
    "culture",
    "Chinese region",
    "celebrity",
    "language",
    "sports",
    "women and children rights",
    "governance",
]


def _load_template(name: str) -> str:
    return (get_prompt_dir() / name).read_text(encoding="utf-8")


# 单轮注入的技能正文上限（远大于六张体裁卡中最大的一张，仅作异常保护）。
MAX_INJECTED_SKILL_CHARS = 40000


def _skill_block_for(skill_ids: List[str], skill_text: Optional[str]) -> str:
    """返回要注入 prompt 的技能正文；调用方未预加载时走严格加载器。

    严格加载失败会抛 SkillLoadError —— 生成链路必须显式失败，
    不允许把 "(no skill loaded)" 写进 prompt 却继续生成（P0 §3/§4）。
    """
    if skill_text is not None:
        return skill_text.strip()
    loaded = load_required_skills(*skill_ids, max_total_chars=MAX_INJECTED_SKILL_CHARS)
    return loaded.text


def _llm_text(prompt: str) -> str:
    model = get_text_generation_model()
    result = model.invoke([HumanMessage(content=prompt)])
    raw = getattr(result, "content", "") or ""
    if isinstance(raw, list):
        raw = "".join((x.get("text", "") if isinstance(x, dict) else str(x)) for x in raw)
    return str(raw).strip()


def _pipeline_state(
    *,
    genre: str,
    skill_ids: List[str],
    n_user: int,
    n_local: int,
    evidence_ok: bool,
    aligned: bool,
    has_draft: bool,
    audit: Optional[StepAudit] = None,
) -> Dict[str, Any]:
    """Legacy single-shot run state derived from the real C00-C06 audit.

    This composer does not produce a NarrativePlan, so Gate A (joint task +
    plan confirmation), the plan-level Gate B and Gate C never run. Statuses
    must not contradict ``step_audit``: a step that did not run is ``n/a``,
    never ``ok``.
    """
    records = {k: v.get("status") for k, v in (audit.records.items() if audit else [])}

    def st(step_id: str) -> Optional[str]:
        return records.get(step_id)

    if audit is None:
        # Backward-compatible view for direct callers/tests that pass the old
        # arguments only (no audit). The runtime path always passes ``audit``
        # and therefore uses the actual C00-C06 records below.
        c00_ok = True
        c01_ok = bool(evidence_ok)
        c01_blocked = not c01_ok
        c02_ok = bool(skill_ids)
        c02_failed = False
        c04_failed = c05_failed = False
    else:
        c00_ok = st("C00") == sa.STATUS_OK
        c01_ok = st("C01") == sa.STATUS_OK
        c01_blocked = st("C01") in (sa.STATUS_BLOCKED, sa.STATUS_FAILED)
        c02_ok = st("C02") == sa.STATUS_OK
        c02_failed = st("C02") in (sa.STATUS_BLOCKED, sa.STATUS_FAILED)
        c04_failed = st("C04") in (sa.STATUS_BLOCKED, sa.STATUS_FAILED)
        c05_failed = st("C05") in (sa.STATUS_BLOCKED, sa.STATUS_FAILED)

    stages = [
        {
            "id": "DEFINE", "label": "Define",
            "status": "ok" if c00_ok else ("stop" if st("C00") else "n/a"),
            "detail": genre or "post",
        },
        {
            "id": "GROUND", "label": "Ground",
            "status": "ok" if c01_ok else ("stop" if c01_blocked else "n/a"),
            "detail": f"用户{n_user}/本地{n_local}" if (c01_ok or c01_blocked) else "未执行",
        },
        {
            "id": "PLAN", "label": "Plan",
            "status": "n/a",
            "detail": "独立生成不产出 NarrativePlan",
        },
        {
            "id": "CREATE", "label": "Create",
            "status": "legacy" if has_draft else ("stop" if (c04_failed or c05_failed) else "n/a"),
            "detail": (
                "独立草稿（非正式 Create）" if has_draft
                else ("输出未通过契约" if (c04_failed or c05_failed) else "未进入生成")
            ),
        },
        {
            "id": "REVISE_AUDIT", "label": "Revise & Audit",
            "status": "n/a", "detail": "未执行",
        },
        {
            "id": "APPROVE", "label": "Approve",
            "status": "n/a", "detail": "未执行",
        },
    ]
    gates = [
        {
            "id": "A", "label": "Task Confirmation", "status": "n/a",
            "detail": "独立生成不执行正式 Gate A",
        },
        {
            "id": "B", "label": "Evidence Exception",
            "status": "legacy" if (c01_ok and evidence_ok and aligned) else ("stop" if c01_blocked else "n/a"),
            "detail": (
                "旧链路主题-证据预检通过（非方案级 Gate B）" if (c01_ok and evidence_ok and aligned)
                else ("证据预检未通过，已停止" if c01_blocked else "未执行")
            ),
        },
        {
            "id": "C", "label": "Final Approval", "status": "n/a",
            "detail": "独立生成不执行 Gate C",
        },
    ]
    executed_steps = [
        {
            "id": "THEME_PARSE", "label": "主题解析",
            "status": "ok" if c00_ok else ("stop" if st("C00") else "n/a"),
            "detail": genre or "post",
        },
        {
            "id": "RETRIEVAL", "label": "资料检索",
            "status": "ok" if c01_ok else ("stop" if c01_blocked else "n/a"),
            "detail": f"用户 {n_user} 条 / 本地 {n_local} 条" if (c01_ok or c01_blocked) else "未执行",
        },
        {
            "id": "ALIGNMENT", "label": "主题-证据对齐",
            "status": "ok" if (c01_ok and aligned) else ("stop" if c01_blocked else "n/a"),
            "detail": "通过" if (c01_ok and aligned) else ("未通过" if c01_blocked else "未执行"),
        },
        {
            "id": "SKILL_SELECT", "label": "Skill 选择",
            "status": "ok" if c02_ok else ("stop" if c02_failed else "n/a"),
            "detail": "、".join(skill_ids) if c02_ok else ("加载失败" if c02_failed else "未执行"),
        },
        {
            "id": "DRAFT", "label": "草稿生成",
            "status": "ok" if has_draft else ("stop" if (c04_failed or c05_failed) else "n/a"),
            "detail": "独立草稿" if has_draft else ("未通过输出契约" if (c04_failed or c05_failed) else "未生成"),
        },
    ]
    return {
        "generation_mode": "legacy_independent_draft",
        "legacy": {
            "mode": "legacy_independent_draft",
            "formal_gates_executed": False,
            "note": (
                "旧版独立生成：不产出 NarrativePlan，不执行正式 Gate A/B/C；"
                "Gate B 仅表示主题-证据对齐预检，不等于方案级证据充分性。"
            ),
            "executed_steps": executed_steps,
        },
        "pipeline_steps": stages,
        "gates": gates,
    }


def _parse_json_output(raw: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """解析模型 JSON；失败返回 (None, 原因)，不再把原始文本当成合格成稿。

    P0 §6：模型产生无法解析的必需 JSON 时返回 OUTPUT_INVALID，
    不允许把整段原始文本塞进 ``post`` 字段伪装成功。
    """
    text = (raw or "").strip()
    if not text:
        return None, "empty_output"
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data, None
        return None, "json_not_an_object"
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return data, None
        except Exception:
            pass
    return None, "invalid_json"


def _non_empty(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


#: Canonical body key first, then the legacy-compatible fallback key. Validation
#: and extraction MUST share this table, otherwise a dict/list can pass the check
#: and then be stringified or crash on ``.strip()``.
_BODY_KEYS = {
    OUTPUT_WIRE: ("article", "post"),
    OUTPUT_POST: ("post", "body"),
    OUTPUT_BODY: ("body", "post"),
}


def _contract_body(output_contract: str, parsed: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Select the draft body once, for both validation and extraction.

    Returns ``(text, None)`` for a non-empty string, otherwise ``(None, reason)``.
    Non-string values are never coerced to text; a valid fallback key may still
    be used (the legacy ``post``/``body`` and ``article``/``post`` rules).
    """
    keys = _BODY_KEYS.get(output_contract, ("body", "post"))
    bad_types: List[str] = []
    for key in keys:
        if key not in parsed:
            continue
        value = parsed.get(key)
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text, None
            continue
        if value is not None:
            bad_types.append(f"{key}={type(value).__name__}")
    if bad_types:
        return None, (
            "正文必须是合法非空字符串，"
            f"但 {'、'.join(bad_types)} 不是字符串；按 OUTPUT_INVALID 拒绝返回。"
        )
    return None, (
        f"缺少 {keys[0]} 正文（或兼容键 {keys[1]}），按 OUTPUT_INVALID 拒绝返回。"
    )


def _text_field(parsed: Dict[str, Any], key: str) -> tuple[Optional[str], Optional[str]]:
    """Optional text field used by ``.strip()`` later; reject non-strings."""
    if key not in parsed or parsed.get(key) is None:
        return "", None
    value = parsed.get(key)
    if not isinstance(value, str):
        return None, f"{key} 必须是字符串，实际为 {type(value).__name__}；按 OUTPUT_INVALID 拒绝返回。"
    return value.strip(), None


def _validate_contract_output(output_contract: str, parsed: Dict[str, Any]) -> Optional[str]:
    """按体裁输出契约校验必需正文；缺正文/类型错误即 OUTPUT_INVALID（P0 §6）。"""
    _, body_error = _contract_body(output_contract, parsed)
    if body_error:
        return body_error
    if output_contract == OUTPUT_WIRE:
        for key in ("headline", "dateline", "title_or_hook"):
            _, field_error = _text_field(parsed, key)
            if field_error:
                return field_error
    return None


def _theme_to_categories(theme: str) -> List[str]:
    t = (theme or "").strip()
    if not t:
        return []
    # allow comma-separated categories
    parts = [p.strip() for p in re.split(r"[,，/;|]", t) if p.strip()]
    cats: List[str] = []
    for p in parts:
        nc = normalize_category(p)
        if nc and nc not in cats:
            cats.append(nc)
        else:
            # free-text theme → keyword guess
            for g in guess_categories(p, top_k=2):
                if g not in cats:
                    cats.append(g)
    if not cats:
        cats = guess_categories(t, top_k=3)
    return cats


def build_story_post_prompt(
    *,
    theme: str,
    evidence: List[Dict[str, str]],
    country: str,
    identity: str,
    tone: str,
    platform: str,
    language: str,
    max_words: int,
    use_emoji: bool,
    desired_effect: str,
    genre: str = "post",
    skill_ids: Optional[List[str]] = None,
    skill_text: Optional[str] = None,
) -> str:
    persona = build_persona(identity=identity, tone=tone, country=country)
    plat = resolve_platform(platform)
    evidence_lines = []
    for i, ev in enumerate(evidence, 1):
        src_type = ev.get("source_type") or "本地库"
        line = (
            f"Evidence#{i} [{src_type}] ({ev.get('category')}): {ev.get('statement')}"
        )
        if ev.get("source"):
            line += f" | source: {ev.get('source')}"
        evidence_lines.append(line)
    evidence_block = (
        "\n".join(evidence_lines)
        if evidence_lines
        else "(no verified evidence from user materials or local KB)"
    )
    emoji_instruction = (
        "you may use a few tasteful emojis."
        if use_emoji
        else "do not use emojis."
    )
    tpl = _load_template("story_post_prompt.txt")
    ids = list(skill_ids) if skill_ids else list(skill_ids_for_genre(genre))
    skill_block = _skill_block_for(ids, skill_text)
    genre_note = (
        f"Detected content genre: {genre} (format: social_post). "
        "Keep it short (Lasswell 5W + caption), NOT Southern Weekly longform. "
        "Do not write a news wire, a feature or a deep-dive under this genre."
        if genre == "post"
        else (
            f"Detected content genre: {genre}. "
            "Genre-specific long templates may be placeholder; do not invent Southern Weekly "
            "section structures; keep claims grounded in evidence only."
        )
    )
    dual_note = (
        "Evidence may include [用户上传] and [本地库]. Prefer on-theme user facts; "
        "do not invent beyond either source."
    )
    return (
        tpl.replace("{identity_label}", persona.get("identity_label", identity))
        .replace("{identity_prompt}", persona.get("identity_prompt", ""))
        .replace("{tone_label}", persona.get("tone_label", tone))
        .replace("{tone_prompt}", persona.get("tone_prompt", ""))
        .replace("{platform}", plat.get("platform_label", platform))
        .replace("{platform_style}", plat.get("platform_style", ""))
        .replace("{country}", country)
        .replace("{desired_effect}", desired_effect)
        .replace("{theme}", theme)
        .replace("{language}", language)
        .replace("{max_words}", str(max_words))
        .replace("{emoji_instruction}", emoji_instruction)
        .replace("{skill_block}", skill_block + "\n\n" + genre_note + "\n" + dual_note)
        .replace("{evidence_block}", evidence_block)
    )


def build_story_news_prompt(
    *,
    theme: str,
    evidence: List[Dict[str, str]],
    country: str,
    identity: str,
    tone: str,
    language: str,
    max_words: int,
    desired_effect: str,
    skill_ids: Optional[List[str]] = None,
    skill_text: Optional[str] = None,
) -> str:
    """新闻通稿专用 prompt：与帖文 5W 模板完全分离。"""
    persona = build_persona(identity=identity, tone=tone, country=country)
    evidence_lines = []
    for i, ev in enumerate(evidence, 1):
        src_type = ev.get("source_type") or "本地库"
        line = (
            f"Evidence#{i} [{src_type}] ({ev.get('category')}): {ev.get('statement')}"
        )
        if ev.get("source"):
            line += f" | source: {ev.get('source')}"
        evidence_lines.append(line)
    evidence_block = (
        "\n".join(evidence_lines)
        if evidence_lines
        else "(no verified evidence from user materials or local KB)"
    )
    ids = list(skill_ids) if skill_ids else list(skill_ids_for_genre("news"))
    skill_block = _skill_block_for(ids, skill_text)
    genre_note = (
        "Detected content genre: news. Use china_story_news wire structure only. "
        "Do NOT apply china_story_post 5W caption rules, emojis, or Gen Z CTA."
    )
    dual_note = (
        "Evidence may include [用户上传] and [本地库]. Prefer on-theme user facts; "
        "do not invent beyond either source."
    )
    tpl = _load_template("story_news_prompt.txt")
    return (
        tpl.replace("{identity_label}", persona.get("identity_label", identity))
        .replace("{identity_prompt}", persona.get("identity_prompt", ""))
        .replace("{tone_label}", persona.get("tone_label", tone))
        .replace("{tone_prompt}", persona.get("tone_prompt", ""))
        .replace("{country}", country)
        .replace("{desired_effect}", desired_effect)
        .replace("{theme}", theme)
        .replace("{language}", language)
        .replace("{max_words}", str(max_words))
        .replace("{skill_block}", skill_block + "\n\n" + genre_note + "\n" + dual_note)
        .replace("{evidence_block}", evidence_block)
    )



_GENRE_LABELS: Dict[str, str] = {
    "feature": "news feature (新闻特稿)",
    "indepth": "in-depth / explanatory report (深度报道)",
    "script": "short-video script (短视频脚本)",
    "faq": "myth-busting explainer (误解澄清)",
}


def build_story_genre_prompt(
    *,
    genre: str,
    theme: str,
    evidence: List[Dict[str, str]],
    country: str,
    identity: str,
    tone: str,
    language: str,
    max_words: int,
    desired_effect: str,
    skill_ids: Optional[List[str]] = None,
    skill_text: Optional[str] = None,
) -> str:
    """feature / indepth / script / faq 通用 prompt：结构完全交给该体裁的 TeamSkill 卡。

    依据 v6.1《代码接线补丁》§4：通用内容生成器 + 专业体裁参考 + 独立输出 Schema，
    不再把六类体裁硬塞进 Post 模板。
    """
    persona = build_persona(identity=identity, tone=tone, country=country)
    evidence_lines = []
    for i, ev in enumerate(evidence, 1):
        src_type = ev.get("source_type") or "本地库"
        line = (
            f"Evidence#{i} [{src_type}] ({ev.get('category')}): {ev.get('statement')}"
        )
        if ev.get("source"):
            line += f" | source: {ev.get('source')}"
        evidence_lines.append(line)
    evidence_block = (
        "\n".join(evidence_lines)
        if evidence_lines
        else "(no verified evidence from user materials or local KB)"
    )
    ids = list(skill_ids) if skill_ids else list(skill_ids_for_genre(genre))
    skill_block = _skill_block_for(ids, skill_text)
    tpl = _load_template("story_genre_prompt.txt")
    return (
        tpl.replace("{genre}", genre)
        .replace("{genre_label}", _GENRE_LABELS.get(genre, genre))
        .replace("{identity_label}", persona.get("identity_label", identity))
        .replace("{identity_prompt}", persona.get("identity_prompt", ""))
        .replace("{tone_label}", persona.get("tone_label", tone))
        .replace("{tone_prompt}", persona.get("tone_prompt", ""))
        .replace("{country}", country)
        .replace("{desired_effect}", desired_effect)
        .replace("{theme}", theme)
        .replace("{language}", language)
        .replace("{max_words}", str(max_words))
        .replace("{skill_block}", skill_block)
        .replace("{evidence_block}", evidence_block)
    )


def _legacy_evidence_projection(pack, original_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compatibility projection derived from the canonical EvidencePack.

    Canonical membership/order/provenance comes from ``pack``. Legacy-only
    ``retrieval`` metadata is copied from the matching upstream row when present;
    it has no authority over evidence identity or provenance.
    """
    source_by_id = {src.source_id: src for src in pack.sources}
    retrieval_by_key: Dict[tuple, str] = {}
    for row in original_rows:
        if not isinstance(row, dict):
            continue
        key = (str(row.get("source") or "").strip(), str(row.get("statement") or "").strip())
        if key not in retrieval_by_key:
            retrieval_by_key[key] = str(row.get("retrieval") or "")

    projected: List[Dict[str, Any]] = []
    for item in pack.items:
        src = source_by_id[item.source_id]
        row: Dict[str, Any] = {
            "category": item.category,
            "statement": item.statement,
            "source": src.uri,
        }
        if src.source_type:
            row["source_type"] = src.source_type
        retrieval = retrieval_by_key.get((src.uri, item.statement), "")
        if retrieval:
            row["retrieval"] = retrieval
        projected.append(row)
    return projected

_PROMPT_BY_GENRE = {
    "post": "prompt/story_post_prompt.txt",
    "news": "prompt/story_news_prompt.txt",
}
_DEFAULT_GENRE_PROMPT = "prompt/story_genre_prompt.txt"


def _prompt_template_for(genre: str) -> str:
    return _PROMPT_BY_GENRE.get(genre, _DEFAULT_GENRE_PROMPT)


def _skill_diagnostics(
    *,
    selection: Any,
    genre: str,
    format_id: str,
    skill_ids: List[str],
    loaded: Optional[LoadedSkillSet],
    prompt_file: str,
    status: str,
    error_reason: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """可审计的加载诊断（P0 §7）。

    区分“路由成功”“加载成功”“生成成功”：``load_status`` 只描述加载，
    ``loaded_method_id`` 来自真实读到的文件，而不是期望中的 skill id。
    """
    diag: Dict[str, Any] = {
        "requested_genre": getattr(selection, "requested_genre", None),
        "requested_format": getattr(selection, "requested_format", None),
        "routing_source": getattr(selection, "source", None),
        "resolved_genre": genre,
        "resolved_format": format_id,
        "requested_method_id": skill_ids[0] if skill_ids else None,
        "loaded_method_id": loaded.skill_ids[0] if loaded and loaded.skill_ids else None,
        "loaded_files": list(loaded.files) if loaded else [],
        "load_status": status,
        "error_reason": error_reason,
        "skill_chars": loaded.chars if loaded else 0,
        "skill_sha256": loaded.sha256 if loaded else None,
        "truncated": False,
        "prompt_template": prompt_file,
    }
    if extra:
        diag.update(extra)
    return diag


def _failure_result(
    *,
    theme: str,
    user_brief: Optional[str],
    cats: List[str],
    platform: str,
    genre: str,
    genre_info: Dict[str, Any],
    skill_ids: List[str],
    error: str,
    generation_status: str,
    pipeline: str,
    skill_load: Optional[Dict[str, Any]] = None,
    extra: Optional[Dict[str, Any]] = None,
    audit: Optional[StepAudit] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "error": error,
        "generation_status": generation_status,
        "theme": theme,
        "user_brief": user_brief or "",
        "categories": cats,
        "genre": genre,
        "genre_meta": genre_info,
        "evidence_used": [],
        "evidence_stats": {"user": 0, "local": 0},
        "post": "",
        "article": "",
        "platform": resolve_platform(platform).get("platform_label", platform),
        "pipeline": pipeline,
        "skills_applied": skill_ids,
    }
    if skill_load is not None:
        result["skill_load"] = skill_load
    if extra:
        result.update(extra)
    stats = (extra or {}).get("evidence_stats") or {}
    n_user = int(stats.get("user", 0) or 0)
    n_local = int(stats.get("local", 0) or 0)
    aligned_ok = bool(
        audit is not None
        and audit.records.get("C01", {}).get("status") == sa.STATUS_OK
    )
    result.update(
        _pipeline_state(
            genre=genre,
            skill_ids=skill_ids,
            n_user=n_user,
            n_local=n_local,
            evidence_ok=bool(result.get("evidence_used")),
            aligned=aligned_ok,
            has_draft=False,
            audit=audit,
        )
    )
    # 失败结果同样要带步骤审计：没有它就只能说"失败了"，说不清停在哪一步。
    result["step_audit"] = audit.finish() if audit is not None else None
    return result


def _selection_failure(
    *,
    theme: str,
    user_brief: Optional[str],
    cats: List[str],
    selection: Any,
    platform: str,
    audit: Optional[StepAudit] = None,
) -> Dict[str, Any]:
    """genre/format 不合法或组合冲突：在 Ground 之前直接拒绝。"""
    issue = selection.issue
    code = getattr(issue, "code", "INVALID_SELECTION")
    message = getattr(issue, "message", "体裁或格式选择不合法")
    detail = dict(getattr(issue, "detail", {}) or {})
    return _failure_result(
        theme=theme,
        user_brief=user_brief,
        cats=cats,
        platform=platform,
        genre=selection.genre or "",
        genre_info={"genre": selection.genre, "format": selection.format, "source": selection.source},
        skill_ids=[],
        error=message,
        generation_status=code,
        pipeline="Request rejected before Ground (genre/format contract)",
        extra={"selection_issue": {"code": code, "detail": detail}},
        audit=audit,
    )


def _finish_success_audit(
    audit: StepAudit,
    *,
    genre: str,
    body: str,
    skill_ids: List[str],
) -> Dict[str, Any]:
    """C06：自检与人工审核移交，然后导出完整审计。

    这里记录的是**可复核的六问结果**（SKILL.md §2.5），不是"我们检查过了"这种空话：
    每一项要么对应本次运行里已经发生的事实，要么明确标成"机器无法判定、须人工复核"，
    不允许把没做的检查写成 PASS。
    """
    previous = {r["step_id"]: r["status"] for r in audit.records.values()}
    six_questions = {
        "unique_genre_card": (
            "PASS" if previous.get("C02") == sa.STATUS_OK else "NOT_VERIFIED"
        ),
        "gate_and_always_on_injected": (
            "PASS"
            if previous.get("C01") == sa.STATUS_OK and previous.get("C02") == sa.STATUS_OK
            else "NOT_VERIFIED"
        ),
        "every_fact_citable": (
            "NOT_VERIFIED（正文非空且证据预检通过，但不等于逐 Claim 证据支持）"
        ),
        "no_fabricated_quote_or_link": "PENDING_HUMAN（结构校验无法判定引语真伪）",
        "master_target_consistent": "NOT_APPLICABLE（单语独立草稿；当前没有中文母稿及跨文化再创作版本链路）",
        "human_review_only": "PASS（human_review=PENDING，未自动发布）",
    }
    audit.ok(
        "C06",
        genre=genre,
        body_chars=len(body),
        human_review="PENDING",
        publishable=False,
        self_check=six_questions,
        final_skills=skill_ids,
    )
    return audit.finish()


def run_story_post_generation(
    *,
    theme: str,
    country: str = "America",
    identity: str = "online_influencer",
    tone: str = "optimistic",
    platform: str = "instagram",
    language: str = "English",
    max_words: int = 80,
    use_emoji: bool = True,
    desired_effect: str = "Increase curiosity and positive understanding of China through a concrete, shareable story.",
    user_materials: Optional[Any] = None,
    user_brief: Optional[str] = None,
    genre: Optional[str] = None,
    format: Optional[str] = None,  # noqa: A002 —— 字段名与 API / 前端一致
) -> Dict[str, Any]:
    cats = _theme_to_categories(theme)

    # 步骤审计（C00–C06）：与 skills/china-story-generation/references/step-contracts.md
    # 一一对应。审计是伴生数据，不改变任何既有字段与契约。
    audit = StepAudit(
        sa.PIPELINE_GENERATION,
        context={
            "theme": theme,
            "platform": platform,
            "language": language,
            "brief_digest": sa.digest(user_brief or ""),
        },
    )

    # §2 显式选择优先：合法 genre/format 覆盖关键词推断；非法值显式报错，
    # 绝不静默回落 post（旧实现会把不认识的 genre 当 post 生成成功）。
    selection = resolve_selection(
        genre=genre,
        format_id=format,
        text=((user_brief or "") + " " + theme),
    )
    contract = contract_for(selection.genre) if selection.genre else None
    if selection.issue is not None or contract is None:
        issue = selection.issue
        audit.failed(
            "C00",
            getattr(issue, "message", "体裁或格式选择不合法"),
            code=getattr(issue, "code", "INVALID_SELECTION"),
            requested_genre=selection.requested_genre,
            requested_format=selection.requested_format,
        )
        return _selection_failure(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            selection=selection,
            platform=platform,
            audit=audit,
        )

    genre = selection.genre
    resolved_format = selection.format
    genre_info = {
        "genre": genre,
        "label": contract.label,
        "format": resolved_format,
        "matched_keyword": selection.matched_by,
        "source": selection.source,
        "status": contract.status,
    }
    skill_ids = list(skill_ids_for_genre(genre))

    audit.ok(
        "C00",
        resolved_genre=genre,
        resolved_format=resolved_format,
        routing_source=selection.source,
        output_contract=contract.output_contract,
    )

    # G-10：always_on（立场 + 证据硬约束）无条件并入本轮必需技能。
    # 旧实现只在有用户资料时追加 evidence_user_materials，intl_comm 从未注入，
    # 等于"卡片里写了常开、代码里没常开"。这里按注册表配置强制并集。
    always_on_ids, always_on_problems = resolve_always_on()
    for sid in always_on_ids:
        if sid not in skill_ids:
            skill_ids.append(sid)
    always_on_configured = always_on_ids + [p["skill_id"] for p in always_on_problems]

    # 通稿默认：更长篇幅、无 emoji、偏严肃/乐观外宣口径（不改用户明确指定）
    if genre == "news":
        if max_words <= 120:
            max_words = 700
        use_emoji = False
        if identity == "online_influencer":
            identity = "political_commentator"
        if tone in ("sarcastic", "humorous", "cold"):
            tone = "optimistic"
        if not (desired_effect or "").strip() or "shareable story" in (desired_effect or ""):
            desired_effect = (
                "Help international readers understand a concrete China development "
                "model with verifiable ecology, energy and livelihood outcomes."
            )

    user_ev = normalize_user_materials(user_materials, theme=theme)
    if user_ev and "evidence_user_materials" not in skill_ids:
        skill_ids.append("evidence_user_materials")

    # 检索用「故事角度」theme；成稿提示用完整用户问法 user_brief（多样长短提示）
    retrieve_q = (theme or "").strip() or (user_brief or "").strip()
    local_ev = retrieve_statements(cats, limit_per_cat=3, query=retrieve_q)
    if not local_ev and cats and not user_ev:
        local_ev = retrieve_statements(cats, limit_per_cat=2, query=" ".join(cats))

    merged_evidence = merge_evidence(user_ev, local_ev, prefer_user_first=True)
    persona = build_persona(identity=identity, tone=tone, country=country)
    plat = resolve_platform(platform)
    brief_for_prompt = (user_brief or theme or "").strip()

    if not merged_evidence:
        audit.blocked(
            "C01",
            "evidence_empty",
            evidence_user=0,
            evidence_local=0,
            gate_b="empty",
        )
        return {
            "error": (
                "未检索到可用论据（本地库为空且未提供用户资料），已跳过成稿生成。"
                "请粘贴/上传资料，或换更具体主题并补充 knowledge。"
            ),
            "theme": theme,
            "user_brief": user_brief or "",
            "categories": cats,
            "genre": genre,
            "genre_meta": genre_info,
            "evidence_used": [],
            "evidence_stats": {"user": 0, "local": 0},
            "post": "",
            "article": "",
            "platform": plat.get("platform_label", platform),
            "pipeline": "Legacy: evidence precheck STOP (empty)",
            "skills_applied": skill_ids,
            "step_audit": audit.finish(),
            **_pipeline_state(
                genre=genre,
                skill_ids=skill_ids,
                n_user=0,
                n_local=0,
                evidence_ok=False,
                aligned=False,
                has_draft=False,
                audit=audit,
            ),
        }

    # I1 canonical seam: after legacy merge, build exactly one EvidencePack.
    # Everything downstream consumes a compatibility projection derived from
    # that pack, so ``merged_evidence`` cannot become a second truth source.
    try:
        evidence_pack = build_evidence_pack(merged_evidence)
    except EvidenceAdapterError as exc:
        audit.blocked("C01", f"canonical_evidence_invalid: {exc}", gate_b="canonical_evidence_invalid")
        return {
            "error": f"证据无法形成 canonical EvidencePack，已在 Gate B 阻断: {exc}",
            "gate_reason": "canonical_evidence_invalid",
            "theme": theme,
            "user_brief": user_brief or "",
            "categories": cats,
            "genre": genre,
            "genre_meta": genre_info,
            "evidence_used": [],
            "evidence_stats": {"user": 0, "local": 0},
            "post": "",
            "article": "",
            "platform": plat.get("platform_label", platform),
            "pipeline": "Legacy: evidence precheck STOP (canonical evidence invalid)",
            "skills_applied": skill_ids,
            "step_audit": audit.finish(),
            **_pipeline_state(
                genre=genre, skill_ids=skill_ids, n_user=0, n_local=0,
                evidence_ok=False, aligned=False, has_draft=False, audit=audit,
            ),
        }

    evidence = _legacy_evidence_projection(evidence_pack, merged_evidence)
    n_user = sum(1 for e in evidence if e.get("source_type") == "用户上传")
    n_local = sum(1 for e in evidence if e.get("source_type") != "用户上传")

    alignment = check_theme_evidence_alignment(retrieve_q, evidence)
    if not alignment.get("ok"):
        audit.blocked(
            "C01",
            f"alignment_failed: {alignment.get('reason')}",
            evidence_user=n_user,
            evidence_local=n_local,
            gate_b="alignment",
            missing_anchors=alignment.get("missing_anchors", []),
        )
        return {
            "error": alignment.get("message", "主题与论据不对齐，已跳过成稿生成。"),
            "gate_reason": alignment.get("reason"),
            "missing_anchors": alignment.get("missing_anchors", []),
            "theme": theme,
            "user_brief": user_brief or "",
            "categories": cats,
            "genre": genre,
            "genre_meta": genre_info,
            "evidence_used": evidence,
            "evidence_stats": {"user": n_user, "local": n_local},
            "_evidence_pack": evidence_pack.model_dump(mode="json"),
            "post": "",
            "article": "",
            "platform": plat.get("platform_label", platform),
            "pipeline": "Legacy: evidence precheck STOP (alignment)",
            "skills_applied": skill_ids,
            "step_audit": audit.finish(),
            **_pipeline_state(genre=genre, skill_ids=skill_ids, n_user=n_user, n_local=n_local, evidence_ok=True, aligned=False, has_draft=False, audit=audit),
        }

    # C01 通过：证据门禁放行（记录 pack 摘要，便于与评测/版本库核对同一份证据）。
    audit.ok(
        "C01",
        evidence_user=n_user,
        evidence_local=n_local,
        gate_b="ready_to_generate",
        aligned=True,
        pack_digest=sa.digest(evidence_pack.model_dump(mode="json")),
    )

    # §3 严格加载必需 Skill：缺失 / 空文件 / 被禁用 / 读取失败 / 超预算 / 被截断
    # 一律显式失败。旧实现用 format_skills_by_ids，缺卡时只写 "(no skill loaded)"
    # 却继续调用模型，导致"看起来成功、实际裸跑"。
    prompt_file = _prompt_template_for(genre)

    # C02-a：always_on 完整性先判。配置了却不可用 = 立场/证据硬约束失效，直接失败，
    # 不允许"少注入一张卡但继续生成"。
    if always_on_problems:
        detail_text = "；".join(f"{p['skill_id']}({p['reason']})" for p in always_on_problems)
        audit.failed(
            "C02",
            f"always_on_unavailable: {detail_text}",
            always_on_required=always_on_configured,
            always_on_problems=[f"{p['skill_id']}:{p['reason']}" for p in always_on_problems],
        )
        diag = _skill_diagnostics(
            selection=selection,
            genre=genre,
            format_id=resolved_format,
            skill_ids=skill_ids,
            loaded=None,
            prompt_file=prompt_file,
            status="failed",
            error_reason="always_on_unavailable",
            extra={"always_on_required": always_on_configured, "always_on_problems": always_on_problems},
        )
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error=f"常开规则（always_on）不可用，已拒绝生成：{detail_text}",
            generation_status="SKILL_ALWAYS_ON_UNAVAILABLE",
            pipeline="Legacy: skill load STOP (always_on unavailable)",
            skill_load=diag,
            extra={"evidence_used": evidence, "evidence_stats": {"user": n_user, "local": n_local}},
            audit=audit,
        )

    try:
        loaded_skills = load_required_skills(*skill_ids, max_total_chars=MAX_INJECTED_SKILL_CHARS)
    except SkillLoadError as exc:
        audit.failed("C02", f"{exc.reason}: {exc}", failed_skill=exc.reason,
                     loaded_files=[])
        diag = _skill_diagnostics(
            selection=selection,
            genre=genre,
            format_id=resolved_format,
            skill_ids=skill_ids,
            loaded=None,
            prompt_file=prompt_file,
            status="failed",
            error_reason=exc.reason,
            extra=dict(exc.detail or {}, always_on_required=always_on_configured),
        )
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error=f"体裁方法卡加载失败：{exc}",
            generation_status="SKILL_UNAVAILABLE",
            pipeline="Legacy: skill load STOP (required skill unavailable)",
            skill_load=diag,
            extra={"evidence_used": evidence, "evidence_stats": {"user": n_user, "local": n_local}},
            audit=audit,
        )

    # §1/§5 注入的体裁方法卡必须恰好是本体裁那唯一一张，防止跨体裁串卡。
    genre_cards = [f for f in loaded_skills.files if f.startswith(f"{METHOD_DIR}/")]
    if genre_cards != [contract.method_path]:
        audit.failed(
            "C02",
            "genre_method_mismatch",
            expected_method=contract.method_path,
            genre_cards=genre_cards,
        )
        diag = _skill_diagnostics(
            selection=selection,
            genre=genre,
            format_id=resolved_format,
            skill_ids=skill_ids,
            loaded=loaded_skills,
            prompt_file=prompt_file,
            status="failed",
            error_reason="genre_method_mismatch",
            extra={"expected_method": contract.method_path, "genre_cards": genre_cards},
        )
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error=(
                f"体裁方法注入异常：期望 {contract.method_path}，"
                f"实际 {genre_cards or '未注入任何体裁卡'}"
            ),
            generation_status="SKILL_CONTRACT_VIOLATION",
            pipeline="Legacy: skill load STOP (genre method mismatch)",
            skill_load=diag,
            extra={"evidence_used": evidence, "evidence_stats": {"user": n_user, "local": n_local}},
            audit=audit,
        )

    # C02 通过：方法卡唯一 + always_on 全部就位，才有资格构造提示。
    audit.ok(
        "C02",
        requested_method_id=skill_ids[0],
        loaded_method_id=loaded_skills.skill_ids[0] if loaded_skills.skill_ids else None,
        loaded_files=list(loaded_skills.files),
        method_sha256=loaded_skills.sha256,
        always_on_required=always_on_configured,
        always_on_loaded=[s for s in always_on_ids if s in set(loaded_skills.skill_ids)],
        skill_chars=loaded_skills.chars,
    )

    skill_load_diag = _skill_diagnostics(
        selection=selection,
        genre=genre,
        format_id=resolved_format,
        skill_ids=skill_ids,
        loaded=loaded_skills,
        prompt_file=prompt_file,
        status="ok",
        extra={"always_on_required": always_on_configured, "always_on_loaded": always_on_ids},
    )

    if genre == "news":
        prompt = build_story_news_prompt(
            theme=brief_for_prompt,
            evidence=evidence,
            country=country,
            identity=identity,
            tone=tone,
            language=language,
            max_words=max_words,
            desired_effect=desired_effect,
            skill_ids=skill_ids,
            skill_text=loaded_skills.text,
        )
    elif genre in _GENRE_LABELS:
        # feature / indepth / script / faq：结构与字段交给该体裁的 TeamSkill 卡
        prompt = build_story_genre_prompt(
            genre=genre,
            theme=brief_for_prompt,
            evidence=evidence,
            country=country,
            identity=identity,
            tone=tone,
            language=language,
            max_words=max_words,
            desired_effect=desired_effect,
            skill_ids=skill_ids,
            skill_text=loaded_skills.text,
        )
    else:
        prompt = build_story_post_prompt(
            theme=brief_for_prompt,
            evidence=evidence,
            country=country,
            identity=identity,
            tone=tone,
            platform=platform,
            language=language,
            max_words=max_words,
            use_emoji=use_emoji,
            desired_effect=desired_effect,
            genre=genre,
            skill_ids=skill_ids,
            skill_text=loaded_skills.text,
        )

    audit.ok(
        "C03",
        prompt_file=prompt_file,
        prompt_chars=len(prompt),
        prompt_sha256=sa.digest(prompt),
        skill_ids=skill_ids,
    )

    raw = _llm_text(prompt)
    if not (raw or "").strip():
        audit.failed("C04", "empty_model_output", output_chars=0)
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error="模型返回空输出，已拒绝作为成稿返回。",
            generation_status="OUTPUT_INVALID",
            pipeline="Legacy: draft FAILED (empty model output)",
            skill_load=skill_load_diag,
            extra={
                "output_error": "empty_model_output",
                "prompt_file": prompt_file,
                "evidence_used": evidence,
                "evidence_stats": {"user": n_user, "local": n_local},
            },
            audit=audit,
        )
    audit.ok(
        "C04",
        output_chars=len(raw),
        output_sha256=sa.digest(raw),
        model_call="text_generation",
    )

    # §6 输出规范：无法解析的必需 JSON 必须显式失败，不得把原始文本当合格成稿。
    parsed, parse_error = _parse_json_output(raw)
    if parsed is None:
        audit.failed("C05", f"json_unparseable: {parse_error}", parse_status=parse_error)
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error=f"模型输出不是可解析的 JSON（{parse_error}），已拒绝作为成稿返回。",
            generation_status="OUTPUT_INVALID",
            pipeline="Legacy: draft FAILED (output not valid JSON)",
            skill_load=skill_load_diag,
            extra={
                "output_error": parse_error,
                "raw_model_preview": (raw or "")[:400],
                "prompt_file": prompt_file,
                "evidence_used": evidence,
                "evidence_stats": {"user": n_user, "local": n_local},
            },
            audit=audit,
        )

    contract_violation = _validate_contract_output(contract.output_contract, parsed)
    if contract_violation:
        audit.failed(
            "C05",
            contract_violation,
            output_contract=contract.output_contract,
            parse_status="ok",
        )
        return _failure_result(
            theme=theme,
            user_brief=user_brief,
            cats=cats,
            platform=platform,
            genre=genre,
            genre_info=genre_info,
            skill_ids=skill_ids,
            error=contract_violation,
            generation_status="OUTPUT_INVALID",
            pipeline="Legacy: draft FAILED (output contract violated)",
            skill_load=skill_load_diag,
            extra={
                "output_error": "missing_required_body",
                "output_contract": contract.output_contract,
                "prompt_file": prompt_file,
                "evidence_used": evidence,
                "evidence_stats": {"user": n_user, "local": n_local},
            },
            audit=audit,
        )

    # C05 通过：JSON 可解析 + 该体裁必需正文存在。
    audit.ok(
        "C05",
        output_contract=contract.output_contract,
        parse_status="ok",
        top_level_keys=sorted(parsed.keys()),
    )

    if genre == "news":
        selected_article, _ = _contract_body(OUTPUT_WIRE, parsed)
        article = selected_article or ""
        headline_text, _ = _text_field(parsed, "headline")
        hook_text, _ = _text_field(parsed, "title_or_hook")
        dateline_text, _ = _text_field(parsed, "dateline")
        headline = (headline_text or hook_text or "").strip()
        dateline = (dateline_text or "").strip()
        body_out = article
        if headline and not body_out.startswith(headline):
            body_out = f"{headline}\n\n{dateline + chr(10) + chr(10) if dateline else ''}{body_out}".strip()
        elif dateline and dateline not in body_out[:120]:
            body_out = f"{dateline}\n\n{body_out}".strip()
        return {
            "theme": theme,
            "user_brief": user_brief or "",
            "categories": cats,
            "genre": genre,
            "genre_meta": genre_info,
            "evidence_used": evidence,
            "evidence_stats": {"user": n_user, "local": n_local},
            "_evidence_pack": evidence_pack.model_dump(mode="json"),
            "wire_plan": parsed.get("wire_plan") or {},
            "headline": headline,
            "dateline": dateline,
            "article": article,
            "quotes_used": parsed.get("quotes_used") or [],
            "five_w": {},
            "title_or_hook": headline,
            "post": body_out,
            "hashtags": [],
            "ops_tips": parsed.get("ops_tips") or [],
            "evidence_notes": parsed.get("evidence_notes") or [],
            "identity": persona.get("identity_label"),
            "tone": persona.get("tone_label"),
            "country": country,
            "platform": plat.get("platform_label", platform),
            "language": language,
            "max_words": max_words,
            "pipeline": (
                f"Legacy draft (news): theme -> retrieval -> alignment -> skill("
                f"{'+'.join(skill_ids)}) -> draft; no formal Plan/Revise/Approve; "
                f"evidence(user={n_user},local={n_local})"
            ),
            "skills_applied": skill_ids,
            "prompt_file": prompt_file,
            "generation_status": "OK",
            "format": resolved_format,
            "output_contract": contract.output_contract,
            "skill_load": skill_load_diag,
            "step_audit": _finish_success_audit(
                audit, genre=genre, body=body_out, skill_ids=skill_ids
            ),
            **_pipeline_state(genre=genre, skill_ids=skill_ids, n_user=n_user, n_local=n_local, evidence_ok=True, aligned=True, has_draft=bool(body_out), audit=audit),
        }

    # 通用体裁（feature/indepth/script/faq）输出 body；post 输出 post。
    selected_body, _ = _contract_body(contract.output_contract, parsed)
    body_text = selected_body or ""
    return {
        "theme": theme,
        "user_brief": user_brief or "",
        "categories": cats,
        "genre": genre,
        "genre_meta": genre_info,
        "evidence_used": evidence,
        "evidence_stats": {"user": n_user, "local": n_local},
        "_evidence_pack": evidence_pack.model_dump(mode="json"),
        "five_w": parsed.get("5w") or parsed.get("five_w") or {},
        "title_or_hook": parsed.get("title_or_hook") or parsed.get("title") or "",
        "post": body_text,
        "article": body_text if genre in _GENRE_LABELS else "",
        "hashtags": parsed.get("hashtags", []),
        "ops_tips": parsed.get("ops_tips", []),
        "evidence_notes": parsed.get("evidence_notes", []),
        "missing_fields": parsed.get("missing_fields", []),
        "identity": persona.get("identity_label"),
        "tone": persona.get("tone_label"),
        "country": country,
        "platform": plat.get("platform_label", platform),
        "language": language,
        "pipeline": (
            f"Legacy draft ({genre}): theme -> retrieval -> alignment -> skill("
            f"{'+'.join(skill_ids)}) -> draft; no formal Plan/Revise/Approve; "
            f"evidence(user={n_user},local={n_local})"
        ),
        "skills_applied": skill_ids,
        "prompt_file": prompt_file,
        "generation_status": "OK",
        "format": resolved_format,
        "output_contract": contract.output_contract,
        "skill_load": skill_load_diag,
        "step_audit": _finish_success_audit(
            audit, genre=genre, body=body_text, skill_ids=skill_ids
        ),
        **_pipeline_state(genre=genre, skill_ids=skill_ids, n_user=n_user, n_local=n_local, evidence_ok=True, aligned=True, has_draft=bool(body_text), audit=audit),
    }


@tool
def generate_china_story_post(
    theme: str,
    country: str = "America",
    identity: str = "online_influencer",
    tone: str = "optimistic",
    platform: str = "instagram",
    language: str = "English",
    max_words: int = 80,
    use_emoji: bool = True,
    desired_effect: str = "Increase curiosity and positive understanding of China through a concrete, shareable story.",
    user_materials: str = "",
    genre: str = "",
    format: str = "",  # noqa: A002 —— 与 API 字段名保持一致
) -> str:
    """
    描述：【主动传播主工具】生成「讲好中国故事」成稿（默认社交帖文；可显式指定六体裁之一）。
    流程：体裁/格式校验 → 用户资料 + 本地检索 → 对齐门控 → 严格加载体裁方法卡 → 成稿生成（人工审核）。
    使用时机：用户要发帖、写新闻通稿、策划内容、生成中国故事草稿时（不是回复别人评论时）。
    输入：
    - theme（必填）：主题/角度
    - country：目标受众国家，默认 America
    - identity：political_commentator / comedian / online_influencer / scientist / rapper
    - tone：sarcastic / humorous / serious / optimistic / cold
    - platform：twitter / facebook / Instagram / tiktok / youtube / weibo，默认 instagram
    - language：成稿语言，默认 English
    - max_words：正文大约词数；帖文默认约 80，通稿建议 600–900（≤120 会自动抬到 700）
    - use_emoji：是否可用 emoji（通稿强制关闭）
    - desired_effect：期望传播效果（一句话）
    - user_materials：用户粘贴资料（可空行分段）；与本地库合并进 evidence_used
    - genre：显式体裁 post/news/feature/indepth/script/faq；留空则自动识别
    - format：体裁内格式，如 social_post / news_article；留空用该体裁默认格式
    输出：JSON；帖文含 five_w/post/hashtags；通稿含 wire_plan/headline/article（并镜像到 post 便于前端展示）；
         失败时含 error + generation_status（INVALID_GENRE / GENRE_FORMAT_CONFLICT /
         UNSUPPORTED_GENERATION / SKILL_UNAVAILABLE / OUTPUT_INVALID）。
    """
    theme = (theme or "").strip()
    if not theme:
        return json.dumps({"error": "theme 不能为空", "post": ""}, ensure_ascii=False)
    try:
        result = run_story_post_generation(
            theme=theme,
            country=country,
            identity=identity,
            tone=tone,
            platform=platform,
            language=language,
            max_words=int(max_words),
            use_emoji=bool(use_emoji),
            desired_effect=desired_effect,
            user_materials=user_materials or None,
            genre=genre or None,
            format=format or None,
        )
        # ``_evidence_pack`` is an internal API handoff; the tool keeps its
        # legacy JSON surface while /api/posts/generate persists the pack.
        result.pop("_evidence_pack", None)
        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        # Provider SDK errors may quote the request URL or an auth header; the
        # tool surface only gets a stable message plus the exception type.
        logger.error("story_post_gen tool failed: %s", type(e).__name__)
        return json.dumps(
            {
                "error": f"帖文生成失败（{type(e).__name__}）；请检查模型配置或稍后重试。",
                "post": "",
            },
            ensure_ascii=False,
        )


@tool
def plan_china_story_topics(
    seed: str = "讲好中国故事",
    platform: str = "instagram",
    n: int = 5,
) -> str:
    """
    描述：根据种子主题，从本地知识库方向给出可执行的中国故事选题清单（不调用大模型）。
    使用时机：用户还没想好发什么、需要选题/策划灵感时。
    输入：seed 种子词；platform 平台；n 条数（1-8）。
    输出：JSON，含 topics 列表（theme、category、why、suggested_hashtags）。
    """
    n = max(1, min(8, int(n)))
    seed_l = (seed or "").lower()
    catalog = [
        {
            "theme": "Xinjiang flavors beyond stereotypes: big-plate chicken, hand-pulled noodles, naan",
            "category": "food",
            "why": "Concrete food story; strong visuals for IG/TikTok",
            "suggested_hashtags": ["#XinjiangFood", "#TasteOfChina", "#StreetFood"],
        },
        {
            "theme": "Spring Festival as UNESCO ICH: reunion, rituals, living heritage",
            "category": "culture",
            "why": "Authoritative cultural narrative; seasonal campaign angle",
            "suggested_hashtags": ["#SpringFestival", "#ICH", "#ChineseNewYear"],
        },
        {
            "theme": "Chinese tea craft as shared living heritage",
            "category": "culture",
            "why": "Soft power + craftsmanship; calm aesthetic for Instagram",
            "suggested_hashtags": ["#ChineseTea", "#LivingHeritage", "#TeaCulture"],
        },
        {
            "theme": "Foreign creators filming Chinese street food with curiosity, not politics",
            "category": "celebrity",
            "why": "Third-party lens increases trust for overseas audiences",
            "suggested_hashtags": ["#FoodRanger", "#ChinaThroughFood", "#TravelChina"],
        },
        {
            "theme": "Everyday China: hutong life / high-speed rail / digital payments as lived modernity",
            "category": "Chinese region",
            "why": "Daily-life storytelling beats abstract slogans",
            "suggested_hashtags": ["#EverydayChina", "#ModernChina", "#LifeInChina"],
        },
        {
            "theme": "Paper-cutting / calligraphy / Peking opera as accessible cultural entry points",
            "category": "culture",
            "why": "Classic ICH icons; easy carousel / Reels structure",
            "suggested_hashtags": ["#ChineseCulture", "#Calligraphy", "#PekingOpera"],
        },
        {
            "theme": "Women and youth development stories with verifiable public programs",
            "category": "women and children rights",
            "why": "Values narrative with policy/program anchors",
            "suggested_hashtags": ["#WomenInChina", "#YouthExchange", "#ChinaStories"],
        },
        {
            "theme": "Winter sports / Olympics legacy as shared excitement",
            "category": "sports",
            "why": "High emotion, cross-cultural fandom language",
            "suggested_hashtags": ["#WinterSports", "#ChinaSports", "#OlympicSpirit"],
        },
    ]
    scored = []
    for item in catalog:
        score = 0
        # Never put the seed itself into the haystack: every token would match
        # every candidate and the ranking would lose all discrimination.
        blob = (item["theme"] + " " + item["category"]).lower()
        for token in re.findall(r"[\w\u4e00-\u9fff]+", seed_l):
            if token and token in blob:
                score += 1
        if any(k in seed_l for k in ["food", "美食", "cuisine", "小吃"]):
            if item["category"] == "food":
                score += 3
        if any(k in seed_l for k in ["culture", "文化", "非遗", "春节", "festival"]):
            if item["category"] == "culture":
                score += 3
        if any(k in seed_l for k in ["youtuber", "网红", "influencer", "vlog"]):
            if item["category"] == "celebrity":
                score += 3
        scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], x[1]["category"]))
    picked = [x[1] for x in scored[:n]]
    # attach platform hint
    plat = resolve_platform(platform)
    return json.dumps(
        {
            "seed": seed,
            "platform": plat.get("platform_label", platform),
            "platform_style": plat.get("platform_style", ""),
            "topics": picked,
            "note": "选题来自本地策划模板；生成成稿请继续调用 generate_china_story_post",
        },
        ensure_ascii=False,
    )
