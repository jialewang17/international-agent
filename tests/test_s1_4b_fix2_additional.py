"""Additional offline controls. Only use the repository's local test doubles."""

import pytest
import test_formal_revision as tr
from test_s1_4b_fix_review import _fresh, _run
from api.formal_revision import FormalRevisionError
from tools.revision_gen import _numbers, _require_display_coverage
from tools.generation_support import GenerationSupportError


def _tag_env(link=True):
    env, g, s, c = _fresh(hashtags=["#Tea"])
    g.payloads[0]["post"] += "\n\n#Tea"
    if link:
        g.payloads[0]["evidence_map"].append({
            "claim_id": "C4", "claim_text": "#Tea", "claim_type": "fact",
            "evidence_ids": ["ev_s13b_tea_unesco"],
        })
    return env, g, s, c


def test_tag_line_with_link_is_actually_judged():
    env, g, s, c = _tag_env()
    out = _run(env, g, s, c)
    assert out.status == "REVISION_COMPLETED"
    assert s.calls == c.calls == 1
    assert any(x["claim_text"] == "#Tea" for x in s.last_context["claims"])
    version = env["versions"].get_version(out.new_version_id)
    assert version.genre_output["hashtags"] == ["#Tea"]


def test_unlinked_tag_cannot_be_ignored():
    env, g, s, c = _tag_env(False)
    out = _run(env, g, s, c)
    assert out.status == "REVISION_PART1_BLOCKED"
    assert not out.new_evaluation.dimensions and c.calls == 0


def test_unsupportable_tag_stops_rubric_even_with_candidate_link():
    env, g, _, c = _tag_env()
    def callback(**kw):
        return [dict(claim_id=row["claim_id"], claim_class="FACTUAL_CLAIM",
                     verdict="UNSUPPORTED" if row["claim_text"] == "#Tea" else "SUPPORTED",
                     evidence_ids=row["candidate_evidence_ids"]) for row in kw["claims"]]
    s = tr.MockSemanticJudge(callback=callback)
    out = _run(env, g, s, c)
    assert s.calls == 1 and c.calls == 0
    assert out.status == "REVISION_PART1_BLOCKED"


def test_numeric_format_and_unit_boundaries():
    assert _numbers("1,200 5 % 2022/1/9") == {"1200", "5%", "2022-01-09"}
    assert _numbers("2022年1月9日 15.25%") == {"2022-01-09", "15.25%"}
    assert _numbers("12%") != _numbers("12")


def test_display_mirror_preserves_role_and_negation():
    _require_display_coverage("Who: local residents.", {"five_w": {"Who": "local residents."}})
    with pytest.raises(GenerationSupportError):
        _require_display_coverage("Where: local residents.", {"five_w": {"Who": "local residents."}})
    with pytest.raises(GenerationSupportError):
        _require_display_coverage("It did not start here.", {"quotes_used": ["start here."]})


def test_unbound_news_metadata_cannot_bypass_review():
    for key, value in (("title_or_hook", "An invented account."),
                       ("wire_plan", {"extra": {"name": "An invented account."}}),
                       ("quotes_used", [{"speaker": "An invented account."}])):
        with pytest.raises(GenerationSupportError):
            _require_display_coverage("A simple story.", {key: value})


def test_generation_and_judge_call_accounting_on_failure():
    env, g, s, _ = _fresh()
    c = tr.MockContentJudge(error=RuntimeError("TEST DOUBLE"))
    with pytest.raises(FormalRevisionError) as ex:
        _run(env, g, s, c)
    record = env["revisions"].get(ex.value.revision_id)
    assert record["judge_execution"]["part1_model_calls"] == 1
    assert record["judge_execution"]["part3_model_calls"] == 1
    assert record["model_calls"] == record["mock_model_calls"] == 3
    assert record["real_model_calls"] == 0


def test_no_stale_success_even_if_writer_always_raises_after_put():
    env, g, s, c = _fresh()
    original = env["revisions"].put
    def write_then_fail(key, row):
        original(key, row)
        raise RuntimeError("TEST DOUBLE")
    env["revisions"].put = write_then_fail
    with pytest.raises(FormalRevisionError) as ex:
        _run(env, g, s, c)
    assert ex.value.code == "REVISION_FAILURE_RECORD_WRITE_FAILED"
    assert env["revisions"].get(ex.value.revision_id) is None
    assert len(env["versions"].get_history(env["task_id"])) == 2


def test_different_operation_survives_rollback():
    env, g, s, _ = _fresh()
    saved = []
    def concurrent(content, context, rubric):
        claim = env["extractor"].extract(content)[0]
        other = env["versions"].create_revision(
            env["target"].content_version_id, claim.text, claim_ids=[claim.claim_id],
            revision_metadata={"revision_id": "different-operation"})
        saved.append((other.content_version_id, claim))
    c = tr.MockContentJudge(on_judge=concurrent, error=RuntimeError("TEST DOUBLE"))
    with pytest.raises(FormalRevisionError):
        _run(env, g, s, c)
    vid, claim = saved[0]
    assert env["versions"].get_version(vid).content == claim.text
    assert env["claims"].get(env["pack_id"], claim.claim_id) == claim


def test_audit_link_status_checked_before_generation():
    env, g, s, c = _fresh()
    part = env["audits"]._records[env["evaluation_id"]]["part1"]
    part["claims"][0]["candidate_association_status"] = "UNLINKED"
    with pytest.raises(FormalRevisionError) as err:
        _run(env, g, s, c)
    assert err.value.code == "PROTECTED_FACT_BINDING_MISMATCH"
    assert g.calls == s.calls == c.calls == 0
