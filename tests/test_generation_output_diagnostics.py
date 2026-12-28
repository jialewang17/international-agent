"""S1-1E-FIX — structured model output extraction and failure diagnostics."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import api.create_service as create_service
from api.create_service import DEFAULT_GENERATION_DIAGNOSTIC_STORE, ContentMasterError, create_formal_task, prepare_create_context
from tools.generation_support import (
    GenerationSupportError,
    extract_formal_answer,
    get_model_profile_metadata,
    parse_model_json,
)
from test_formal_create import _deps, _payload, _ready, _target_payload
from test_content_master_generation import FakeMasterModel


class ResponseModel:
    def __init__(self, response):
        self.response = response
        self.calls = 0
        self.messages = None

    def invoke(self, messages):
        self.calls += 1
        self.messages = messages
        return self.response


def _response(content, *, metadata=None, usage=None, additional=None):
    return SimpleNamespace(
        content=content,
        response_metadata=metadata or {},
        usage_metadata=usage,
        additional_kwargs=additional or {},
    )


def _valid_master(ctx):
    return json.dumps(_payload(ctx), ensure_ascii=False)


def _valid_target(ctx):
    return json.dumps(_target_payload(ctx), ensure_ascii=False)


# --------------------------------------------------------------------------- #
# extraction / parsing contract
# --------------------------------------------------------------------------- #

def test_01_plain_and_fenced_json():
    assert parse_model_json('{"title":"题","text":"正文"}')["title"] == "题"
    assert parse_model_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_02_content_block_list_and_reasoning_metadata_ignored():
    payload = {"title": "题", "text": "正文"}
    raw = _response(
        [{"type": "reasoning", "reasoning": "SECRET_REASONING_MUST_NOT_BE_USED"},
         {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        metadata={"finish_reason": "stop"},
        usage={"total_tokens": 12},
        additional={"reasoning_content": "SECRET_REASONING_METADATA"},
    )
    text, info = extract_formal_answer(raw)
    assert text == json.dumps(payload, ensure_ascii=False)
    assert "SECRET" not in text
    assert info["ignored_reasoning_blocks"] == 1
    assert info["reasoning_metadata_present"] is True
    assert info["answer_source"] == "text_blocks"
    assert parse_model_json(raw) == payload


def test_03_reasoning_only_never_becomes_answer():
    raw = _response(
        [{"type": "reasoning", "reasoning": '{"title":"假","text":"假"}'}],
        additional={"reasoning_content": '{"title":"假","text":"假"}'},
    )
    with pytest.raises(GenerationSupportError) as exc:
        parse_model_json(raw)
    assert exc.value.code == "OUTPUT_INVALID"
    assert exc.value.category == "empty_output"
    text, info = extract_formal_answer(raw)
    assert text == ""


@pytest.mark.parametrize("raw, category", [
    ("", "empty_output"),
    ("   ", "empty_output"),
    ("not json at all", "invalid_json"),
    ('{"a": }', "invalid_json"),
    ('{"a": "unfinished', "truncated_json"),
    ('{"a": 1}\n{"b": 2}', "multiple_json_objects"),
    ('{"a": 1} tail {"b": 2}', "multiple_json_objects"),
    ("[1, 2]", "json_not_an_object"),
    ("null", "json_not_an_object"),
    ('```json\n{"a": 1}\n```', None),
])
def test_04_json_failure_categories(raw, category):
    if category is None:
        assert parse_model_json(raw) == {"a": 1}
        return
    with pytest.raises(GenerationSupportError) as exc:
        parse_model_json(raw)
    assert exc.value.code == "OUTPUT_INVALID"
    assert exc.value.category == category


def test_05_single_json_with_prose_is_accepted_but_two_objects_rejected():
    assert parse_model_json('说明文字\n{"a": 1}\n尾注') == {"a": 1}
    with pytest.raises(GenerationSupportError) as exc:
        parse_model_json('{"a": 1}\n{"b": 2}')
    assert exc.value.category == "multiple_json_objects"


# --------------------------------------------------------------------------- #
# formal failure diagnostics and safety
# --------------------------------------------------------------------------- #

def test_06_master_failure_records_diagnostic_and_releases_reservation(monkeypatch, tmp_path):
    monkeypatch.setenv("FORMAL_CREATE_DIAGNOSTIC_DIR", str(tmp_path))
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    bad = ResponseModel(_response(
        [{"type": "text", "text": "not-json-SECRET_FORMAL_ANSWER"}],
        metadata={"finish_reason": "stop"},
        usage={"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
        additional={"reasoning_content": "SECRET_REASONING_NOT_IN_FILE"},
    ))
    target = ResponseModel(_response(_valid_target(ctx)))
    with pytest.raises(ContentMasterError) as exc:
        create_formal_task(
            tid, session_store=store, version_store=versions, claim_store=claims,
            claim_extractor=extractor, master_generator=bad, target_generator=target)
    assert exc.value.code == "OUTPUT_INVALID"
    assert target.calls == 0
    assert len(versions._versions) == 0 and len(claims) == 0
    assert store.machine.get(tid).stage == "CREATE"
    diag = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["phase"] == "master"
    assert diag["provider"] == get_model_profile_metadata()["provider"]
    assert diag["model"] == get_model_profile_metadata()["model"]
    assert diag["profile"] == "text_generation"
    assert diag["prompt_chars"] > 0 and diag["skill_sha256"]
    assert diag["model_calls"] == 1 and diag["elapsed_seconds"] >= 0
    assert diag["response_type"] == "SimpleNamespace"
    assert diag["answer_chars"] == len("not-json-SECRET_FORMAL_ANSWER")
    assert diag["finish_reason"] == "stop"
    assert diag["usage_metadata"]["total_tokens"] == 7
    assert diag["reasoning_metadata_present"] is True
    assert diag["parse_error"] == "invalid_json" and diag["status"] == "output_invalid"
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["formal_answer_sample"] == "not-json-SECRET_FORMAL_ANSWER"
    assert "SECRET_REASONING" not in files[0].read_text(encoding="utf-8")
    # Reservation was released; a clean retry succeeds.
    good_master = FakeMasterModel(_payload(ctx))
    good_target = FakeMasterModel(_target_payload(ctx))
    result = create_formal_task(
        tid, session_store=store, version_store=versions, claim_store=claims,
        claim_extractor=extractor, master_generator=good_master, target_generator=good_target)
    assert result["workflow"]["stage"] == "REVISE_AUDIT"


def test_07_target_failure_records_diagnostic_and_no_half_versions():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    master = FakeMasterModel(_payload(ctx))
    target = ResponseModel(_response(
        [{"type": "text", "text": '{"post": "incomplete"'}],
        metadata={"finish_reason": "length"},
        usage={"total_tokens": 9},
    ))
    with pytest.raises(ContentMasterError) as exc:
        create_formal_task(
            tid, session_store=store, version_store=versions, claim_store=claims,
            claim_extractor=extractor, master_generator=master, target_generator=target)
    assert exc.value.code == "OUTPUT_INVALID"
    assert master.calls == 1 and target.calls == 1
    assert len(versions._versions) == 0 and len(claims) == 0
    assert store.machine.get(tid).stage == "CREATE"
    state = store.machine.get(tid)
    assert state.formal_master_version_id is None and state.formal_target_version_id is None
    diag = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["phase"] == "target"
    assert diag["parse_error"] == "truncated_json"
    assert diag["finish_reason"] == "length"
    assert diag["answer_chars"] == len('{"post": "incomplete"')


def test_08_model_invoke_failure_has_diagnostic_with_no_raw_answer():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    bad = FakeMasterModel(error=RuntimeError("offline invoke failure"))
    target = FakeMasterModel(_target_payload(ctx))
    with pytest.raises(ContentMasterError) as exc:
        create_formal_task(
            tid, session_store=store, version_store=versions, claim_store=claims,
            claim_extractor=extractor, master_generator=bad, target_generator=target)
    assert exc.value.code == "MODEL_EXECUTION_FAILED"
    diag = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["phase"] == "master"
    assert diag["status"] == "model_execution_failed"
    assert diag["model_calls"] == 1 and diag["answer_chars"] is None
    assert len(versions._versions) == 0 and len(claims) == 0


def test_09_success_with_content_blocks_records_phase_diagnostics_and_audits():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    master = ResponseModel(_response(
        [{"type": "text", "text": _valid_master(ctx)}],
        metadata={"finish_reason": "stop"}, usage={"total_tokens": 20},
    ))
    target = ResponseModel(_response(
        [{"type": "output_text", "text": _valid_target(ctx)}],
        metadata={"finish_reason": "stop"}, usage={"total_tokens": 30},
    ))
    result = create_formal_task(
        tid, session_store=store, version_store=versions, claim_store=claims,
        claim_extractor=extractor, master_generator=master, target_generator=target)
    assert result["workflow"]["stage"] == "REVISE_AUDIT"
    assert result["master_step_audit"]["verdict"] == "COMPLETE"
    assert result["target_step_audit"]["verdict"] == "COMPLETE"
    c05m = next(s for s in result["master_step_audit"]["steps"] if s["step_id"] == "C05")
    c05t = next(s for s in result["target_step_audit"]["steps"] if s["step_id"] == "C05")
    dm = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(c05m["detail"]["diagnostic_id"])
    dt = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(c05t["detail"]["diagnostic_id"])
    assert dm["phase"] == "master" and dm["answer_source"] == "text_blocks"
    assert dt["phase"] == "target" and dt["answer_source"] == "text_blocks"
    assert dm["status"] == "ok" and dt["status"] == "ok"
    assert dm["model_calls"] == 1 and dt["model_calls"] == 1


def test_10_model_factory_failure_records_zero_calls(monkeypatch):
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    monkeypatch.setattr(create_service, "get_text_generation_model",
                        lambda: (_ for _ in ()).throw(ValueError("missing key")))
    with pytest.raises(ContentMasterError) as exc:
        create_formal_task(
            tid, session_store=store, version_store=versions, claim_store=claims,
            claim_extractor=extractor, master_generator=None,
            target_generator=None)
    assert exc.value.code == "MODEL_UNAVAILABLE"
    diag = DEFAULT_GENERATION_DIAGNOSTIC_STORE.get(exc.value.diagnostic_id)
    assert diag["status"] == "model_unavailable" and diag["model_calls"] == 0
    assert len(versions._versions) == 0 and len(claims) == 0


def test_11_prompt_forbids_unescaped_ascii_quotes_in_json_strings(monkeypatch):
    from tools.content_master_gen import CONTENT_MASTER_SYSTEM_PROMPT, build_content_master_prompt
    from tools.transcreation_gen import TRANSCREATION_SYSTEM_PROMPT, build_transcreation_prompt
    from tools.generation_support import load_generation_skills, load_transcreation_skills
    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    master_skills = load_generation_skills("post")
    target_skills = load_transcreation_skills("post")
    master_prompt = build_content_master_prompt(ctx, master_skills)
    master = _payload(ctx)
    from tools.content_master_gen import parse_content_master_output
    draft = parse_content_master_output(master, ctx=ctx)
    target_prompt = build_transcreation_prompt(ctx, draft, target_skills)
    for text in [CONTENT_MASTER_SYSTEM_PROMPT, TRANSCREATION_SYSTEM_PROMPT, master_prompt, target_prompt]:
        assert ("ASCII" in text and "双引号" in text) or "ASCII double quotes" in text
    with pytest.raises(GenerationSupportError) as exc:
        parse_model_json('{"text": "合称中国"四大名绣"。"}')
    assert exc.value.category == "invalid_json"


class BindRecordingModel(ResponseModel):
    def __init__(self, response):
        super().__init__(response)
        self.bound_kwargs = None

    def bind(self, **kwargs):
        self.bound_kwargs = kwargs
        return self


def test_12_formal_create_binds_json_object_mode_for_both_stages():
    store, _, tid = _ready()
    versions, claims, extractor = _deps()
    ctx = prepare_create_context(tid, session_store=store)
    master = BindRecordingModel(_response(_valid_master(ctx), metadata={"finish_reason": "stop"}))
    target = BindRecordingModel(_response(_valid_target(ctx), metadata={"finish_reason": "stop"}))
    result = create_formal_task(
        tid, session_store=store, version_store=versions, claim_store=claims,
        claim_extractor=extractor, master_generator=master, target_generator=target)
    assert master.bound_kwargs == {"response_format": {"type": "json_object"}}
    assert target.bound_kwargs == {"response_format": {"type": "json_object"}}
    assert result["workflow"]["stage"] == "REVISE_AUDIT"


def test_13_claim_text_with_terminal_period_locates_clause_but_paraphrase_rejects():
    from tools.generation_support import validate_evidence_map
    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    eid = ctx.evidence_pack.items[0].evidence_id
    text = "在中国工艺美术发展史上，苏绣占有重要地位，与粤绣、湘绣、蜀绣合称四大名绣。"
    rows = validate_evidence_map([{
        "claim_id": "C1", "claim_text": "在中国工艺美术发展史上，苏绣占有重要地位。",
        "claim_type": "fact", "evidence_ids": [eid],
    }], text=text, evidence_pack=ctx.evidence_pack)
    assert rows[0]["claim_text"].endswith("。")
    with pytest.raises(GenerationSupportError) as exc:
        validate_evidence_map([{
            "claim_id": "C1", "claim_text": "苏绣是中国最重要的工艺美术。",
            "claim_type": "fact", "evidence_ids": [eid],
        }], text=text, evidence_pack=ctx.evidence_pack)
    assert exc.value.code == "CLAIM_TEXT_UNLOCATED"


# --------------------------------------------------------------------------- #
# S1-1E final: punctuation tolerance boundary + verbatim claim_text guidance
# --------------------------------------------------------------------------- #

def test_14_punctuation_fallback_never_matches_inside_latin_word_or_number():
    from tools.generation_support import _claim_text_locates
    # exact copies always pass
    assert _claim_text_locates("苏绣艺术，正走向世界。", "苏绣艺术，正走向世界。")
    # sentence-final punctuation tolerance works on real boundaries
    assert _claim_text_locates("苏绣艺术，正走向世界。", "苏绣艺术，正走向世界")
    assert _claim_text_locates("2006年，苏绣列入名录，项目编号Ⅶ-18。", "项目编号Ⅶ-18。")
    assert _claim_text_locates("Suzhou embroidery is a craft", "Suzhou embroidery is")
    # truncated Latin word / number must not match mid-token
    assert not _claim_text_locates("start here", "art.")
    assert not _claim_text_locates("craftsmanship matters", "craftsman.")
    # number fragment: claim "18。" must not match the trailing digits of "Ⅶ-18" style ids
    assert not _claim_text_locates("项目编号88-18，类别", "8，类别。")
    assert not _claim_text_locates("registered in 2006.", "6.")
    assert not _claim_text_locates("作品1999年完成", "99年完成。")
    # proper boundary with number still accepted
    assert _claim_text_locates("2006年，苏绣列入第一批名录。", "2006年，苏绣列入第一批名录。")


def test_15_prompts_require_verbatim_claim_text_copy():
    from tools.content_master_gen import (
        CONTENT_MASTER_SYSTEM_PROMPT,
        build_content_master_prompt,
        parse_content_master_output,
    )
    from tools.transcreation_gen import TRANSCREATION_SYSTEM_PROMPT, build_transcreation_prompt
    from tools.generation_support import load_generation_skills, load_transcreation_skills

    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    master_skills = load_generation_skills("post")
    target_skills = load_transcreation_skills("post")
    master_prompt = build_content_master_prompt(ctx, master_skills)
    draft = parse_content_master_output(_payload(ctx), ctx=ctx)
    target_prompt = build_transcreation_prompt(ctx, draft, target_skills)
    for text in [CONTENT_MASTER_SYSTEM_PROMPT, TRANSCREATION_SYSTEM_PROMPT,
                 master_prompt, target_prompt]:
        assert "claim_text" in text
        assert "逐字" in text or "verbatim" in text
        assert "copied" in text or "复制" in text


def test_16_six_claims_with_sentence_final_period_changes_are_located():
    from tools.generation_support import validate_evidence_map

    store, _, tid = _ready()
    ctx = prepare_create_context(tid, session_store=store)
    ids = [item.evidence_id for item in ctx.evidence_pack.items]
    text = (
        "苏绣以精细雅洁著称，是苏州地区的代表性工艺。\n\n"
        "苏绣的针法讲究，色彩清雅，题材多取自自然。\n\n"
        "镇湖聚集大量绣娘，形成了完整的产业链条。"
    )
    rows = validate_evidence_map([
        {"claim_id": "C1", "claim_text": "苏绣以精细雅洁著称。", "claim_type": "fact", "evidence_ids": [ids[0]]},
        {"claim_id": "C2", "claim_text": "是苏州地区的代表性工艺。", "claim_type": "fact", "evidence_ids": [ids[0]]},
        {"claim_id": "C3", "claim_text": "苏绣的针法讲究。", "claim_type": "fact", "evidence_ids": [ids[0]]},
        {"claim_id": "C4", "claim_text": "色彩清雅，题材多取自自然。", "claim_type": "fact", "evidence_ids": [ids[1]]},
        {"claim_id": "C5", "claim_text": "镇湖聚集大量绣娘。", "claim_type": "fact", "evidence_ids": [ids[1]]},
        {"claim_id": "C6", "claim_text": "形成了完整的产业链条。", "claim_type": "fact", "evidence_ids": [ids[1]]},
    ], text=text, evidence_pack=ctx.evidence_pack)
    assert len(rows) == 6
    assert [r["claim_id"] for r in rows] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    assert all(r["support_status"] == "NOT_EVALUATED" for r in rows)
