"""Acceptance checks for the midterm six-stage workbench.

Complements scripts/frontend_e2e_capture.py (which produces the screenshots):
this script asserts the behaviours the midterm review has to sign off on, and
prints PASS/FAIL per check with the evidence read back from the live DOM.

Covered:
  * entry points ( / -> workbench, /tools -> legacy tools, both reachable )
  * DEMO: three distinct directions, visible plan change on feedback, version
    bump, Gate A once per plan revision, cancel keeps Gate A pending, editing
    the plan invalidates Gate A, reload resumes the demo stage
  * DEMO isolation: zero /api/ requests, no data bleed on mode switch
  * input safety: an HTML/JS payload in topic and feedback never executes
  * LIVE: real task created, Gate A not faked, Gate B not faked, enter-create
    rejected by the backend

Usage:
    python scripts/frontend_acceptance_check.py --base http://127.0.0.1:8090
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from frontend_e2e_capture import goto, open_page, set_viewport  # noqa: E402

RESULTS: list[dict] = []
XSS_PAYLOAD = "<img src=x onerror=\"window.__xss++\">"


def check(name: str, ok: bool, evidence: object = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "evidence": str(evidence)[:500]})
    mark = "PASS" if ok else "FAIL"
    extra = (" | " + str(evidence)[:200]) if evidence != "" else ""
    print(f"{mark}  {name}{extra}")


def http_text(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=20) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def instrument(page) -> None:
    """Count /api/ traffic and record any XSS payload that actually executes."""
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source": """
      window.__xss = 0;
      window.__req = [];
      const _fetch = window.fetch;
      window.fetch = function () {
        try {
          const arg = arguments[0];
          const url = String((arg && arg.url) || arg || "");
          if (url.indexOf('/api/') >= 0) window.__req.push(url);
        } catch (e) {}
        return _fetch.apply(this, arguments);
      };
      const _open = XMLHttpRequest.prototype.open;
      XMLHttpRequest.prototype.open = function (m, u) {
        try { if (String(u).indexOf('/api/') >= 0) window.__req.push(String(u)); } catch (e) {}
        return _open.apply(this, arguments);
      };
    """})


def demo_directions(page) -> dict:
    raw = page.js("JSON.stringify(WB.demo.getState().directions)")
    return json.loads(raw)


def plan_state(page) -> dict:
    return json.loads(page.js("JSON.stringify(WB.demo.getState().plan || {})"))


def gate(page, key: str) -> str:
    return str(page.js(f"WB.demo.getState().gates.{key}.status"))


def run_checks(base: str) -> int:
    # ---------- task 1: entry points ----------
    status, body = http_text(base + "/")
    check("入口 / 返回六阶段工作台", status == 200 and "wb-shell" in body and "legacy-ribbon" not in body, f"HTTP {status}")

    status, body = http_text(base + "/tools")
    check(
        "入口 /tools 返回旧版工具并带旧版标识",
        status == 200 and "legacy-ribbon" in body and "旧版工具流程" in body,
        f"HTTP {status}",
    )

    status, body = http_text(base + "/static/workbench.html")
    check("静态直达 /static/workbench.html 仍可用", status == 200 and "wb-shell" in body, f"HTTP {status}")

    status, tools_body = http_text(base + "/tools")
    check("旧版工具页有返回工作台链接", 'href="/"' in tools_body and "返回六阶段工作台" in tools_body, "")

    status, wb_body = http_text(base + "/")
    check("工作台「已有工具」指向 /tools", 'href="/tools"' in wb_body, "")

    # ---------- task 2/3: DEMO walkthrough ----------
    page = open_page(_port)
    set_viewport(page, 1920, 1080)
    instrument(page)
    goto(page, f"{base}/static/workbench.html?mode=demo&fresh=1")
    page.js("window.confirm = () => true;")

    check("DEMO 顶部标识可见", page.js("document.querySelector('#demoBadge').hidden === false"), page.js(
        "document.querySelector('#demoBadge').textContent.trim()"))

    # DEFINE -> GROUND, with an HTML payload as the topic
    page.js(
        "(() => { const t = document.querySelector('#topicInput');"
        f" t.value = {json.dumps(XSS_PAYLOAD + '苏绣')};"
        " t.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnStartExplore').click(); return true; })()"
    )
    page.wait_for("document.querySelectorAll('#groundSources .wb-source').length >= 3", label="demo ground")
    check("DEFINE 自动进入 Ground（无用户门禁）", page.js("WB.demo.getState().stage") == "GROUND", page.js("WB.demo.getState().stage"))
    n_sources = page.js("document.querySelectorAll('#groundSources .wb-source').length")
    check("Ground 展示 DEMO 来源卡片", n_sources >= 3, f"{n_sources} 张")
    check(
        "Ground 来源均标注 demo 类型",
        page.js("Array.prototype.every.call(document.querySelectorAll('#groundSources .wb-source'), n => n.textContent.indexOf('DEMO') >= 0)"),
        "",
    )

    page.js("document.querySelector('#btnGroundNext').click()")
    page.wait_for("document.querySelectorAll('#planDirections .wb-direction').length === 3", label="three directions")

    dirs = demo_directions(page)
    titles = [d["title"] for d in dirs]
    angles = [d["angle"] for d in dirs]
    section_sets = [tuple(s["title"] for s in d["sections"]) for d in dirs]
    distinct = len(set(titles)) == 3 and len(set(angles)) == 3 and len(set(section_sets)) == 3
    check("Plan 三个方向存在真实差异", distinct, "titles/angles/sections 均两两不同")

    dom_titles = json.loads(page.js(
        "JSON.stringify(Array.prototype.map.call(document.querySelectorAll('#planDirections .wb-direction h3'), n => n.textContent.trim()))"
    ))
    check("三个方向在页面上可见且互不相同", len(dom_titles) == 3 and len(set(dom_titles)) == 3, dom_titles)

    # choose direction B, then send feedback
    page.js("document.querySelector('[data-choose=\"B\"]').click()")
    page.wait_for("document.querySelector('#planVersionBadge').textContent.trim() === 'v1'", label="plan v1")
    before = plan_state(page)

    feedback = "我更想突出年轻传承人，希望开头更有故事感。" + XSS_PAYLOAD
    page.js(
        "(() => { const f = document.querySelector('#feedbackInput');"
        f" f.value = {json.dumps(feedback)};"
        " f.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnSendFeedback').click(); return true; })()"
    )
    page.wait_for("document.querySelector('#planVersionBadge').textContent.trim() === 'v2'", label="plan v2")
    after = plan_state(page)

    changed = (
        after.get("title") != before.get("title")
        or after.get("central_message") != before.get("central_message")
        or [s["title"] for s in after.get("sections", [])] != [s["title"] for s in before.get("sections", [])]
    )
    check("自然语言反馈后方案发生可见变化", changed, f"{before.get('title')} -> {after.get('title')}")
    check("NarrativePlan 版本号递增", before.get("version") == 1 and after.get("version") == 2, f"v{before.get('version')} -> v{after.get('version')}")
    check(
        "反馈被记录为一条用户要求",
        len(json.loads(page.js("JSON.stringify(WB.demo.getState().feedback)"))) == 1,
        "",
    )

    # ---------- confirmation panel ----------
    page.js("document.querySelector('#btnDefineCheck').click()")
    check(
        "Define 决策核对面板可展开并包含关键项",
        page.js("document.querySelector('#defineCheckBody').hidden === false")
        and page.js("document.body.textContent.indexOf('内容形式') >= 0 && document.body.textContent.indexOf('目标语言') >= 0"),
        "",
    )

    page.js(
        "(() => {"
        " document.querySelector('#confAudience').value = '18-30 岁对中国文化好奇的美国青年';"
        " document.querySelector('#confGenre').value = 'post';"
        " document.querySelector('#confLanguage').value = 'English';"
        " document.querySelector('#confPlatform').value = 'x';"
        " document.querySelector('#confKnowledge').value = 'limited';"
        " return true; })()"
    )

    # cancel must not touch Gate A
    page.js("document.querySelector('#btnOpenConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === false", label="modal open")
    modal_text = page.js("document.querySelector('#confirmModal').textContent")
    check(
        "确认弹窗同时给出 Define 摘要与 Plan 摘要",
        "18-30 岁" in modal_text and str(after.get("title"))[:8] in modal_text,
        "",
    )
    check(
        "X 平台在界面显示为 X，交给后端的是 twitter",
        page.js("WB.util.platformToBackend('x')") == "twitter"
        and page.js("WB.util.platformToUi('twitter')") == "x"
        and page.js("document.querySelector('#confirmDefineSummary').innerHTML.indexOf('平台</dt><dd>X</dd>') >= 0"),
        page.js("document.querySelector('#confirmDefineSummary').textContent.slice(-24)"),
    )
    check(
        "Gate A 弹窗不承诺进入 Create，并写明仍需 Gate B",
        "确认并进入 Create" not in modal_text
        and "Gate A" in str(page.js("document.querySelector('#btnSubmitConfirm').textContent"))
        and "Gate B" in str(page.js("document.querySelector('#confirmGateBNote').textContent"))
        and "Create" in str(page.js("document.querySelector('#confirmGateBNote').textContent")),
        page.js("document.querySelector('#btnSubmitConfirm').textContent.trim()"),
    )
    page.js("document.querySelector('#btnCancelConfirm').click()")
    check(
        "取消确认后弹窗关闭且 Gate A 仍为未确认",
        page.js("document.querySelector('#confirmModal').hidden === true") and gate(page, "A") == "pending",
        f"gateA={gate(page, 'A')}",
    )

    # confirm once
    page.js("document.querySelector('#btnOpenConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === false", label="modal open 2")
    page.js("document.querySelector('#btnSubmitConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === true", label="gate a pass")
    check("Gate A 联合确认通过（DEMO）", gate(page, "A") == "pass", page.js(
        "document.querySelector('.wb-gate[data-gate=\"A\"] [data-gate-state]').textContent"))
    check("Gate A 记录确认时的 Plan 版本", page.js("WB.demo.getState().gates.A.planVersion") == 2, "")

    dup = page.js("(async () => { try { await WB.demo.confirm(WB.demo.getState().confirmation); return 'NO_THROW'; }"
                  " catch (e) { return 'THREW:' + e.message; } })()")
    check("同一 Plan 版本不能重复确认", str(dup).startswith("THREW:"), dup)

    # editing the plan after confirmation must invalidate Gate A
    page.js(
        "(() => { const f = document.querySelector('#feedbackInput');"
        " f.value = '把中段改得更紧凑一些';"
        " f.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnSendFeedback').click(); return true; })()"
    )
    page.wait_for("document.querySelector('#planVersionBadge').textContent.trim() === 'v3'", label="plan v3")
    check("修改已确认的方案后 Gate A 失效", gate(page, "A") == "pending", page.js(
        "WB.demo.getState().gates.A.detail"))
    blocked = page.js("(async () => { try { await WB.demo.enterCreate(); return 'NO_THROW'; }"
                      " catch (e) { return 'THREW:' + e.message; } })()")
    check("Gate A 失效后无法进入 Create", str(blocked).startswith("THREW:"), blocked)

    # ---------- safety: payloads never executed ----------
    xss = page.js("window.__xss")
    injected = page.js("document.querySelectorAll('img[src=\"x\"]').length")
    check("用户输入/反馈中的 HTML 载荷未被执行", xss == 0 and injected == 0, f"__xss={xss}, img[src=x]={injected}")

    api_calls = json.loads(page.js("JSON.stringify(window.__req)"))
    check("DEMO 全程未调用真实业务 API", len(api_calls) == 0, api_calls[:3])

    # ---------- reload resumes the demo ----------
    url_now = page.js("location.href")
    check("fresh 参数已被移除，刷新不会重置演示", "fresh=1" not in str(url_now), url_now)
    goto(page, url_now)
    page.js("window.confirm = () => true;")
    stage_chip = page.js("document.querySelector('#stageChip').textContent")
    restored_version = page.js("WB.demo.getState().planVersion")
    check(
        "刷新后仍在 Plan 且方案版本保留",
        stage_chip == "Plan" and restored_version == 3,
        f"stage={stage_chip}, planVersion={restored_version}",
    )
    check("刷新后仍处于 DEMO 且标识可见", page.js("WB.app.mode") == "demo" and page.js("document.querySelector('#demoBadge').hidden === false"), "")

    # ---------- mode switch isolation ----------
    page.js("document.querySelector('.wb-mode-btn[data-mode=\"live\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 400)); return true; })()")
    live_mode = page.js("WB.app.mode")
    live_snapshot = page.js("JSON.stringify(WB.app.live.snapshot)")
    check("切到 LIVE 后不再使用演示数据", live_mode == "live" and '"demo":true' not in str(live_snapshot), f"mode={live_mode}")
    check("LIVE 下 DEMO 标识隐藏", page.js("document.querySelector('#demoBadge').hidden === true"), "")

    page.js("document.querySelector('.wb-mode-btn[data-mode=\"demo\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 400)); return true; })()")
    check(
        "切回 DEMO 后演示进度保留",
        page.js("WB.app.mode") == "demo" and page.js("WB.demo.getState().planVersion") == 3,
        f"planVersion={page.js('WB.demo.getState().planVersion')}",
    )

    # ---------- LIVE gate behaviour ----------
    page.js("document.querySelector('.wb-mode-btn[data-mode=\"live\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 400)); return true; })()")
    page.js("document.querySelector('.wb-stage-item[data-stage=\"DEFINE\"]').click()")
    page.js(
        "(() => { const t = document.querySelector('#topicInput');"
        " t.value = '苏绣';"
        " t.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnStartExplore').click(); return true; })()"
    )
    page.wait_for("WB.app.live.taskId && WB.app.live.snapshot && WB.app.live.snapshot.ground", timeout=30, label="live task")
    task_id = page.js("WB.app.live.taskId")
    check("LIVE 可通过真实 API 创建任务", bool(task_id) and not str(task_id).startswith("demo-"), task_id)
    check(
        "LIVE Ground 回填真实证据包与来源（P0-1）",
        page.js("WB.app.live.snapshot.ground.evidence_pack_id.indexOf('ep_') === 0")
        and page.js("WB.app.live.snapshot.ground.sources.length") > 0
        and page.js("document.querySelector('#groundLiveGap').hidden === true"),
        page.js("JSON.stringify({pack: WB.app.live.snapshot.ground.evidence_pack_id,"
                " sources: WB.app.live.snapshot.ground.sources.length,"
                " stage: WB.app.live.snapshot.workflow.stage})"),
    )
    check(
        "LIVE 证据状态保持 NOT_EVALUATED 且 Gate B 未写入",
        page.js("WB.app.live.snapshot.workflow.evidence_status") == "NOT_EVALUATED"
        and page.js("JSON.stringify(WB.app.live.snapshot.workflow.gates).indexOf('\"B\"') < 0"),
        page.js("WB.app.live.snapshot.workflow.evidence_status"),
    )

    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check(
        "LIVE Plan 不伪造方向且提供真实生成入口（P0-2）",
        page.js("document.querySelectorAll('#planDirections .wb-direction').length") == 0
        and page.js("document.querySelector('#btnGeneratePlan').hidden === false")
        and page.js("document.querySelector('#planDirections').textContent.indexOf('生成故事方向') >= 0"),
        "",
    )
    check("LIVE Gate A 保持未确认", page.js(
        "document.querySelector('.wb-gate[data-gate=\"A\"] [data-gate-state]').textContent") != "已确认", "")
    check(
        "LIVE Gate B 未伪造 SUFFICIENT",
        page.js("document.querySelector('.wb-gate[data-gate=\"B\"] [data-gate-state]').textContent") != "SUFFICIENT",
        page.js("document.querySelector('.wb-gate[data-gate=\"B\"] [data-gate-state]').textContent"),
    )
    check("LIVE 确认按钮在无方案时禁用", page.js("document.querySelector('#btnOpenConfirm').disabled === true"), "")

    enter = page.js(
        "(async () => { const r = await WB.storyApi.enterCreate(WB.app.live.taskId);"
        " return JSON.stringify(r).slice(0, 240); })()"
    )
    check("Gate B 未通过时后端拒绝进入 Create", ('"code":409' in str(enter)) or ('"status":409' in str(enter)), enter)

    # ---------- LIVE Gate B: auto-runs once after Gate A (P0-2 batch 2) ----------
    # Requires the backend to run with GATE_B_ENABLE_LIVE unset/0: the auto
    # check then honestly reports 503 GATE_B_LIVE_DISABLED without any model.
    check("不存在手动「运行证据检查」按钮", page.js("document.querySelector('#btnGateBRun') === null"), "")

    saved = page.js(
        "(async () => { const id = WB.app.live.taskId;"
        " const r = await WB.storyApi.submitPlan(id, {title: '验收草案',"
        " central_message: '基于真实证据讲述苏绣故事',"
        " sections: [{title: '背景', purpose: '交代语境', evidence_ids: [], fact_gaps: []}],"
        " evidence_gaps: [], planning_status: 'DRAFT'});"
        " if (!r.ok) return 'ERR:' + JSON.stringify(r.error);"
        " const g = await WB.storyApi.getTask(id);"
        " if (!g.ok) return 'ERR:getTask';"
        " WB.app.live.snapshot = g.data;"
        " WB.app.live.gateBResult = null; WB.app.live.gateBError = null;"
        " return 'OK'; })()"
    )
    check("LIVE 通过真实 /plan 保存方案", saved == "OK", str(saved)[:160])
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check("保存方案后确认按钮可用", page.js("document.querySelector('#btnOpenConfirm').disabled === false"), "")
    check(
        "Gate B 面板在确认前等待确认动作",
        page.js("document.querySelector('#gateBPanel').hidden === false")
        and page.js("document.querySelector('#gateBProgress').textContent").find("请先确认传播任务与故事方案") >= 0,
        page.js("document.querySelector('#gateBProgress').textContent"),
    )

    page.js(
        "(() => {"
        " document.querySelector('#confAudience').value = '美国青年';"
        " document.querySelector('#confGenre').value = 'post';"
        " document.querySelector('#confLanguage').value = 'English';"
        " document.querySelector('#confPlatform').value = 'x';"
        " return true; })()"
    )
    page.js("document.querySelector('#btnOpenConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === false", label="gate a modal 3")
    page.js("document.querySelector('#btnSubmitConfirm').click()")
    page.wait_for(
        "WB.app.live.snapshot && WB.app.live.snapshot.joint_confirmed === true",
        timeout=20, label="gate a confirmed",
    )
    page.js("(async () => { await new Promise(r => setTimeout(r, 1200)); return true; })()")
    gateb_reqs = json.loads(page.js(
        "JSON.stringify(window.__req.filter(u => u.indexOf('gate-b/check') >= 0))"))
    check("Gate A 确认成功后自动恰好一次 gate-b/check", len(gateb_reqs) == 1, gateb_reqs)
    # The plan above declares no evidence -> the backend answers a legal 200
    # MISSING_CRITICAL without any model call; the panel must show "证据不足"
    # (never a network error, never a fake pass).
    check(
        "MISSING_CRITICAL 显示为证据不足而非网络错误",
        page.js("document.querySelector('#gateBStatusBadge').textContent") == "MISSING_CRITICAL"
        and page.js("document.querySelector('#gateBProgress').textContent").find("存在关键证据缺口") >= 0
        and page.js("document.querySelector('#gateBError').hidden === true"),
        page.js("document.querySelector('#gateBProgress').textContent"),
    )
    check(
        "自动检查结论展示且不伪造通过",
        page.js("document.querySelector('#gateBStatusBadge').textContent") != "SUFFICIENT"
        and page.js("document.querySelector('#gateBDetails').hidden === false"),
        page.js("document.querySelector('#gateBDetails').textContent.slice(0, 80)"),
    )
    check(
        "评估失败不把 Gate A 变成失败",
        page.js("WB.app.live.snapshot.workflow.gates.A.decision") == "approved"
        and page.js("document.querySelector('.wb-gate[data-gate=\"A\"] [data-gate-state]').textContent") == "已确认",
        "",
    )
    check("未通过时「进入 Create」按钮保持禁用", page.js("document.querySelector('#btnGateBEnterCreate').disabled === true"), "")

    page.js("document.querySelector('.wb-stage-item[data-stage=\"GROUND\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check(
        "切换阶段页签不会重复触发检查",
        page.js("window.__req.filter(u => u.indexOf('gate-b/check') >= 0).length") == 1,
        "",
    )

    api_before = page.js("window.__req.length")
    page.js("document.querySelector('#btnGateBRefresh').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 600)); return true; })()")
    check(
        "「刷新检查状态」只读 GET 不重发 POST",
        page.js("window.__req.filter(u => u.indexOf('gate-b/check') >= 0).length") == 1
        and page.js("window.__req.length") > api_before,
        "",
    )

    page.js("WB.app.live.gateBInFlight = true;")
    page.js("document.querySelector('.wb-mode-btn[data-mode=\"demo\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check("评估进行中阻止切换模式", page.js("WB.app.mode") == "live", "")
    page.js("WB.app.live.gateBInFlight = false;")

    goto(page, base + "/static/workbench.html?mode=live")
    page.wait_for("WB.app.live.taskId && WB.app.live.snapshot", timeout=30, label="live restore after reload")
    page.js("(async () => { await new Promise(r => setTimeout(r, 1000)); return true; })()")
    check(
        "刷新页面恢复 LIVE 状态但不自动重发付费 POST",
        page.js("WB.app.live.snapshot.joint_confirmed === true")
        and page.js("window.__req.filter(u => u.indexOf('gate-b/check') >= 0).length") == 0,
        page.js("JSON.stringify(window.__req)"),
    )

    # ---------- final patch: strict binding + POST/GET readback behaviour ----------
    # All stubs replace only the frontend HTTP seam (WB.storyApi); the real
    # backend serves task creation/plan/confirm, and no model call can happen.
    check(
        "GET 快照含 evidence_checked_revision 版本绑定字段",
        page.js("typeof WB.app.live.snapshot.workflow.evidence_checked_revision === 'number'"),
        page.js("JSON.stringify(WB.app.live.snapshot.workflow)"),
    )
    # scenario 5: SUFFICIENT without a matching gates.B record -> disabled + hint
    page.js(
        "(function(){ const s = JSON.parse(JSON.stringify(WB.app.live.snapshot));"
        " s.workflow.evidence_status='SUFFICIENT';"
        " s.workflow.evidence_checked_revision=s.workflow.plan_revision;"
        " delete s.workflow.gates.B;"
        " WB.app.live.snapshot=s; WB.app.live.gateBResult=null; return true; })()"
    )
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check(
        "SUFFICIENT 缺 Gate B passed 记录时进入 Create 禁用并如实提示",
        page.js("document.querySelector('#btnGateBEnterCreate').disabled === true")
        and page.js("document.querySelector('#gateBProgress').textContent").find("服务器证据状态与门禁记录不一致") >= 0,
        page.js("document.querySelector('#gateBProgress').textContent"),
    )
    # scenario 6: result missing the EvidencePack id must not render details
    page.js(
        "(function(){ WB.app.live.gateBResult ="
        " {task_id: WB.app.live.taskId, plan_revision: WB.app.live.snapshot.workflow.plan_revision,"
        "  evidence_status: 'SUFFICIENT'}; return true; })()"  # no evidence_pack_id
    )
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    check(
        "缺少 EvidencePack ID 的结果不展示逐段详情",
        page.js("document.querySelector('#gateBDetails').hidden === true"), "")
    # scenario 7: mismatched plan revision must not render details either
    page.js(
        "(function(){ const s = WB.app.live.snapshot;"
        " WB.app.live.gateBResult ="
        " {task_id: s.task.task_id, plan_revision: s.workflow.plan_revision + 5,"
        "  evidence_pack_id: s.ground.evidence_pack_id, evidence_status: 'SUFFICIENT'};"
        " return true; })()"
    )
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    check(
        "版本不匹配的结果不展示逐段详情",
        page.js("document.querySelector('#gateBDetails').hidden === true"), "")

    # scenarios 8/9/11 run on a SECOND live task whose Gate B HTTP seam is
    # stubbed in the browser; task creation/plan/confirm stay on the real backend.
    def _second_task_js(stub_body: str) -> str:
        return (
            "(async () => {"
            " const created = await WB.storyApi.createTask('苏绣收尾任务', '');"
            " if (!created.ok) return 'ERR:create';"
            " const tid = created.data.task.task_id;"
            " const saved = await WB.storyApi.submitPlan(tid, {title: 't', central_message: 'm',"
            "   sections: [{title: 's', purpose: 'p', evidence_ids: [], fact_gaps: []}],"
            "   evidence_gaps: [], planning_status: 'DRAFT'});"
            " if (!saved.ok) return 'ERR:plan';"
            " const packId = created.data.ground.evidence_pack_id;"
            " const origCheck = WB.storyApi.gateBCheck, origGet = WB.storyApi.getTask;"
            " let posts = 0;"
            + stub_body +
            " WB.app.live.taskId = tid; WB.app.live.snapshot = saved.data;"
            " WB.app.live.gateBInFlight = false; WB.app.live.gateBResult = null;"
            " WB.app.live.gateBError = null;"
            " document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click();"
            " await new Promise(r => setTimeout(r, 300));"
            " document.querySelector('#confAudience').value = '美国青年';"
            " document.querySelector('#confGenre').value = 'post';"
            " document.querySelector('#confLanguage').value = 'English';"
            " document.querySelector('#confPlatform').value = 'x';"
            " document.querySelector('#btnOpenConfirm').click();"
            " await new Promise(r => setTimeout(r, 200));"
            " document.querySelector('#btnSubmitConfirm').click();"
            " await new Promise(r => setTimeout(r, 1200));"
            " const out = {posts: posts, error: WB.app.live.gateBError,"
            "   detailHidden: document.querySelector('#gateBDetails').hidden,"
            "   badge: document.querySelector('#gateBStatusBadge').textContent,"
            "   taskId: WB.app.live.taskId,"
            "   snapUnchanged: WB.app.live.snapshot.task.task_id === tid};"
            " WB.storyApi.gateBCheck = origCheck; WB.storyApi.getTask = origGet;"
            " return JSON.stringify(out); })()"
        )

    # scenario 8: POST succeeds but the GET read-back fails
    r8 = json.loads(page.js(_second_task_js(
        " WB.storyApi.gateBCheck = async () => { posts += 1;"
        "   return {ok: true, data: {task_id: tid, plan_revision: 1,"
        "     evidence_pack_id: packId, evidence_status: 'SUFFICIENT',"
        "     gate_b_passed: true, central_message: {}, sections: [], gaps: [],"
        "     fact_verification_status: 'NOT_VERIFIED'}}; };"
        " WB.storyApi.getTask = async () => ({ok: false});"
    )))
    check(
        "POST 成功但 GET 回读失败时不展示详情也不显示通过",
        r8["posts"] == 1 and r8["detailHidden"] is True
        and str(r8["error"]).find("尚未成功读取服务器状态") >= 0
        and r8["badge"] != "SUFFICIENT",
        r8,
    )

    # scenario 9: POST times out (throws) but GET shows a trusted same-version verdict
    r9 = json.loads(page.js(_second_task_js(
        " WB.storyApi.gateBCheck = async () => { posts += 1;"
        "   throw new Error('simulated browser timeout'); };"
        " WB.storyApi.getTask = async () => ({ok: true, data: {task: saved.data.task,"
        "   ground: saved.data.ground, plan: saved.data.plan,"
        "   joint_confirmed: true, plan_update_pending: false,"
        "   workflow: {task_id: tid, stage: 'PLAN', status: 'IN_PROGRESS', reason: '',"
        "     plan_revision: 1, confirmed_plan_revision: 1,"
        "     evidence_status: 'SUFFICIENT', evidence_checked_revision: 1,"
        "     gates: {A: {gate: 'A', decision: 'approved', decided_by: 'user'},"
        "             B: {gate: 'B', decision: 'approved', decided_by: 'system'}}}}});"
    )))
    check(
        "POST 超时后 GET 已取得同版本可信结论时展示服务器结论且不重发 POST",
        r9["posts"] == 1 and r9["error"] in (None, "")
        and r9["badge"] == "SUFFICIENT",
        r9,
    )

    # scenario 11: a stale async refresh for another task must not overwrite
    r11 = json.loads(page.js(
        "(async () => {"
        " const tid = WB.app.live.taskId;"
        " const before = JSON.stringify(WB.app.live.snapshot);"
        " const origGet = WB.storyApi.getTask;"
        " WB.storyApi.getTask = async () => {"
        "   WB.app.live.taskId = 'stale-other-task';"  # simulate the race
        "   return {ok: false}; };"
        " document.querySelector('#btnGateBRefresh').click();"
        " await new Promise(r => setTimeout(r, 700));"
        " WB.storyApi.getTask = origGet;"
        " const raced = WB.app.live.taskId === 'stale-other-task';"
        " WB.app.live.taskId = tid;"  # restore identity
        " return JSON.stringify({raced: raced,"
        "   snapKept: JSON.stringify(WB.app.live.snapshot) === before,"
        "   restored: WB.app.live.taskId === tid}); })()"
    ))
    check(
        "刷新收到另一个任务的旧异步响应时不覆盖当前任务",
        r11["raced"] is True and r11["snapKept"] is True and r11["restored"] is True,
        r11,
    )

    # ---------- closing patch: the rail and the panel share one rule ----------
    # Each case rewrites only the server snapshot, then reads it back through
    # the real GET path (no model call, no POST) so renderShell() re-runs.
    def rail_case(mutations: str) -> dict:
        return json.loads(page.js(
            "(async () => {"
            " const s = JSON.parse(JSON.stringify(WB.app.live.snapshot));"
            " const origGet = WB.storyApi.getTask;"
            + mutations +
            " WB.storyApi.getTask = async () => ({ok: true, data: s});"
            " document.querySelector('#btnGateBRefresh').click();"
            " await new Promise(r => setTimeout(r, 500));"
            " WB.storyApi.getTask = origGet;"
            " const rail = document.querySelector('.wb-gate[data-gate=\"B\"]');"
            " return JSON.stringify({"
            "   state: rail.getAttribute('data-state'),"
            "   text: rail.querySelector('[data-gate-state]').textContent,"
            "   badge: document.querySelector('#gateBStatusBadge').textContent,"
            "   badgeCls: document.querySelector('#gateBStatusBadge').className,"
            "   progress: document.querySelector('#gateBProgress').textContent,"
            "   enterDisabled: document.querySelector('#btnGateBEnterCreate').disabled}); })()"
        ))

    r_conflict = rail_case(
        " s.workflow.evidence_status = 'CONFLICT';"
        " s.workflow.evidence_checked_revision = s.workflow.plan_revision;"
        " s.workflow.gates.B = {gate: 'B', decision: 'passed', decided_by: 'system'};"
    )
    check(
        "CONFLICT 且存在 passed 的 B 记录时左侧门禁不显示 SUFFICIENT",
        r_conflict["text"] == "CONFLICT" and r_conflict["state"] == "fail"
        and r_conflict["badge"] != "SUFFICIENT",
        r_conflict,
    )

    r_stale = rail_case(
        " s.workflow.evidence_status = 'SUFFICIENT';"
        " s.workflow.evidence_checked_revision = s.workflow.plan_revision - 1;"
        " s.workflow.gates.B = {gate: 'B', decision: 'passed', decided_by: 'system'};"
    )
    check(
        "SUFFICIENT 绑定过期版本时左侧门禁显示状态不一致",
        r_stale["text"] == "状态不一致" and r_stale["state"] == "fail"
        and "is-bad" in r_stale["badgeCls"]
        and "服务器证据状态与门禁记录不一致" in r_stale["progress"]
        and r_stale["enterDisabled"] is True,
        r_stale,
    )

    r_user = rail_case(
        " s.workflow.evidence_status = 'SUFFICIENT';"
        " s.workflow.evidence_checked_revision = s.workflow.plan_revision;"
        " s.workflow.gates.B = {gate: 'B', decision: 'passed', decided_by: 'user'};"
    )
    check(
        "SUFFICIENT 但门禁记录非 system 判定时左侧不显示通过且禁止进入 Create",
        r_user["text"] == "状态不一致" and r_user["state"] == "fail"
        and "is-bad" in r_user["badgeCls"]
        and "服务器证据状态与门禁记录不一致" in r_user["progress"]
        and r_user["enterDisabled"] is True,
        r_user,
    )

    r_pass = rail_case(
        " s.workflow.evidence_status = 'SUFFICIENT';"
        " s.workflow.evidence_checked_revision = s.workflow.plan_revision;"
        " s.workflow.gates.B = {gate: 'B', decision: 'passed', decided_by: 'system'};"
    )
    check(
        "完整可信服务器状态时左侧门禁与 Plan 面板同时显示通过",
        r_pass["text"] == "SUFFICIENT" and r_pass["state"] == "pass"
        and r_pass["badge"] == "SUFFICIENT" and "is-ok" in r_pass["badgeCls"]
        and r_pass["enterDisabled"] is False,
        r_pass,
    )

    # ---------- mobile: a collapsed desktop shell must not break the grid ----------
    set_viewport(page, 375, 812)
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    page.js("document.querySelector('.wb-shell').classList.add('is-ctx-collapsed')")
    page.js("(async () => { await new Promise(r => setTimeout(r, 200)); return true; })()")
    cols = page.js("getComputedStyle(document.querySelector('.wb-shell')).gridTemplateColumns")
    mov = json.loads(page.js(
        "JSON.stringify({nav: document.querySelector('.wb-stages').getBoundingClientRect().width,"
        " main: document.querySelector('.wb-main').getBoundingClientRect().width,"
        " vw: window.innerWidth})"
    ))
    check(
        "移动端折叠上下文后仍是单列布局",
        len(str(cols).split()) == 1
        and abs(float(mov["nav"]) - float(mov["vw"])) <= 2
        and abs(float(mov["main"]) - float(mov["vw"])) <= 2,
        f"cols={cols}, nav={mov['nav']}, main={mov['main']}, vw={mov['vw']}",
    )
    page.js("document.querySelector('.wb-shell').classList.remove('is-ctx-collapsed')")

    page.ws.close()
    return 0


def main() -> int:
    global _port
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8090")
    ap.add_argument("--port", type=int, default=9471, help="Chrome remote debugging port")
    ap.add_argument("--out", default="", help="optional JSON report path (write outside the repo)")
    args = ap.parse_args()
    _port = args.port

    import subprocess
    import tempfile
    import time

    from frontend_e2e_capture import find_chrome

    chrome = find_chrome()
    profile = tempfile.mkdtemp(prefix="wb-accept-")
    proc = subprocess.Popen(
        [chrome, "--headless=new", f"--remote-debugging-port={args.port}", f"--user-data-dir={profile}",
         "--disable-gpu", "--no-first-run", "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(3)
        run_checks(args.base.rstrip("/"))
    finally:
        proc.terminate()

    passed = sum(1 for r in RESULTS if r["ok"])
    failed = len(RESULTS) - passed
    print(f"\n{passed} passed, {failed} failed")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"results": RESULTS, "passed": passed, "failed": failed},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"report: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
