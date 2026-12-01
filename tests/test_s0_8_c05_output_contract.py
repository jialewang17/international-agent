"""S0-8: C05 validation and extraction must select the same string body.

Regression for three reproduced failures:

1. ``post`` is a dict while ``body`` is valid text -> body must be used, never
   the dict stringified.
2. ``article`` is a list while ``post`` is valid -> post may be used, and no
   ``AttributeError`` on ``.strip()``.
3. ``article`` is valid but ``headline`` is an int -> OUTPUT_INVALID before C05
   can pass.
"""
import json
from types import SimpleNamespace

from utils.genre_contracts import OUTPUT_BODY, OUTPUT_POST, OUTPUT_WIRE, contract_for

from tools import story_post_gen as gen


def _rows():
    return [
        {
            "category": "culture",
            "statement": "苏绣于2006年列入国家级非物质文化遗产名录",
            "source": "https://www.ihchina.cn/suxiu",
            "source_type": "本地库",
            "retrieval": "kb",
        }
    ]


def _stub_generation(monkeypatch, payload, genre="post"):
    contract = contract_for(genre)
    loaded = SimpleNamespace(
        files=[contract.method_path],
        skill_ids=[contract.skill_id],
        sha256="stub",
        chars=10,
        text="stub skill text",
    )
    monkeypatch.setattr(gen, "retrieve_statements", lambda *a, **k: _rows())
    monkeypatch.setattr(
        gen, "check_theme_evidence_alignment", lambda *a, **k: {"ok": True}
    )
    monkeypatch.setattr(gen, "resolve_always_on", lambda: ([], []))
    monkeypatch.setattr(gen, "load_required_skills", lambda *a, **k: loaded)
    monkeypatch.setattr(gen, "_llm_text", lambda prompt: json.dumps(payload, ensure_ascii=False))


def test_dict_post_falls_back_to_valid_body_without_stringifying():
    text, error = gen._contract_body(OUTPUT_POST, {"post": {"bad": 1}, "body": "  合法正文  "})
    assert error is None
    assert text == "合法正文"


def test_list_article_falls_back_to_valid_post_without_attribute_error():
    text, error = gen._contract_body(OUTPUT_WIRE, {"article": ["x"], "post": "合法正文"})
    assert error is None
    assert text == "合法正文"


def test_non_string_headline_is_rejected_before_c05():
    parsed = {"article": "合法正文", "headline": 123}
    error = gen._validate_contract_output(OUTPUT_WIRE, parsed)
    assert error and "headline" in error and "int" in error


def test_no_valid_body_is_output_invalid():
    text, error = gen._contract_body(OUTPUT_POST, {"post": {"x": 1}, "body": ["y"]})
    assert text is None
    assert error and "OUTPUT_INVALID" in error

    error = gen._validate_contract_output(OUTPUT_BODY, {"post": 42, "body": None})
    assert error and "OUTPUT_INVALID" in error


def test_canonical_key_wins_when_both_are_valid_strings():
    assert gen._contract_body(OUTPUT_POST, {"post": "post 正文", "body": "body 正文"})[0] == "post 正文"
    assert gen._contract_body(OUTPUT_BODY, {"body": "body 正文", "post": "post 正文"})[0] == "body 正文"
    assert gen._contract_body(OUTPUT_WIRE, {"article": "article 正文", "post": "post 正文"})[0] == "article 正文"


def test_all_six_contracts_accept_their_canonical_body():
    for genre in ("post", "news", "feature", "indepth", "script", "faq"):
        contract = contract_for(genre)
        key = {"post": "post", "news": "article"}.get(genre, "body")
        parsed = {key: f"{genre} 正文", "headline": "标题"} if genre == "news" else {key: f"{genre} 正文"}
        assert gen._validate_contract_output(contract.output_contract, parsed) is None, genre


def test_generation_uses_body_fallback_and_records_c05_ok(monkeypatch):
    _stub_generation(monkeypatch, {"post": {"bad": 1}, "body": "合法正文"}, genre="post")
    result = gen.run_story_post_generation(theme="苏绣", genre="post")

    assert "error" not in result
    assert result["post"] == "合法正文"
    steps = {s["step_id"]: s for s in result["step_audit"]["steps"]}
    assert steps["C05"]["status"] == "OK"
    assert steps["C06"]["status"] == "OK"


def test_invalid_headline_blocks_c05_and_c06(monkeypatch):
    _stub_generation(
        monkeypatch,
        {"article": "通稿正文", "headline": 123, "dateline": "苏州"},
        genre="news",
    )
    result = gen.run_story_post_generation(theme="苏绣", genre="news")

    assert result["post"] == ""
    assert result["generation_status"] == "OUTPUT_INVALID"
    assert "headline" in result["error"]
    steps = {s["step_id"]: s for s in result["step_audit"]["steps"]}
    assert steps["C05"]["status"] == "FAILED"
    assert steps["C06"]["status"] == "NOT_RUN"


def test_api_failure_returns_no_content_version(monkeypatch):
    from fastapi.testclient import TestClient

    import api.main as api_main

    monkeypatch.setattr(
        gen,
        "run_story_post_generation",
        lambda **kwargs: {"error": "OUTPUT_INVALID", "post": "", "generation_status": "OUTPUT_INVALID"},
    )
    client = TestClient(api_main.app)
    resp = client.post("/api/posts/generate", json={"theme": "苏绣", "genre": "post"})
    payload = resp.json()

    assert payload["ok"] is False
    assert "content_version_id" not in payload["data"]
    assert "content_version_id" not in resp.text
