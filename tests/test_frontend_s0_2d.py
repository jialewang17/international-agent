"""S0-2D — frontend truthfulness and prototype delivery contract.

Covers the parts of this batch that are user-visible rather than behavioural:

* the legacy page no longer calls Gate C approval or claims an approval;
* the legacy pipeline shows ``n/a`` / ``legacy`` instead of green gates;
* the workbench explains LIVE / DEMO / NOT_CONNECTED and marks Create as
  not connected;
* the mid-term user prototype is served from the repo, labelled as a
  prototype, and carries no external analytics call.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from api import main as api_main

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def read(rel: str) -> str:
    return (FRONTEND / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# legacy page: no client-side Gate C, explicit legacy labels
# ---------------------------------------------------------------------------

def test_legacy_page_never_claims_gate_c_approval():
    js = read("js/app.js")
    html = read("index.html")

    # The old finalize button used to POST /api/posts/approve with only
    # {post, approved:true}; Gate C now requires a persisted review binding,
    # so the call is gone and the action is local-only.
    assert 'api("/api/posts/approve"' not in js
    assert "已人工批准 · Gate C" not in js
    assert "标记为本地定稿" in js
    assert "不写入正式审核状态" in js

    assert "已人工批准 · Gate C" not in html
    assert "独立草稿 · 正式批准需在六阶段工作台完成" in html


def test_legacy_pipeline_uses_not_run_and_legacy_statuses():
    js = read("js/app.js")

    # Fallback (used when a response has no server state) must not invent gates.
    assert 'status: "n/a", detail: "独立生成不执行正式 Gate A"' in js
    assert 'status: "n/a", detail: "独立生成不执行 Gate C"' in js
    # The actual executed steps are rendered separately.
    assert "renderLegacyRun" in js
    assert "本次实际执行（独立草稿）" in js
    assert "LEGACY · 不执行正式 Gate" in js
    # Regression: the step kind used to be emitted as class "stage", which
    # collided with the page-layout `.stage` rule and stretched every chip to
    # 100vh. The kind class is now namespaced.
    assert 's.kind || "stage"' not in js
    assert 's.kind === "gate" ? "pipe-gate" : "pipe-stage"' in js


# ---------------------------------------------------------------------------
# workbench: capability legend + Create not connected
# ---------------------------------------------------------------------------

def test_workbench_states_capability_vocabulary():
    html = read("workbench.html")

    assert 'class="wb-envbar"' in html
    for label in ("LIVE", "DEMO", "NOT_CONNECTED"):
        assert label in html
    assert "阶段与门禁状态以服务器返回为准" in html

    # S1-5D: LIVE Create is wired to the trigger-only formal endpoint; the
    # banner now states the capability boundary without claiming unwired.
    assert 'id="createNotConnected"' in html
    assert "正式生成能力说明" in html
    assert "绝不用独立草稿或演示数据替代" in html
    assert "Part 2 仍为 NOT_CONNECTED" in html


def test_workbench_maps_backend_errors_without_inventing_state():
    utils = read("js/workbench/utils.js")

    assert "function errorGuidance" in utils
    assert "TASK_NOT_FOUND" in utils
    assert "GENERATION_NOT_WIRED" in utils
    assert "GATE_NOT_READY" in utils
    assert "MODEL_UNAVAILABLE" in utils
    assert "MODEL_CALL_FAILED" in utils
    assert "你的输入仍保留在页面上" in utils


# ---------------------------------------------------------------------------
# prototype delivery
# ---------------------------------------------------------------------------

def test_prototype_route_serves_the_labelled_page():
    client = TestClient(api_main.app)

    resp = client.get("/prototype")
    assert resp.status_code == 200
    text = resp.text
    assert "交互演示原型" in text
    assert "非实时后端生成" in text
    # No external analytics beacon and no backend calls in the static page.
    assert "cloudflareinsights" not in text
    assert "fetch(" not in text

    static = client.get("/static/prototype/user-story-demo.html")
    assert static.status_code == 200
    assert "交互演示原型" in static.text


def test_prototype_provenance_is_recorded():
    note = read("prototype/README.md")

    assert "c19cfbb85ca30414abdc1fb89a95edd85098188325b7f925c42cacace1916e4b" in note
    assert "f4da037359b06f5687489aa887117352c6b12cc0e891f145265ce18a3964e845" in note
    assert "Cloudflare" in note
    assert "不调用后端" in note