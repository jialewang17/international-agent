"""Offline integration tests using the existing tea fixtures and in-process API."""
import test_formal_revision as tr


def test_formal_http_rejects_even_linked_social_tag_before_judges(monkeypatch):
    env = tr.build_replay_env()
    payload = tr._payload(tr.VALID_REVISED_CONTENT, hashtags=["#Tea"])
    payload["post"] += "\n\n#Tea"
    payload["evidence_map"].append(dict(
        claim_id="C4", claim_text="#Tea", claim_type="fact",
        evidence_ids=["ev_s13b_tea_unesco"],
    ))
    gen = tr.SequenceGenerator([payload])
    semantic = tr.MockSemanticJudge(verdict="SUPPORTED")
    content = tr.MockContentJudge()
    client, results, records = tr._patch_revision_api(monkeypatch, env, gen, semantic, content)
    response = client.post("/api/revisions/run", json={
        "content_version_id": env["target"].content_version_id,
        "evaluation_id": env["evaluation_id"], "task_id": env["task_id"],
        "expected_content_sha256": env["fixture"]["content_sha256"], "max_iterations": 1,
    })
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "OUTPUT_INVALID"
    assert "social hashtags" in detail["reason"]
    assert detail["revision_record"]["stage"] == "generation"
    assert detail["revision_record"]["publishable"] is False
    assert gen.calls == 1 and semantic.calls == content.calls == 0
    assert len(env["versions"].get_history(env["task_id"])) == 2
    assert len(results) == 1
    assert records.get(detail["revision_id"])["status"] == "REVISION_FAILED"
