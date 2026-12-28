"""Offline fault injection. No external calls or HTTP reachability assumptions."""
from copy import deepcopy

import pytest
import test_formal_revision as tr
from test_s1_4b_fix_review import _fresh, _run
from api.formal_revision import FormalRevisionError


def _state(env):
    return deepcopy((env["versions"]._versions, env["claims"]._claims,
                     env["results"]._results, env["audits"]._records))


def _must_reject(env, g, s, c, *, rounds=1):
    before = _state(env)
    with pytest.raises(FormalRevisionError) as caught:
        _run(env, g, s, c, rounds=rounds)
    error = caught.value
    assert error.code in {
        "CONTENT_CHANGED_DURING_EVALUATION", "PLAN_CHANGED_DURING_EVALUATION",
        "NEW_VERSION_CHANGED_DURING_REEVALUATION", "NEW_VERSION_CHANGED_BEFORE_RECORD",
    }, error.code
    assert _state(env) == before
    record = env["revisions"].get(error.revision_id)
    assert len(env["revisions"]) == 1
    assert record["status"] == "REVISION_FAILED" and record["publishable"] is False
    assert record["model_calls"] == record["mock_model_calls"] == 3
    assert record["real_model_calls"] == 0
    assert g.calls == s.calls == c.calls == rounds


def test_snapshot_clean_control():
    env, g, s, c = _fresh()
    out = _run(env, g, s, c)
    v = env["versions"].get_version(out.new_version_id)
    assert out.status == "REVISION_COMPLETED"
    assert v.master_ref == out.new_evaluation.master_version_id
    assert v.evidence_pack_id == out.new_evaluation.audit.evidence_pack_id
    assert out.new_evaluation.human_review == "PENDING"


@pytest.mark.parametrize("field", [
    "five_w", "hashtags", "master_ref", "evidence_pack_id",
    "content", "plan_revision", "title_or_hook", "claim_ids", "evidence_map",
    "task_id", "revision_metadata",
])
def test_snapshot_during_part3(field):
    env, g, s, _ = _fresh()
    entered = []

    def mutate(*args, **kwargs):
        v = env["versions"].get_version(s.last_context["content_version_id"])
        entered.append(v.content_version_id)
        if field == "five_w":
            v.genre_output["five_w"]["what"] = "Tea was first brewed in a palace."
        elif field == "hashtags":
            v.genre_output["hashtags"].append("#TeaWasFirstBrewedInAPalace")
        elif field == "title_or_hook":
            v.genre_output[field] = "Tea was first brewed in a palace."
        elif field == "claim_ids":
            v.claim_ids.clear()
        elif field == "plan_revision":
            v.plan_revision += 1
        elif field == "evidence_map":
            v.evidence_map[0]["claim_text"] = "Changed claim."
        elif field == "revision_metadata":
            v.revision_metadata["revision_id"] = "changed-owner"
        else:
            setattr(v, field, "changed-during-Part3")

    _must_reject(env, g, s, tr.MockContentJudge(on_judge=mutate))
    assert len(entered) == 1
    assert "palace" not in str(s.last_context["claims"]).lower()


@pytest.mark.parametrize("field", ["claim_ids", "master_ref", "evidence_pack_id", "five_w"])
def test_snapshot_after_audit_before_record(field):
    env, g, s, c = _fresh()
    put = env["audits"].put
    def change_after_store(*args, **kwargs):
        result = put(*args, **kwargs)
        v = env["versions"].get_version(s.last_context["content_version_id"])
        if field == "claim_ids":
            v.claim_ids.clear()
        elif field == "five_w":
            v.genre_output["five_w"]["what"] = "Untested extra text."
        else:
            setattr(v, field, "changed-after-audit")
        return result
    env["audits"].put = change_after_store
    _must_reject(env, g, s, c)


def test_snapshot_prior_iteration_drift():
    env, g, s, _ = _fresh()
    g.payloads.append(tr._payload(tr.VALID_REVISED_CONTENT_2, tr.VALID_REVISED_EVIDENCE_MAP_2))
    c = tr._recommended_content_judge()
    seen = []
    def change_earlier(*args, **kwargs):
        seen.append(s.last_context["content_version_id"])
        if len(seen) == 2:
            v = env["versions"].get_version(seen[0])
            v.genre_output["hashtags"].append("#Untested")
    c._on_judge = change_earlier
    _must_reject(env, g, s, c, rounds=2)
    assert len(set(seen)) == 2


def test_snapshot_during_success_write():
    env, g, s, c = _fresh()
    put = env["revisions"].put
    def change_before_return(key, row):
        saved = put(key, row)
        if row["status"] == "REVISION_COMPLETED":
            env["versions"].get_version(row["new_version_id"]).master_ref = "changed"
        return saved
    env["revisions"].put = change_before_return
    _must_reject(env, g, s, c)


@pytest.mark.parametrize("verdict", ["SUPPORTED", "UNSUPPORTED"])
def test_snapshot_during_part1_never_reaches_part3(verdict):
    env, g, _, c = _fresh()
    before = _state(env)
    def mutate(**kw):
        v = env["versions"].get_version(kw["content_version_id"])
        v.genre_output["hashtags"].append("#Unreviewed")
        return [dict(claim_id=r["claim_id"], claim_class="FACTUAL_CLAIM",
                     verdict=verdict, evidence_ids=r["candidate_evidence_ids"])
                for r in kw["claims"]]
    s = tr.MockSemanticJudge(callback=mutate)
    with pytest.raises(FormalRevisionError) as caught:
        _run(env, g, s, c)
    assert caught.value.code == "CONTENT_CHANGED_DURING_EVALUATION"
    assert _state(env) == before
    assert g.calls == s.calls == 1 and c.calls == 0
    record = env["revisions"].get(caught.value.revision_id)
    assert record["status"] == "REVISION_FAILED" and record["publishable"] is False
    assert record["mock_model_calls"] == 2 and record["real_model_calls"] == 0


def test_snapshot_preserves_other_branch_with_copied_metadata():
    env, g, s, c = _fresh()
    store = env["versions"]
    other = []

    def fork(*args, **kwargs):
        v = store.get_version(s.last_context["content_version_id"])
        other.append(store.create_revision(
            env["target"].content_version_id, v.content,
            revision_metadata=deepcopy(v.revision_metadata), claim_ids=list(v.claim_ids),
        ))
        v.master_ref = "changed"

    c._on_judge = fork
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert exc.value.code == "CONTENT_CHANGED_DURING_EVALUATION"
    assert len(other) == 1
    branch = other[0]
    assert store.get_version(branch.content_version_id) is branch
    assert len(store.get_history(env["task_id"])) == 3
    assert env["claims"].get_many(branch.evidence_pack_id, branch.claim_ids)


@pytest.mark.parametrize("change", [True, False])
def test_snapshot_replacement_is_neither_accepted_nor_deleted(change):
    env, g, s, c = _fresh()
    versions = env["versions"]._versions
    replacement = []

    def swap(*args, **kwargs):
        vid = s.last_context["content_version_id"]
        clone = versions[vid].model_copy(deep=True)
        if change:
            clone.master_ref = "changed"
        versions[vid] = clone
        replacement.append(clone)

    c._on_judge = swap
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert len(replacement) == 1
    clone = replacement[0]
    assert versions.get(clone.content_version_id) is clone
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"
    assert len(env["results"]) == len(env["audits"]) == 1


def test_snapshot_write_then_raise_with_damaged_owner():
    env, g, s, c = _fresh()
    before = _state(env)
    create = env["versions"].create_revision
    written = []

    def fail(*args, **kwargs):
        v = create(*args, **kwargs)
        written.append(v.content_version_id)
        v.task_id = "changed"
        v.revision_metadata = None
        raise RuntimeError("TEST DOUBLE after insert")

    env["versions"].create_revision = fail
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert written and exc.value.code == "REVISION_PERSISTENCE_FAILED"
    assert _state(env) == before
    assert g.calls == 1 and s.calls == c.calls == 0


@pytest.mark.parametrize("which", ["results", "audits"])
def test_snapshot_preserves_late_evaluation_collision(which):
    env, g, s, c = _fresh()
    before = _state(env)
    foreign = []

    def occupy_id(*args, **kwargs):
        candidate = env["versions"].get_version(s.last_context["content_version_id"])
        key = candidate.revision_metadata["new_evaluation_id"]
        if which == "results":
            row = env["results"].get(env["evaluation_id"]).model_copy(
                update={"evaluation_id": key}
            )
            env["results"].put(row)
        else:
            row = {"owner": "other request"}
            env["audits"].put(key, row)
        foreign.append((key, row))

    c._on_judge = occupy_id
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert len(foreign) == 1
    key, row = foreign[0]
    assert env[which].get(key) == row
    before[2 if which == "results" else 3][key] = row
    assert _state(env) == before
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"


@pytest.mark.parametrize("which", ["results", "audits"])
def test_snapshot_own_evaluation_write_then_raise(which):
    env, g, s, c = _fresh()
    before = _state(env)
    put = env[which].put
    written = []

    def fail(*args, **kwargs):
        written.append(put(*args, **kwargs))
        raise RuntimeError("TEST DOUBLE after evaluation write")

    env[which].put = fail
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert len(written) == 1
    assert _state(env) == before
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"


@pytest.mark.parametrize("field", ["plan_revision", "iteration"])
def test_snapshot_rejects_boolean_substitution(field):
    env, g, s, c = _fresh()

    def swap_type(*args, **kwargs):
        v = env["versions"].get_version(s.last_context["content_version_id"])
        if field == "plan_revision":
            assert v.plan_revision == 1
            v.plan_revision = True
        else:
            assert v.revision_metadata["iteration"] == 1
            v.revision_metadata["iteration"] = True

    c._on_judge = swap_type
    _must_reject(env, g, s, c)


def test_snapshot_clean_two_rounds():
    env, g, s, _ = _fresh()
    g.payloads.append(tr._payload(tr.VALID_REVISED_CONTENT_2, tr.VALID_REVISED_EVIDENCE_MAP_2))
    c = tr._recommended_content_judge()
    out = _run(env, g, s, c, rounds=2)
    assert out.status == "REVISION_MAX_ITERATIONS_REACHED"
    assert len(out.iterations) == g.calls == s.calls == c.calls == 2
    assert out.revision_record["publishable"] is False
    assert len(env["results"]) == len(env["audits"]) == 3
    assert env["versions"].get_version(out.new_version_id).parent_version_id == (
        out.iterations[0]["new_version_id"]
    )


@pytest.mark.parametrize("which", ["results", "audits"])
def test_snapshot_rollback_preserves_reinserted_evaluation(which):
    env, g, s, c = _fresh()
    put = env["revisions"].put
    replacements = []

    def replace_then_fail(key, row):
        if row["status"] == "REVISION_COMPLETED":
            eid = row["new_evaluation_id"]
            store = env[which]
            store.rollback([eid])
            if which == "results":
                value = store.get(env["evaluation_id"]).model_copy(update={"evaluation_id": eid})
                store.put(value)
            else:
                value = {"owner": "subsequent writer"}
                store.put(eid, value)
            replacements.append((eid, value))
            raise RuntimeError("TEST DOUBLE record refused")
        return put(key, row)

    env["revisions"].put = replace_then_fail
    with pytest.raises(FormalRevisionError) as exc:
        _run(env, g, s, c)
    assert exc.value.code == "REVISION_RECORD_FAILED"
    assert len(replacements) == 1
    eid, value = replacements[0]
    assert env[which].get(eid) == value
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert env["revisions"].get(exc.value.revision_id)["status"] == "REVISION_FAILED"
