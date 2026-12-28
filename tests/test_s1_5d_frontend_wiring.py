"""S1-5D formal workbench front/back wiring contract checks (offline only).

Covers the trigger-only Create seam, Rubric v2.1 six-dimension display,
read-before-run evaluation, Fact Lock / evidence views, formal revision
binding and read-only canonical Store endpoints. No real model or network.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from api import main as api_main

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "frontend"


def read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_story_api_wires_formal_create_and_read_endpoints():
    js = read("js/workbench/story-api.js")
    assert '"/create", {}, 900000' in js       # trigger-only empty body, long real-model timeout
    assert "createContent: function" in js
    assert "runEvaluation: function" in js
    assert "listEvaluations: function" in js
    assert "getEvaluation: function" in js
    assert "getFactLock: function" in js
    assert "runRevision: function" in js
    assert "listContentVersions: function" in js
    assert "getContentVersion: function" in js
    assert "getEvidencePack: function" in js
    assert "getHumanReview: function" in js
    assert "evidence_status" not in js
    assert "/api/workflow" not in js


def test_generation_adapter_is_trigger_only_in_live():
    js = read("js/workbench/generation-adapter.js")
    assert 'endpoint: "/api/story-tasks/{task_id}/create"' in js
    assert "storyApi.createContent(payload.task_id)" in js
    # No client-supplied plan, gate, evidence pack, draft or version ID.
    assert "gate_a_passed" not in js
    assert "expected_plan_revision" not in js
    assert "claim_ids: data.claim_ids" in js
    assert "master_content_version_id" in js


def test_evaluation_adapter_uses_rubric_v21_and_reads_before_running():
    js = read("js/workbench/evaluation-adapter.js")
    for dim in [
        "cross_cultural_comprehensibility",
        "cultural_expression_quality",
        "audience_fit",
        "narrative_engagement_potential",
        "genre_platform_fit",
        "naturalness_non_sloganeering",
    ]:
        assert '"' + dim + '"' in js
    assert "listEvaluations(versionId, taskId)" in js
    assert "runEvaluation(body)" in js
    assert "getFactLock(" in js
    assert "getEvidencePack(" in js
    assert "reused = true" in js
    assert '"D1"' not in js and '"D6"' not in js


def test_workbench_renders_real_results_and_keeps_live_readonly():
    js = read("js/workbench/workbench.js")
    html = read("workbench.html")
    assert "id=\"btnRoleMaster\"" in html
    assert "id=\"btnRoleTarget\"" in html
    assert "id=\"factLockBox\"" in html
    assert "id=\"btnRunRevision\"" in html
    assert "id=\"versionHistory\"" in html
    assert "id=\"part2Status\"" in html
    assert "editor.readOnly = true" in js
    assert "content_version_id: part.content_version_id" in js
    assert "expected_content_sha256: expectedSha256" in js
    assert "max_iterations: 1" in js
    # Hardcoded Suzhou tags may only exist in the demo preview branch.
    assert 'const tags = APP.mode === "demo" ? "#SuzhouEmbroidery #Craft" : "";' in js
    # Gate C stays fail-closed; no client-side ACCEPT fabrication.
    assert "approveBtn.disabled = true" in js
    assert "LIVE 保持 Gate C 阻断" in js


def test_readonly_canonical_endpoints_fail_closed():
    client = TestClient(api_main.app)
    assert client.get("/api/content-versions").status_code == 400
    assert client.get("/api/evaluations").status_code == 400
    assert client.get("/api/content-versions/does-not-exist").status_code == 404
    assert client.get("/api/evidence-packs/does-not-exist").status_code == 404
    assert client.get("/api/fact-locks/v/e").status_code in (404, 409)
    assert client.get("/api/human-reviews/t/v/e").status_code == 404
