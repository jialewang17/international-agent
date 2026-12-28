"""S1-4B-FIX independent offline regression checks for the full project.
Place alongside test_formal_revision.py in tests/. From the project root run
python scripts/run_offline_tests.py tests/test_s1_4b_fix_review.py -q
Only TEST DOUBLEs and new in-memory replay stores are used. No live calls.
"""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace
import json

import pytest
import test_formal_revision as tr
from api.formal_evaluation import build_part3_evidence_context
from api.formal_revision import FormalRevisionError, run_formal_revision, _problem_count
from api.revision_input import RevisionInputError
from api.revision_plan import RevisionPlanError, compile_revision_plan
from tools.generation_support import GenerationSupportError
from tools.revision_gen import validate_revision_fact_constraints


def _run(env, generator, semantic, content, rounds=1):
    return run_formal_revision(
        base_version_id=env["target"].content_version_id,
        evaluation_id=env["evaluation_id"], version_store=env["versions"],
        claim_store=env["claims"], evidence_pack_store=env["packs"],
        evaluation_result_store=env["results"], evaluation_audit_store=env["audits"],
        session_store=env["sessions"], revision_store=env["revisions"],
        generator=generator, semantic_judge=semantic, content_judge=content,
        claim_extractor=env["extractor"], max_iterations=rounds,
    )


def _fresh(**extra):
    return (tr.build_replay_env(),
            tr.SequenceGenerator([tr._payload(tr.VALID_REVISED_CONTENT, **extra)]),
            tr.MockSemanticJudge(verdict="SUPPORTED"), tr.MockContentJudge())


def test_safe_control_and_both_actual_messages():
    env, g, s, c = _fresh()
    result = _run(env, g, s, c)
    assert result.status == "REVISION_COMPLETED"
    assert g.calls == s.calls == c.calls == 1
    assert len(g.prompts[0]) == 2
    for msg in g.prompts[0]:
        assert "ritual offerings to ancestors" not in msg
    assert result.new_evaluation.human_review == "PENDING"
    assert result.new_evaluation.overall_score is None


def _display(marker, **extra):
    env, g, s, c = _fresh(**extra)
    try:
        result = _run(env, g, s, c)
    except FormalRevisionError as err:
        assert err.code and len(env["versions"].get_history(env["task_id"])) == 2
        return
    if result.status == "REVISION_PART1_BLOCKED":
        assert c.calls == 0
        return
    version = env["versions"].get_version(result.new_version_id)
    saved = json.dumps(version.genre_output, ensure_ascii=False) + version.content
    claims = [x["claim_text"] for x in s.last_context["claims"]]
    # A supporting mock can only judge the assertions it actually receives.
    assert marker not in saved or any(marker in x for x in claims), (saved, claims)


def test_five_w_must_not_bypass_claim_extraction():
    _display("palace", five_w={"what": "tea was first brewed in a palace."})


def test_hashtag_must_not_bypass_claim_extraction():
    _display("teawasfirstbrewedinapalace", hashtags=["#teawasfirstbrewedinapalace"])


def _bad_binding(**changes):
    env = tr.build_replay_env()
    row = env["audits"]._records[env["evaluation_id"]]["part1"]["claims"][0]
    row.update(changes)
    with pytest.raises(RevisionInputError):
        tr._input_from_env(env)


def test_nonfactual_label_conflicting_with_supported_trace():
    _bad_binding(claim_class="NON_FACTUAL_EXPRESSION")


def test_blocked_claim_in_passed_audit():
    _bad_binding(claim_gate_status="BLOCKED")


def test_missing_span_cannot_silently_shrink_protection():
    _bad_binding(original_span_status="ORIGINAL_SPAN_MISSING")


def test_judge_evidence_must_belong_to_current_claim():
    env = tr.build_replay_env()
    p1 = env["audits"]._records[env["evaluation_id"]]["part1"]
    p1["claims"][0]["semantic_support_detail"]["evidence_ids"] = ["not-in-pack"]
    with pytest.raises(RevisionInputError):
        tr._input_from_env(env)


def test_duplicate_trace_cannot_be_hidden_by_dict():
    env = tr.build_replay_env()
    traces = env["results"]._results[env["evaluation_id"]].claim_traces
    traces.append(deepcopy(traces[0]))
    with pytest.raises(RevisionInputError):
        tr._input_from_env(env)


def test_passed_ids_must_agree_with_per_claim_status():
    env = tr.build_replay_env()
    env["audits"]._records[env["evaluation_id"]]["part1"]["passed_claim_ids"] = []
    with pytest.raises(RevisionInputError):
        tr._input_from_env(env)


def test_part3_only_gets_evidence_selected_by_part1():
    ri = tr._input_from_env(tr.build_replay_env())
    p1 = deepcopy(ri.part1)
    row = p1["claims"][0]
    selected = set(row["semantic_support_detail"]["evidence_ids"])
    other = next(x.evidence_id for x in ri.evidence_pack.items if x.evidence_id not in selected)
    row["candidate_evidence_ids"].append(other)
    ctx = build_part3_evidence_context(part1=SimpleNamespace(**p1), evidence_pack=ri.evidence_pack)
    fact = next(x for x in ctx["facts"] if x["claim_id"] == row["claim_id"])
    assert set(fact["evidence_ids"]) == selected
    assert all(x["evidence_id"] in selected for x in fact["original_excerpts"])


def _number(source, added):
    ri = tr._input_from_env(tr.build_replay_env())
    if source:
        span = ri.evidence_pack.items[0].spans[0]
        span.text += " Archive entry: " + source + "."
        span.end = span.start + len(span.text)
    else:
        ri = replace(ri, master_content=ri.master_content + " 3333")
    with pytest.raises(GenerationSupportError) as err:
        validate_revision_fact_constraints(
            base_content=ri.base_content,
            new_content=tr.VALID_REVISED_CONTENT + " It began in " + added + ".",
            revision_input=ri, plan=compile_revision_plan(ri),
            new_evidence_map=tr.VALID_REVISED_EVIDENCE_MAP,
        )
    assert err.value.code == "UNSUPPORTED_NEW_FACT"


def test_partial_number_inside_date_does_not_authorize_number():
    _number("2022-11-30", "202")


def test_percentage_is_a_whole_unit():
    _number("12%", "2%")


def test_master_alone_cannot_authorize_new_number():
    _number("", "3333")


def test_positive_spans_alone_are_not_revision_targets():
    ri = tr._input_from_env(tr.build_replay_env())
    for dim in ri.evaluation.dimensions:
        dim.problems = []
        dim.revision_suggestion = ""
    ri.evaluation.priority_issues = []
    ri.evaluation.revision_suggestions = []
    assert any(dim.evidence_spans for dim in ri.evaluation.dimensions)
    try:
        plan = compile_revision_plan(ri)
    except RevisionPlanError as err:
        assert err.code == "NO_EXECUTABLE_REVISION_ACTIONS"
    else:
        assert not plan.targets


def test_one_problem_count_rule():
    ri = tr._input_from_env(tr.build_replay_env())
    plan = compile_revision_plan(ri)
    assert {t.dimension_id: t.before_problem_count for t in plan.targets} == {
        t.dimension_id: _problem_count(ri.evaluation, t.dimension_id) for t in plan.targets
    }


def test_first_reevaluation_failure_retains_actual_generation():
    env, g, s, _ = _fresh()
    c = tr.MockContentJudge(error=RuntimeError("TEST DOUBLE Part 3"))
    with pytest.raises(FormalRevisionError) as err:
        _run(env, g, s, c)
    rec = env["revisions"].get(err.value.revision_id)
    assert g.calls == s.calls == c.calls == 1
    assert rec["stage"] == "reevaluation" and rec["mock_model_calls"] >= 1
    assert rec["generator_execution"]["diagnostic_id"]
    assert rec["generator_execution"]["user_message_sha256"] == sha256(
        g.prompts[0][1].encode()).hexdigest()


def test_second_reevaluation_failure_never_uses_first_prompt_hash():
    env, g, s, _ = _fresh()
    g.payloads.append(tr._payload(tr.VALID_REVISED_CONTENT_2, tr.VALID_REVISED_EVIDENCE_MAP_2))
    c = tr._recommended_content_judge()
    def second_failure(*args):
        if c.calls == 2:
            raise RuntimeError("TEST DOUBLE second Part 3")
    c._on_judge = second_failure
    with pytest.raises(FormalRevisionError) as err:
        _run(env, g, s, c, 2)
    rec = env["revisions"].get(err.value.revision_id)
    assert g.calls == s.calls == c.calls == 2
    hashes = [sha256(msgs[1].encode()).hexdigest() for msgs in g.prompts]
    assert hashes[0] != hashes[1]
    assert rec["generator_execution"]["user_message_sha256"] == hashes[1]


def _raise_after_write(which):
    env, g, s, c = _fresh()
    store, name = {"version": ("versions", "create_revision"),
                   "claims": ("claims", "put_many_tracked"),
                   "record": ("revisions", "put")}[which]
    original = getattr(env[store], name)
    before = (len(env["versions"].get_history(env["task_id"])), len(env["claims"]),
              len(env["results"]), len(env["audits"]))
    written = []
    def fail_once(*args, **kwargs):
        obj = original(*args, **kwargs)
        if not written:
            written.append(obj)
            raise RuntimeError("TEST DOUBLE after successful " + which + " write")
        return obj
    setattr(env[store], name, fail_once)
    with pytest.raises(FormalRevisionError) as err:
        _run(env, g, s, c)
    assert written
    assert before == (len(env["versions"].get_history(env["task_id"])), len(env["claims"]),
                      len(env["results"]), len(env["audits"]))
    rec = env["revisions"].get(err.value.revision_id)
    assert rec is None or rec["status"] == "REVISION_FAILED"
    assert all(r["status"] == "REVISION_FAILED" for r in env["revisions"]._records.values())


def test_version_write_then_exception():
    _raise_after_write("version")


def test_claim_write_then_exception():
    _raise_after_write("claims")


def test_record_write_then_exception():
    _raise_after_write("record")
