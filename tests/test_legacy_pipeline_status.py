"""S0-2D — the legacy single-shot generator must not claim formal gates.

The old composer parses a theme, retrieves material, checks theme/evidence
alignment and writes a draft. It never produces a NarrativePlan, so it cannot
run Gate A (joint task + plan confirmation), the plan-level Gate B, or Gate C.

These tests pin the corrected state contract:

* ``pipeline_steps`` / ``gates`` keep their historical ids (compatible), but
  unexecuted formal stages are ``n/a`` and the alignment precheck is ``legacy``;
* no gate may be reported as ``ok`` by a successful legacy generation;
* ``legacy.executed_steps`` lists what actually ran;
* a successful draft is still a valid legacy result (capability preserved).

All model calls are local test doubles; no network, no credentials.
"""
import json

import pytest

import tools.story_post_gen as gen


def _states(result):
    return {step["id"]: step for step in result["pipeline_steps"]}


def _gates(result):
    return {gate["id"]: gate for gate in result["gates"]}


def test_blocked_run_marks_formal_stages_not_run():
    state = gen._pipeline_state(
        genre="post",
        skill_ids=["china-story-generation"],
        n_user=0,
        n_local=0,
        evidence_ok=False,
        aligned=False,
        has_draft=False,
    )

    stages = _states(state)
    gates = _gates(state)

    assert stages["GROUND"]["status"] == "stop"
    assert stages["PLAN"]["status"] == "n/a"
    assert stages["CREATE"]["status"] == "n/a"
    assert stages["REVISE_AUDIT"]["status"] == "n/a"
    assert stages["APPROVE"]["status"] == "n/a"

    assert gates["A"]["status"] == "n/a"
    assert gates["B"]["status"] == "stop"
    assert gates["C"]["status"] == "n/a"
    assert state["legacy"]["formal_gates_executed"] is False
    assert state["generation_mode"] == "legacy_independent_draft"


def test_successful_legacy_run_never_reports_a_formal_gate_ok():
    state = gen._pipeline_state(
        genre="post",
        skill_ids=["china-story-generation"],
        n_user=1,
        n_local=2,
        evidence_ok=True,
        aligned=True,
        has_draft=True,
    )

    gates = _gates(state)
    # Gate A always used to be "ok"; Gate B used to be "ok" for alignment.
    assert gates["A"]["status"] == "n/a"
    assert gates["B"]["status"] == "legacy"
    assert gates["C"]["status"] == "n/a"
    assert all(gate["status"] != "ok" for gate in gates.values())

    stages = _states(state)
    assert stages["PLAN"]["status"] == "n/a"
    assert stages["CREATE"]["status"] == "legacy"
    assert stages["CREATE"]["detail"] == "独立草稿（非正式 Create）"

    executed = {step["id"]: step for step in state["legacy"]["executed_steps"]}
    assert set(executed) == {
        "THEME_PARSE", "RETRIEVAL", "ALIGNMENT", "SKILL_SELECT", "DRAFT",
    }
    assert executed["RETRIEVAL"]["detail"] == "用户 1 条 / 本地 2 条"
    assert executed["DRAFT"]["status"] == "ok"


class _StubModel:
    """Local test double: returns a minimal valid post JSON."""

    def invoke(self, messages):
        class _R:
            content = json.dumps(
                {"5w": {"what": "苏绣"}, "post": "一针一线里的江南。", "hashtags": ["#SuXiu"]},
                ensure_ascii=False,
            )

        return _R()


def test_end_to_end_legacy_generation_is_labelled_and_not_gated(monkeypatch):
    monkeypatch.setattr(gen, "get_text_generation_model", lambda: _StubModel())

    result = gen.run_story_post_generation(theme="苏绣", genre="post")

    assert result.get("error") is None
    assert result["post"].strip()
    assert result["generation_mode"] == "legacy_independent_draft"
    assert result["legacy"]["formal_gates_executed"] is False
    assert all(gate["status"] != "ok" for gate in result["gates"])
    assert result["gates"][0]["status"] == "n/a"
    assert _states(result)["PLAN"]["status"] == "n/a"
    # The legacy capability itself is preserved: a draft exists.
    assert _states(result)["CREATE"]["status"] == "legacy"


def test_tool_entry_point_exposes_legacy_state(monkeypatch):
    monkeypatch.setattr(gen, "get_text_generation_model", lambda: _StubModel())

    payload = json.loads(gen.generate_china_story_post.invoke({"theme": "苏绣"}))
    # ``_evidence_pack`` is internal and stripped by the tool wrapper.
    assert "_evidence_pack" not in payload
    assert payload["generation_mode"] == "legacy_independent_draft"
    assert all(gate["status"] != "ok" for gate in payload["gates"])


def test_reply_tool_does_not_claim_formal_gates():
    """The reply tool feeds the same legacy rail; it must not show green gates."""
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[1] / "tools" / "intl_comm_reply.py"
    ).read_text(encoding="utf-8")

    assert '"id": "A", "label": "Task Confirmation", "status": "n/a"' in src
    assert '"id": "C", "label": "Final Approval", "status": "n/a"' in src
    assert '"status": "ok", "detail": "reply task confirmed"' not in src
    assert "legacy_reply_draft" in src
