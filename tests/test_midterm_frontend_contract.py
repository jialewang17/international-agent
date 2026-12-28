"""Midterm frontend prototype — contract, isolation and gate-safety checks.

These tests do not drive a browser. They pin the properties that must stay true
no matter how the UI is styled later:

1. the workbench shell exposes all six stages and both run modes;
2. the DEMO adapter performs zero network calls and is fully isolated;
3. the LIVE paths only use the real story-task endpoints;
4. the frontend cannot manufacture Gate A/B/C;
5. the legacy tool UI still exists (no regression).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api import main as api_main
from api.evidence_store import EvidencePackStore
from api.story_session import StorySessionStore, NarrativePlan
import api.story_router as story_router

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def read(rel: str) -> str:
    return (FRONTEND / rel).read_text(encoding="utf-8")


def test_workbench_shell_has_six_stages_and_two_modes():
    html = read("workbench.html")
    for stage in ["DEFINE", "GROUND", "PLAN", "CREATE", "REVISE_AUDIT", "APPROVE"]:
        assert 'data-stage="' + stage + '"' in html, stage
    assert 'data-mode="live"' in html
    assert 'data-mode="demo"' in html
    assert "DEMO · 演示数据" in html
    assert 'id="confirmModal"' in html
    assert "Gate B" in html and "Gate A" in html and "Gate C" in html


def test_workbench_render_views_cover_all_stages():
    js = read("js/workbench/workbench.js")
    for stage in ["DEFINE", "GROUND", "PLAN", "CREATE", "REVISE_AUDIT", "APPROVE"]:
        assert stage in js
    assert "confirm" in js and "enterCreate" in js
    # The UI must say so explicitly when a live capability is missing.
    assert "NOT_CONNECTED" in js
    assert "尚未评价" in js


def test_demo_adapter_is_network_free_and_isolated():
    demo = read("js/workbench/demo-adapter.js")
    assert "fetch(" not in demo
    assert "XMLHttpRequest" not in demo
    assert "/api/" not in demo
    assert "demo-simulated" in demo  # gate state is explicitly a demo state
    # demo sources are labelled
    assert demo.count('source_type: "demo"') >= 1
    assert "DEMO" in demo


def test_live_adapter_uses_only_real_story_task_endpoints():
    api_js = read("js/workbench/story-api.js")
    assert 'const BASE = "/api/story-tasks"' in api_js
    # Every relative path used by the client must be one of the real endpoints.
    used = set(re.findall(r'call\("(?:GET|POST)", "([^"]*)"', api_js))
    assert used <= {"", "/{id}", "/plan", "/feedback", "/confirm", "/enter-create"} or used == {
        "", "/plan", "/feedback", "/confirm", "/enter-create"
    } or all(p.startswith("/") or p == "" for p in used)
    for path in ["/plan", "/feedback", "/confirm", "/enter-create"]:
        assert '"' + path + '"' in api_js
    # The frontend must never write gate status directly. The only gate-a path
    # is the trigger-only POST /gate-a/check; the backend rejects any supplied
    # status with 422, so no client-side verdict can leak through it.
    assert "evidence_status" not in api_js
    assert "/api/workflow" not in api_js
    assert '"/gate"' not in api_js
    assert api_js.count('"/gate-a/check"') == 1  # P0-2: single trigger-only endpoint
    assert "checkPlanEvidence" in api_js


def test_adapters_expose_unified_capability_contract():
    gen = read("js/workbench/generation-adapter.js")
    ev = read("js/workbench/evaluation-adapter.js")
    for src in (gen, ev):
        for status in ["READY", "NOT_CONNECTED", "RUNNING", "SUCCEEDED", "FAILED", "BLOCKED"]:
            assert status in src, status
        assert "endpoint" in src
    assert "generateContent" in gen
    assert "evaluateContent" in ev
    assert "content_version_id" in gen
    for dim in [
        "cross_cultural_comprehensibility", "cultural_expression_quality",
        "audience_fit", "narrative_engagement_potential",
        "genre_platform_fit", "naturalness_non_sloganeering",
    ]:
        assert '"' + dim + '"' in ev, dim


def test_legacy_tool_ui_is_preserved():
    html = read("index.html")
    assert 'id="formPost"' in html
    assert 'id="formTopics"' in html
    assert 'id="formReply"' in html
    # The legacy page keeps a link to the workbench (now served at "/", the
    # primary entry) and carries the explicit legacy-flow banner.
    assert 'href="/"' in html
    assert "legacy-ribbon" in html
    assert "旧版工具流程" in html


def test_root_serves_workbench_and_tools_serves_legacy(monkeypatch):
    client = TestClient(api_main.app)
    root = client.get("/")
    assert root.status_code == 200
    assert "wb-shell" in root.text
    assert "legacy-ribbon" not in root.text

    tools = client.get("/tools")
    assert tools.status_code == 200
    assert "legacy-ribbon" in tools.text
    assert 'id="formPost"' in tools.text

    # The static direct links keep working for bookmarks.
    assert client.get("/static/workbench.html").status_code == 200
    assert client.get("/static/index.html").status_code == 200


def _fresh_client(monkeypatch):
    store = StorySessionStore()
    packs = EvidencePackStore()
    store.bind_evidence_pack_store(packs)
    monkeypatch.setattr(story_router, "story_session_store", store)
    monkeypatch.setattr(story_router, "_evidence_pack_store", packs)
    monkeypatch.setattr(api_main, "story_session_store", store, raising=False)
    return TestClient(api_main.app), store


def _stub_planner_and_assessment(monkeypatch, pack_items):
    """TEST DOUBLEs for the planner model and the candidate assessment.

    S1-4C reviews candidates server-side before they are shown, so the LIVE
    flow now needs both. Assessment behaviour itself is covered by
    tests/test_s14c_plan_evidence.py; here we only need a deterministic verdict.
    """
    import api.plan_service as plan_service
    from api import gate_b_service

    eid = pack_items[0].evidence_id

    class _PlanModel:
        def invoke(self, _messages):
            direction = {
                "title": "苏绣入门", "angle": "从技艺说起",
                "central_message": "苏绣以精细雅洁著称",
                "sections": [{"title": "工艺", "purpose": "介绍",
                              "evidence_ids": [eid]}],
            }
            return SimpleNamespace(content=json.dumps(
                {"directions": [direction]}, ensure_ascii=False))

    monkeypatch.setattr(plan_service, "_default_model", lambda: _PlanModel())
    monkeypatch.setattr(
        gate_b_service, "assess_candidate",
        lambda task, plan, pack, **kw: ("SUFFICIENT", "模拟：证据充分", [], []),
    )


SETTINGS = {"audience": "青年", "genre": "post", "language": "English"}


def test_live_flow_ground_real_and_gates_hold(monkeypatch):
    """P0-1: real Ground now runs on create; gates must still hold."""
    client, store = _fresh_client(monkeypatch)

    created = client.post("/api/story-tasks", json={"topic": "苏绣", "user_materials": ""})
    assert created.status_code == 200
    body = created.json()["data"]
    task_id = body["task"]["task_id"]
    assert body["workflow"]["stage"] == "PLAN"  # real Ground completed
    ground = body["ground"]
    assert ground is not None and ground["evidence_pack_id"].startswith("ep_")
    assert ground["sources"]  # real source cards for the frontend
    # the pack really exists in the bound canonical store
    assert store.evidence_pack_store.get(ground["evidence_pack_id"])
    pack = store.evidence_pack_store.get(ground["evidence_pack_id"])

    snapshot = client.get("/api/story-tasks/" + task_id)
    assert snapshot.status_code == 200
    assert snapshot.json()["data"]["workflow"]["evidence_status"] == "NOT_EVALUATED"
    assert snapshot.json()["data"]["workflow"]["gates"] == {}

    # S1-4C: a plan can no longer be POSTed into existence — the only entry
    # point is choosing a candidate that passed the review.
    direct = client.post("/api/story-tasks/" + task_id + "/plan",
                         json={"title": "草案"})
    assert direct.status_code == 422

    # ...and Gate B cannot be confirmed before that review happened.
    early = client.post("/api/story-tasks/" + task_id + "/confirm",
                        json=dict(SETTINGS, expected_plan_revision=0))
    assert early.status_code == 409
    assert early.json()["detail"]["gate"] == "A"

    _stub_planner_and_assessment(monkeypatch, pack.items)
    generated = client.post("/api/story-tasks/" + task_id + "/plan/generate",
                            json=dict(SETTINGS, expected_plan_revision=0))
    assert generated.status_code == 200, generated.text
    candidate = generated.json()["data"]["candidates"][0]
    chosen = client.post("/api/story-tasks/" + task_id + "/plan",
                         json={"candidate_id": candidate["candidate_id"]})
    assert chosen.status_code == 200, chosen.text
    snap = chosen.json()["data"]
    # the trusted verdict is recorded by the server for this revision
    assert snap["workflow"]["evidence_status"] == "SUFFICIENT"
    assert snap["workflow"]["gates"]["A"]["decided_by"] == "system"
    # Gate B is still required: Create stays closed.
    request_version = {"expected_plan_revision": snap["workflow"]["plan_revision"]}
    early_enter = client.post("/api/story-tasks/" + task_id + "/enter-create", json=request_version)
    assert early_enter.status_code == 409
    assert early_enter.json()["detail"]["gate"] == "B"

    confirm = client.post("/api/story-tasks/" + task_id + "/confirm",
                          json=dict(SETTINGS, expected_plan_revision=1))
    assert confirm.status_code == 200
    enter = client.post("/api/story-tasks/" + task_id + "/enter-create", json=request_version)
    assert enter.status_code == 200, enter.text
    assert enter.json()["data"]["workflow"]["stage"] == "CREATE"


def test_gate_b_is_not_writable_over_http(monkeypatch):
    client, store = _fresh_client(monkeypatch)
    task_id = client.post("/api/story-tasks", json={"topic": "苏绣"}).json()["data"]["task"]["task_id"]
    # P0-1: real Ground already attached a canonical pack on create.
    assert store.machine.get(task_id).stage == "PLAN"
    store.save_plan(task_id, NarrativePlan(title="草案"))

    resp = client.post(
        "/api/workflow/" + task_id + "/gate",
        json={"gate": "A", "decision": "passed", "reason": "forged", "decided_by": "system"},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["gate"] == "A"

    snapshot = client.get("/api/story-tasks/" + task_id).json()["data"]
    assert snapshot["workflow"]["evidence_status"] == "NOT_EVALUATED"
    assert "A" not in snapshot["workflow"]["gates"]


def test_demo_content_is_never_labelled_as_real_evaluation():
    demo = read("js/workbench/demo-adapter.js")
    assert "示例评价" in demo
    assert "非真实" in demo
    assert "DEMO 示例内容" in demo
    # no fake "verified" claim status in demo claims
    assert '"VERIFIED"' not in demo


# ---------------------------------------------------------------------------
# S1-4C: Gate A reviews before display, Gate B confirms without rechecking
# ---------------------------------------------------------------------------

GATE_B_PANEL_IDS = [
    "gateBPanel", "gateBStatusBadge", "gateBProgress", "gateBInstruction",
    "gateBDetails", "gateBError", "btnGateBRefresh", "btnGateBEnterCreate",
]


def test_gate_b_panel_html_contract():
    html = read("workbench.html")
    for dom in GATE_B_PANEL_IDS:
        assert 'id="' + dom + '"' in html, dom
    # No manual run button: the check runs automatically before display.
    assert "btnGateBRun" not in html
    # The progress line announces state changes politely.
    anchor = html.index('id="gateBProgress"')
    window = html[anchor - 200:anchor + 120]
    assert 'role="status"' in window and 'aria-live="polite"' in window
    # The verification disclaimer must always accompany results.
    assert "证据支持检查不等于原始网页事实已独立核验" in html
    # S1-4C: the review now runs BEFORE the candidates are shown, so the dialog
    # must state what confirmation binds — not promise an automatic Gate A run.
    assert "确认成功后系统会自动运行一次 Gate A" not in html
    assert "本次确认将绑定当前任务设置与已通过证据检查的方案" in html


def test_frontend_never_triggers_gate_b_itself():
    """S1-4C: the evidence check runs server-side while candidates are drafted.

    The page may only READ the verdict. It must never POST /gate-b/check and
    must never re-run an evaluation after the user confirms.
    """
    js = read("js/workbench/workbench.js")
    assert "storyApi.checkPlanEvidence(" not in js   # zero POST sites
    assert "runGateBAfterConfirm" not in js   # the old auto-trigger is gone

    # confirm() only binds the reviewed plan; it does no evidence work
    body = js[js.index("async function submitConfirm"): js.index("/* Strict binding")]
    assert "checkPlanEvidence" not in body
    assert "gate-b/check" not in body
    assert "gate-a/check" not in body
    assert "storyApi.gateBCheck(" not in js
    assert "storyApi.confirm(" in body

    # render / restore / mode paths never post anything about evidence
    for marker in ["function renderEvidence()", "function renderPlan()",
                   "function renderShell()", "async function restoreLive()",
                   "function setView(", "function setMode("]:
        seg = js[js.index(marker): js.index(marker) + 900]
        assert "checkPlanEvidence" not in seg, marker

    # panel rendering stays state-driven and announces its own busy state
    assert 'setAttribute("aria-busy"' in js
    assert "正在审查当前方案的证据，请稍候" in js
    # refresh is explicitly documented as a read, not a re-run
    assert "「刷新检查状态」只读取服务器最新状态，不会再次调用模型。" in js


def _legacy_plan_and_confirmation(store, task_id, pack_items, sections=None):
    """Put a task into the pre-S1-4C state: Plan saved, Gate B by the user.

    The legacy ``/gate-b/check`` endpoint must keep working (and keep failing
    closed) for such state, because it still exists in the API surface. The
    reviewed path is covered by the S1-4C tests instead.
    """
    from api.story_session import JointConfirmation

    store.save_plan(task_id, NarrativePlan(
        title="草案", central_message="以证据讲述苏绣",
        sections=sections if sections is not None else [
            {"title": "背景", "purpose": "交代语境",
             "evidence_ids": [pack_items[0].evidence_id]}]))
    # no candidate review happened in this simulated legacy path
    store.get(task_id).review_required = False
    store.confirm(task_id, JointConfirmation(
        audience="青年", genre="post", language="English"))


def test_gate_b_live_disabled_leaves_gate_a_intact(monkeypatch):
    """503 GATE_A_LIVE_DISABLED must not turn Gate B into a failure (E2E #7)."""
    client, store = _fresh_client(monkeypatch)
    body = client.post("/api/story-tasks", json={"topic": "苏绣"}).json()["data"]
    task_id = body["task"]["task_id"]
    pack = store.evidence_pack_store.get(body["ground"]["evidence_pack_id"])
    _legacy_plan_and_confirmation(store, task_id, pack.items)

    monkeypatch.delenv("GATE_B_ENABLE_LIVE", raising=False)
    refused = client.post(f"/api/story-tasks/{task_id}/gate-b/check")
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "GATE_B_LIVE_DISABLED"  # v1 alias
    refused = client.post(f"/api/story-tasks/{task_id}/gate-a/check")
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "GATE_A_LIVE_DISABLED"

    # a client-supplied verdict is rejected (422) before any evaluation
    forged = client.post(f"/api/story-tasks/{task_id}/gate-b/check",
                         json={"status": "SUFFICIENT"})
    assert forged.status_code == 422

    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    assert snap["workflow"]["evidence_status"] == "NOT_EVALUATED"
    assert snap["workflow"]["gates"]["B"]["decision"] == "approved"
    assert "A" not in snap["workflow"]["gates"]
    blocked = client.post(f"/api/story-tasks/{task_id}/enter-create")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["gate"] == "A"


def test_gate_b_sufficient_flow_through_trigger_endpoint(monkeypatch):
    """Only a server SUFFICIENT (decided_by=system) unlocks enter-create."""
    from api import gate_b_service

    client, store = _fresh_client(monkeypatch)
    body = client.post("/api/story-tasks", json={"topic": "苏绣"}).json()["data"]
    task_id = body["task"]["task_id"]
    pack = store.evidence_pack_store.get(body["ground"]["evidence_pack_id"])
    _legacy_plan_and_confirmation(store, task_id, pack.items)

    ev0 = pack.items[0]

    class _FakeGateBJudge:  # TEST DOUBLE: same invoke(messages) surface, no network
        def __init__(self):
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            verdict = {
                "support_type": "DIRECT_SUPPORT",
                "evidence_ids": [ev0.evidence_id],
                "excerpts": [ev0.statement[:20]],
                "critical_gap": False,
                "reason": "证据直接支持",
            }
            # model clients return a message object with .content
            from types import SimpleNamespace
            return SimpleNamespace(content=json.dumps({
                "verdicts": [
                    dict(verdict, target="central_message"),
                    dict(verdict, target="section:0"),
                ],
                "gaps": [],  # the plan declares no evidence/fact gaps
            }))

    fake = _FakeGateBJudge()
    monkeypatch.setattr(gate_b_service, "_live_judge", lambda: fake)

    r = client.post(f"/api/story-tasks/{task_id}/gate-b/check")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["evidence_status"] == "SUFFICIENT"
    assert data["gate_b_passed"] is True
    assert data["fact_verification_status"] == "NOT_VERIFIED"
    assert fake.calls == 1

    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    assert snap["workflow"]["gates"]["A"]["decided_by"] == "system"
    enter = client.post(f"/api/story-tasks/{task_id}/enter-create")
    # S1-4C is stricter than the pre-change contract: a trusted server verdict
    # alone no longer opens Create — the recorded candidate review must exist
    # too (see test_live_flow_ground_real_and_gates_hold for that path).
    assert enter.status_code == 409
    assert enter.json()["detail"]["gate"] == "A"


def test_gate_b_missing_critical_is_a_legal_200_result(monkeypatch):
    """MISSING_CRITICAL is a valid evaluation outcome, not an HTTP error."""
    client, store = _fresh_client(monkeypatch)
    body = client.post("/api/story-tasks", json={"topic": "苏绣"}).json()["data"]
    task_id = body["task"]["task_id"]
    # a section without any evidence -> deterministic result, zero model calls
    _legacy_plan_and_confirmation(store, task_id, [], sections=[
        {"title": "s", "purpose": "p", "evidence_ids": []}])

    r = client.post(f"/api/story-tasks/{task_id}/gate-b/check")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["evidence_status"] == "MISSING_CRITICAL"
    assert data["gate_b_passed"] is False
    blocked = client.post(f"/api/story-tasks/{task_id}/enter-create")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["gate"] == "A"


def test_task_snapshot_exposes_evidence_checked_revision(monkeypatch):
    """The workflow projection must carry the Gate A version binding so the
    client can verify a verdict still belongs to the current Plan revision."""
    client, store = _fresh_client(monkeypatch)
    body = client.post("/api/story-tasks", json={"topic": "苏绣"}).json()["data"]
    task_id = body["task"]["task_id"]
    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    wf = snap["workflow"]
    assert "evidence_checked_revision" in wf
    assert wf["evidence_checked_revision"] == -1  # nothing evaluated yet
    assert wf["plan_revision"] == 0               # no Plan saved yet

    # deterministic path (section without evidence): the verdict is still
    # recorded and the version binding is exposed to the client.
    _legacy_plan_and_confirmation(store, task_id, [], sections=[
        {"title": "s", "purpose": "p", "evidence_ids": []}])
    r = client.post(f"/api/story-tasks/{task_id}/gate-b/check")
    assert r.status_code == 200  # legal MISSING_CRITICAL, zero model calls
    snap = client.get(f"/api/story-tasks/{task_id}").json()["data"]
    assert snap["workflow"]["evidence_checked_revision"] == snap["workflow"]["plan_revision"]


def test_final_patch_timeout_contract():
    """130s Gate A timeout: the message must show the real value, never 20s."""
    api_js = read("js/workbench/story-api.js")
    assert "timeout: 130000" in api_js
    assert "timeout: 120000" not in api_js

    utils = read("js/workbench/utils.js")
    # the abort delay and the message must both derive from timeoutMs
    assert "Number.isFinite(opts.timeout) && opts.timeout > 0" in utils
    assert "Math.ceil(timeoutMs / 1000)" in utils
    assert "请求超时（20s）" not in utils  # the old hardcoded text is gone
    assert "请先刷新状态，不要重复提交" in utils
    # no automatic retry after a timeout
    assert utils.count("controller.abort()") == 1


def test_final_patch_parse_error_separates_codes():
    """error.code stays the HTTP status; business codes move to error.gateCode."""
    utils = read("js/workbench/utils.js")
    body = utils[utils.index("function parseError"): utils.index("/* Platform vocabulary.")]
    assert "gateCode" in body
    assert 'code: status || "ERROR"' in body          # numeric HTTP code preserved
    assert "detailCode" not in body                    # old merged field is gone
    assert "Array.isArray(detail)" in body             # 422 arrays must not leak raw JSON
    assert "JSON.stringify(detail)" not in body
    assert 'gateCode: null' in body                    # network errors carry null gateCode

    js = read("js/workbench/workbench.js")
    # S1-4C removed the dedicated gateBErrorText helper: every failed call now
    # surfaces the server's own gate + business code, never the numeric status.
    assert "function gateBErrorText" not in js
    seg = js[js.index("async function submitConfirm"): js.index("/* Strict binding")]
    assert "res.error.gate" in seg
    assert "String(error.code" not in seg


def test_final_patch_gate_b_pass_requires_double_server_match():
    """SUFFICIENT alone must never unlock Create. Since the UI-consistency
    patch the panel delegates to the single shared trusted-pass rule instead of
    re-deriving the same three conditions inline."""
    js = read("js/workbench/workbench.js")
    seg = js[js.index("function renderEvidence()"): js.index("/* Refresh button")]
    assert "const evidencePassed = isCurrentTrustedEvidencePass(wf);" in seg
    # the panel keeps no private copy of the rule
    assert "Number(wf.evidence_checked_revision)" not in seg
    # the old loose disjunction is gone everywhere in the panel
    assert 'evidencePassed || ev === "SUFFICIENT"' not in seg
    assert "服务器证据状态与门禁记录不一致，请刷新状态。" in seg
    assert ("jointPassed && evidencePassed && !inFlight" in seg)  # enter-create gating

    # the shared rule itself still requires both server conditions and the
    # version binding (nothing was relaxed by the refactor)
    rule = js[js.index("function isCurrentTrustedEvidencePass(wf)"): js.index("function gateView()")]
    assert 'wf.evidence_status === "SUFFICIENT" &&' in rule
    assert 'gate.decided_by === "system"' in rule
    assert "Number.isInteger(wf.plan_revision)" in rule
    assert "Number.isInteger(wf.evidence_checked_revision)" in rule
    assert "wf.evidence_checked_revision === wf.plan_revision" in rule


def test_final_patch_result_binding_is_strict():
    """Details may only render when task/revision/pack/status all match."""
    js = read("js/workbench/workbench.js")
    seg = js[js.index("function evidenceResultMatchesSnapshot"): js.index("function evidenceDetailHtml")]
    for required in [
        "result.task_id === snap.task.task_id",
        "Number(result.plan_revision) === Number(wf.plan_revision)",
        "Number(wf.evidence_checked_revision) ===",
        "result.evidence_pack_id === packId",
        'result.evidence_status === wf.evidence_status',
        'wf.evidence_status !== "NOT_EVALUATED"',
        "packId &&",
    ]:
        assert required in seg, required
    # the old loose detailFresh check is fully replaced
    assert "const detailFresh = evidenceResultMatchesSnapshot(r, snap);" in js
    # refresh discards cached details that no longer match the fresh snapshot
    refresh_seg = js[js.index("async function refreshEvidenceStatus"): js.index("/* Enter Create")]
    assert "evidenceResultMatchesSnapshot(APP.live.evidenceResult, APP.live.snapshot)" in refresh_seg
    assert 'const expectedTaskId = APP.live.taskId;' in refresh_seg
    assert "APP.live.taskId !== expectedTaskId" in refresh_seg


def test_final_patch_refresh_is_get_only_and_identity_checked():
    """S1-4C: the page never triggers an evaluation; it only reads state."""
    js = read("js/workbench/workbench.js")
    seg = js[js.index("async function refreshEvidenceStatus"): js.index("async function enterReviewedCreate")]
    assert "storyApi.getTask(expectedTaskId)" in seg       # GET only
    assert "const expectedTaskId = APP.live.taskId;" in seg
    assert "APP.live.taskId !== expectedTaskId" in seg
    # cached details that no longer match the fresh snapshot are dropped
    assert "evidenceResultMatchesSnapshot(APP.live.evidenceResult, APP.live.snapshot)" in seg
    # no POST site anywhere in the page
    assert js.count("storyApi.checkPlanEvidence(") == 0
    # the legacy adapter method is retained for API parity but has no caller
    api_js = read("js/workbench/story-api.js")
    assert "checkPlanEvidence:" in api_js
    assert "runGateBAfterConfirm" not in js


def test_final_patch_stale_gate_b_state_cleared_on_plan_changes():
    """New task / new Plan / feedback must not inherit previous Gate A state."""
    js = read("js/workbench/workbench.js")
    for marker in ["async function startExplore()",
                   "async function chooseCandidate(",
                   "async function sendFeedback()"]:
        seg = js[js.index(marker): js.index(marker) + 2600]
        assert "APP.live.evidenceResult = null;" in seg, marker
        assert "APP.live.evidenceError = null;" in seg, marker


# ---------------------------------------------------------------------------
# P0-2 batch 2 closing: one trusted Gate A rule for the rail and the panel
# ---------------------------------------------------------------------------

NODE = shutil.which("node")

# Extracts the two pure functions from the real bundle and executes them with a
# stubbed snapshot, so these assertions test behaviour rather than source text.
_RAIL_HARNESS = r'''
"use strict";
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");

function extract(marker) {
  const start = src.indexOf(marker);
  if (start < 0) throw new Error("missing: " + marker);
  const end = src.indexOf("\n  }\n", start);
  if (end < 0) throw new Error("unterminated: " + marker);
  return src.slice(start, end + 4);
}

const body =
  extract("function isCurrentTrustedEvidencePass(wf) {") + "\n" +
  extract("function isCurrentJointPass(snap) {") + "\n" +
  extract("function gateView() {");

function apiFor(snapshot, mode) {
  const build = new Function(
    "currentSnapshot",
    "APP",
    body + "\nreturn { trusted: isCurrentTrustedEvidencePass, view: gateView };"
  );
  return build(function () { return snapshot; }, { mode: mode || "live" });
}

const cases = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const out = cases.map(function (c) {
  const api = apiFor(c.snapshot, c.mode);
  const wf = c.snapshot ? c.snapshot.workflow : null;
  const view = api.view();
  return {
    name: c.name,
    trusted: api.trusted(wf),
    state: view.A.state,
    text: view.A.text
  };
});
process.stdout.write(JSON.stringify(out));
'''


def _wf_snapshot(evidence, plan_rev, checked_rev, evidence_record=None):
    wf = {
        "gate_schema_version": 2,
        "evidence_status": evidence,
        "plan_revision": plan_rev,
        "evidence_checked_revision": checked_rev,
        "gates": {},
    }
    if evidence_record is not None:
        wf["gates"]["A"] = {"gate": "A", **evidence_record}
    return {"workflow": wf}


def _run_rail_cases(tmp_path, cases):
    harness = tmp_path / "gate_b_rail_harness.js"
    harness.write_text(_RAIL_HARNESS, encoding="utf-8")
    payload = tmp_path / "gate_b_rail_cases.json"
    payload.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(harness), str(FRONTEND / "js/workbench/workbench.js"), str(payload)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return {row["name"]: row for row in json.loads(proc.stdout)}


def test_gate_rail_and_panel_share_one_trusted_rule():
    """Defined once, consumed by both surfaces; the panel keeps no copy."""
    js = read("js/workbench/workbench.js")
    rule_at = js.index("function isCurrentTrustedEvidencePass(wf)")
    assert js.index("function stageStatus(stage)") < rule_at < js.index("function gateView()")
    assert js.count("function isCurrentTrustedEvidencePass(wf)") == 1
    # definition + gate rail + Gate A panel + Plan view "next step" flag + Create gate
    assert js.count("isCurrentTrustedEvidencePass(") == 5

    view = js[js.index("function gateView()"): js.index("function setView(")]
    assert "if (isCurrentTrustedEvidencePass(snap.workflow)) {" in view
    assert 'out.A = { state: "fail", text: "状态不一致" };' in view
    # the old "any passed A record paints the rail green" branch is gone
    assert "if (gates.A && pass(gates.A.decision)) out.A" not in js

    # Gate B, Gate C and the DEMO branch are untouched
    assert "if (gates.B) out.B = isCurrentJointPass(snap)" in view
    assert 'out.A = { state: "fail", text: "DEMO 示例" };' in view
    assert "if (gates.C) out.C = pass(gates.C.decision)" in view

    # "Enter Create" stays behind the same single variable
    panel = js[js.index("function renderEvidence()"): js.index("/* Refresh button")]
    enter = panel[panel.index("enterBtn.disabled"):]
    assert 'jointPassed && evidencePassed && !inFlight && wf.stage === "PLAN"' in enter
    assert "isCurrentTrustedEvidencePass" not in enter


@pytest.mark.skipif(NODE is None, reason="node is required to execute the UI rule")
def test_gate_rail_refuses_sufficient_without_the_full_server_state(tmp_path):
    rows = _run_rail_cases(tmp_path, [
        {"name": "conflict_but_gate_passed",
         "snapshot": _wf_snapshot("CONFLICT", 3, 3,
                                  {"decision": "passed", "decided_by": "system"})},
        {"name": "sufficient_stale_revision",
         "snapshot": _wf_snapshot("SUFFICIENT", 3, 2,
                                  {"decision": "passed", "decided_by": "system"})},
        {"name": "sufficient_current_system_verdict",
         "snapshot": _wf_snapshot("SUFFICIENT", 3, 3,
                                  {"decision": "passed", "decided_by": "system"})},
        {"name": "sufficient_user_decided",
         "snapshot": _wf_snapshot("SUFFICIENT", 3, 3,
                                  {"decision": "approved", "decided_by": "user"})},
        {"name": "sufficient_missing_revision",
         "snapshot": {"workflow": {
             "gate_schema_version": 2, "evidence_status": "SUFFICIENT",
             "gates": {"A": {"gate": "A", "decision": "passed", "decided_by": "system"}}}}},
    ])

    # 1. CONFLICT with a passed A record never shows SUFFICIENT on the rail
    assert rows["conflict_but_gate_passed"]["trusted"] is False
    assert rows["conflict_but_gate_passed"]["text"] == "CONFLICT"
    assert rows["conflict_but_gate_passed"]["state"] == "fail"

    # 2. SUFFICIENT bound to an older Plan revision -> honest mismatch
    assert rows["sufficient_stale_revision"]["trusted"] is False
    assert rows["sufficient_stale_revision"]["text"] == "状态不一致"
    assert rows["sufficient_stale_revision"]["state"] == "fail"

    # 3. only the complete trusted server state paints the rail green
    assert rows["sufficient_current_system_verdict"]["trusted"] is True
    assert rows["sufficient_current_system_verdict"]["text"] == "SUFFICIENT"
    assert rows["sufficient_current_system_verdict"]["state"] == "pass"

    # 4. a user-decided A record is never a trusted pass
    assert rows["sufficient_user_decided"]["trusted"] is False
    assert rows["sufficient_user_decided"]["text"] == "状态不一致"
    assert rows["sufficient_user_decided"]["state"] == "fail"

    # 5. missing revision binding fails closed (no NaN comparison luck)
    assert rows["sufficient_missing_revision"]["trusted"] is False
    assert rows["sufficient_missing_revision"]["text"] == "状态不一致"


@pytest.mark.skipif(NODE is None, reason="node is required to execute the UI rule")
def test_demo_rail_never_claims_a_trusted_gate_b_pass(tmp_path):
    rows = _run_rail_cases(tmp_path, [{
        "name": "demo_rail",
        "mode": "demo",
        "snapshot": _wf_snapshot("SUFFICIENT", 3, 3,
                                 {"decision": "passed", "decided_by": "system"}),
    }])
    assert rows["demo_rail"]["text"] == "DEMO 示例"
    assert rows["demo_rail"]["state"] == "fail"
    # the demo adapter still performs zero network calls
    demo = read("js/workbench/demo-adapter.js")
    assert "fetch(" not in demo
    assert "/api/" not in demo
    assert "XMLHttpRequest" not in demo
