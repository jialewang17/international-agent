"""Acceptance checks for the midterm six-stage workbench.

Complements scripts/frontend_e2e_capture.py (which produces the screenshots):
this script asserts the behaviours the midterm review has to sign off on, and
prints PASS/FAIL per check with the evidence read back from the live DOM.

Covered:
  * entry points ( / -> workbench, /tools -> legacy tools, both reachable )
  * DEMO: three distinct directions, visible plan change on feedback, version
    bump, Gate B once per plan revision, cancel keeps Gate B pending, editing
    the plan invalidates Gate B, reload resumes the demo stage
  * DEMO isolation: zero /api/ requests, no data bleed on mode switch
  * input safety: an HTML/JS payload in topic and feedback never executes
  * LIVE: real task created, Gate B not faked, Gate A not faked, enter-create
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
API_LOG: list[dict] = []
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
    """Count /api/ traffic and record any XSS payload that actually executes.

    ``window.__req`` keeps the original URL-only list (DEMO isolation checks);
    ``window.__api`` adds the method and body so LIVE checks can tell a
    read-only GET from a stage-changing POST.
    """
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source": """
      window.__xss = 0;
      window.__req = [];
      window.__api = [];
      const _record = function (method, url, body) {
        try {
          url = String((url && url.url) || url || "");
          if (url.indexOf('/api/') < 0) return;
          window.__req.push(url);
          window.__api.push({m: String(method || 'GET').toUpperCase(), u: url,
                             b: typeof body === 'string' ? body : (body ? String(body) : '')});
        } catch (e) {}
      };
      const _fetch = window.fetch;
      window.fetch = function () {
        try {
          const arg = arguments[0], init = arguments[1] || {};
          _record(init.method || (arg && arg.method) || 'GET',
                  (arg && arg.url) || arg, init.body || '');
        } catch (e) {}
        return _fetch.apply(this, arguments);
      };
      const _open = XMLHttpRequest.prototype.open;
      const _send = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function (m, u) {
        this.__wb = {m: m, u: u};
        return _open.apply(this, arguments);
      };
      XMLHttpRequest.prototype.send = function (body) {
        try { if (this.__wb) _record(this.__wb.m, this.__wb.u, body); } catch (e) {}
        return _send.apply(this, arguments);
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

    # cancel must not touch Gate B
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
        "Gate B 弹窗不承诺进入 Create，并说明确认绑定已审查的方案",
        "确认并进入 Create" not in modal_text
        and "Gate B" in str(page.js("document.querySelector('#btnSubmitConfirm').textContent"))
        and "证据检查" in str(page.js("document.querySelector('#confirmGateBNote').textContent"))
        and "重新生成" in str(page.js("document.querySelector('#confirmGateBNote').textContent")),
        page.js("document.querySelector('#confirmGateBNote').textContent.trim()"),
    )
    page.js("document.querySelector('#btnCancelConfirm').click()")
    check(
        "取消确认后弹窗关闭且 Gate B 仍为未确认",
        page.js("document.querySelector('#confirmModal').hidden === true") and gate(page, "B") == "pending",
        f"gateB={gate(page, 'B')}",
    )

    # confirm once
    page.js("document.querySelector('#btnOpenConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === false", label="modal open 2")
    page.js("document.querySelector('#btnSubmitConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === true", label="confirmation pass")
    check("Gate B 联合确认通过（DEMO）", gate(page, "B") == "pass", page.js(
        "document.querySelector('.wb-gate[data-gate=\"B\"] [data-gate-state]').textContent"))
    check("Gate B 记录确认时的 Plan 版本", page.js("WB.demo.getState().gates.B.planVersion") == 2, "")

    dup = page.js("(async () => { try { await WB.demo.confirm(WB.demo.getState().confirmation); return 'NO_THROW'; }"
                  " catch (e) { return 'THREW:' + e.message; } })()")
    check("同一 Plan 版本不能重复确认", str(dup).startswith("THREW:"), dup)

    # editing the plan after confirmation must invalidate Gate B
    page.js(
        "(() => { const f = document.querySelector('#feedbackInput');"
        " f.value = '把中段改得更紧凑一些';"
        " f.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnSendFeedback').click(); return true; })()"
    )
    page.wait_for("document.querySelector('#planVersionBadge').textContent.trim() === 'v3'", label="plan v3")
    check("修改已确认的方案后 Gate B 失效", gate(page, "B") == "pending", page.js(
        "WB.demo.getState().gates.B.detail"))
    blocked = page.js("(async () => { try { await WB.demo.enterCreate(); return 'NO_THROW'; }"
                      " catch (e) { return 'THREW:' + e.message; } })()")
    check("Gate B 失效后无法进入 Create", str(blocked).startswith("THREW:"), blocked)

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

    # ---------- LIVE: real server, model responses replaced out of process ----------
    # The server is started with a local double for the two model calls only
    # (planner + Gate A judge). assess_candidate, its output validation, its
    # aggregation and the revision/pack binding are the real code.
    page.js("document.querySelector('.wb-mode-btn[data-mode=\"live\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 400)); return true; })()")
    page.js("document.querySelector('.wb-stage-item[data-stage=\"DEFINE\"]').click()")
    page.js(
        "(() => { const t = document.querySelector('#topicInput');"
        " t.value = '苏绣';"
        " t.dispatchEvent(new Event('input', {bubbles: true}));"
        " document.querySelector('#btnStartExplore').click(); return true; })()"
    )
    page.wait_for("WB.app.live.taskId && WB.app.live.snapshot && WB.app.live.snapshot.ground", timeout=60, label="live task")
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
        "LIVE 证据状态保持 NOT_EVALUATED 且 Gate A 未写入（未生成方向前不审查）",
        page.js("WB.app.live.snapshot.workflow.evidence_status") == "NOT_EVALUATED"
        and page.js("JSON.stringify(WB.app.live.snapshot.workflow.gates).indexOf('\"A\"') < 0"),
        page.js("WB.app.live.snapshot.workflow.evidence_status"),
    )

    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    check(
        "LIVE Plan 不伪造方向且提供真实生成入口（P0-2）",
        page.js("document.querySelectorAll('#planDirections .wb-direction').length") == 0
        and page.js("document.querySelector('#btnGeneratePlan').hidden === false")
        and page.js("document.querySelector('#planDirections').textContent.indexOf('只展示有依据的方向') >= 0"),
        page.js("document.querySelector('#planDirections').textContent.trim().slice(0, 60)"),
    )
    check("LIVE Gate B 保持未确认", page.js(
        "document.querySelector('.wb-gate[data-gate=\"B\"] [data-gate-state]').textContent") != "已确认", "")
    check(
        "LIVE Gate A 未伪造 SUFFICIENT",
        page.js("document.querySelector('.wb-gate[data-gate=\"A\"] [data-gate-state]').textContent") != "SUFFICIENT",
        page.js("document.querySelector('.wb-gate[data-gate=\"A\"] [data-gate-state]').textContent"),
    )
    check("LIVE 确认按钮在无方案时禁用", page.js("document.querySelector('#btnOpenConfirm').disabled === true"), "")
    check("不存在手动「运行证据检查」按钮", page.js("document.querySelector('#btnGateBRun') === null"), "")

    # S1-4C contract: POST /plan accepts an opaque candidate_id only.
    bare = page.js(
        "(async () => { const r = await WB.storyApi.submitPlan(WB.app.live.taskId,"
        " {title: '裸方案', central_message: 'm',"
        "  sections: [{title: 's', purpose: 'p', evidence_ids: [], fact_gaps: []}],"
        "  evidence_gaps: [], planning_status: 'DRAFT'});"
        " return JSON.stringify({ok: r.ok, status: r.error && r.error.status,"
        "   code: r.error && r.error.code}); })()"
    )
    check("裸 Plan 仍被拒绝（只接受 candidate_id）", '"ok":false' in str(bare) and "422" in str(bare), bare)
    check(
        "被拒绝的裸方案没有写入任何门禁",
        page.js("JSON.stringify(WB.app.live.snapshot.workflow.gates).indexOf('\"A\"') < 0")
        and page.js("WB.app.live.snapshot.workflow.evidence_status") == "NOT_EVALUATED",
        page.js("WB.app.live.snapshot.workflow.evidence_status"),
    )

    page.js(
        "(() => {"
        " document.querySelector('#confAudience').value = '美国青年';"
        " document.querySelector('#confGenre').value = 'post';"
        " document.querySelector('#confLanguage').value = 'English';"
        " document.querySelector('#confPlatform').value = 'x';"
        " document.querySelector('#confRequirements').value = '从技艺入手';"
        " return true; })()"
    )

    def posts(fragment: str = "", suffix: str = "") -> list:
        rows = json.loads(page.js("JSON.stringify((window.__api || []).filter(r => r.m === 'POST'))"))
        if fragment:
            rows = [r for r in rows if fragment in r["u"]]
        if suffix:
            rows = [r for r in rows if r["u"].endswith(suffix)]
        return rows

    # triple click must not triple-charge: the in-flight guard owns the button
    page.js("(async () => { const b = document.querySelector('#btnGeneratePlan');"
            " b.click(); b.click(); b.click(); return true; })()")
    page.wait_for("document.querySelectorAll('#planDirections [data-choose]').length === 2",
                  timeout=90, label="two reviewed candidates")
    check("生成方向只发出一次 /plan/generate（连点被在飞状态拦下）",
          len(posts(suffix="/plan/generate")) == 1, len(posts(suffix="/plan/generate")))
    cards = page.js("document.querySelectorAll('#planDirections .wb-direction').length")
    check("只展示通过正式审查的候选方向（3 条中第 2 条被判无据，仅 2 张卡）", cards == 2, f"{cards} 张")
    check(
        "被过滤的无据方向未出现在页面上",
        page.js("document.querySelector('#planDirections').textContent.indexOf('镇湖') < 0"),
        "",
    )
    check(
        "候选卡不展示内部评分或审查理由",
        "SUFFICIENT" not in str(page.js(
            "JSON.stringify(Array.prototype.map.call("
            "document.querySelectorAll('#planDirections .wb-direction'), n => n.textContent))"))
        and page.js("document.querySelector('#planDirections').textContent.indexOf('MISSING_CRITICAL') < 0"),
        page.js("document.querySelector('#planDirectionCount').textContent"),
    )

    # --- settings change after the candidates were produced ---
    plans_before = len(posts(suffix="/plan"))  # the 422 probe above already posted once
    page.js("document.querySelector('#confAudience').value = '完全不同的受众';")
    page.js("document.querySelector('#planDirections [data-choose]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 600)); return true; })()")
    after_change = json.loads(page.js(
        "JSON.stringify({cards: document.querySelectorAll('#planDirections [data-choose]').length,"
        " plans: (window.__api || []).filter(r => r.m === 'POST' && r.u.endsWith('/plan')).length,"
        " toast: document.querySelector('#wbToast').textContent})"))
    check(
        "改受众后点旧卡不提交，只提示重新生成",
        after_change["plans"] == plans_before and after_change["cards"] == 0
        and "任务设置已更改" in after_change["toast"],
        dict(after_change, plans_before=plans_before),
    )
    page.js("document.querySelector('#confAudience').value = '美国青年';")
    page.js("document.querySelector('#btnGeneratePlan').click()")
    page.wait_for("document.querySelectorAll('#planDirections [data-choose]').length === 2",
                  timeout=90, label="regenerated candidates")

    # --- choose the SECOND card ---
    page.js("document.querySelectorAll('#planDirections [data-choose]')[1].click()")
    page.wait_for("WB.app.live.snapshot && WB.app.live.snapshot.plan", timeout=30, label="plan saved")
    rev_now = page.js("WB.app.live.snapshot.workflow.plan_revision")
    check(
        "选择第二张卡后服务端记录系统审查结论并绑定版本",
        page.js("WB.app.live.snapshot.workflow.evidence_status") == "SUFFICIENT"
        and page.js("WB.app.live.snapshot.workflow.evidence_checked_revision") == rev_now
        and page.js("WB.app.live.snapshot.workflow.gates.A.decided_by") == "system"
        and page.js("WB.app.live.snapshot.workflow.gates.A.decision") == "passed",
        f"rev={rev_now}",
    )
    plan_posts = posts(suffix="/plan")
    check(
        "POST /plan 只提交 candidate_id",
        bool(plan_posts) and "candidate_id" in plan_posts[-1]["b"]
        and "central_message" not in plan_posts[-1]["b"],
        plan_posts[-1:] if plan_posts else [],
    )

    # --- empty optional settings survive a redraw (FIX1) ---
    page.js("document.querySelector('#confPlatform').value = '';"
            " document.querySelector('#confRequirements').value = '';"
            " document.querySelector('#btnGateBRefresh').click();")
    page.js("(async () => { await new Promise(r => setTimeout(r, 900)); return true; })()")
    check(
        "清空平台与补充要求后重绘仍为空（不再被自动回填）",
        page.js("document.querySelector('#confPlatform').value") == ""
        and page.js("document.querySelector('#confRequirements').value") == "",
        page.js("JSON.stringify([document.querySelector('#confPlatform').value,"
                "document.querySelector('#confRequirements').value])"),
    )
    page.js("document.querySelector('#confPlatform').value = 'x';"
            " document.querySelector('#confRequirements').value = '从技艺入手';")

    # --- Gate B: one joint confirmation, no Gate A POST ---
    page.js("document.querySelector('#btnOpenConfirm').click()")
    page.wait_for("document.querySelector('#confirmModal').hidden === false", label="joint confirmation dialog")
    page.js("document.querySelector('#btnSubmitConfirm').click()")
    page.wait_for("WB.app.live.snapshot && WB.app.live.snapshot.joint_confirmed === true",
                  timeout=30, label="joint confirmed")
    page.js("(async () => { await new Promise(r => setTimeout(r, 800)); return true; })()")
    check("Gate B 联合确认通过（LIVE）",
          page.js("WB.app.live.snapshot.workflow.gates.B.decision") == "approved", "")
    check(
        "确认后页面没有发出 gate-a/check 或旧 gate-b/check（审查已在生成时完成）",
        page.js("window.__api.filter(r => r.u.indexOf('gate-b/check') >= 0 || r.u.indexOf('gate-a/check') >= 0).length") == 0,
        page.js("JSON.stringify(window.__api.map(r => r.m + ' ' + r.u).slice(-6))"),
    )
    check("确认之后「进入 Create」按钮可用", page.js("document.querySelector('#btnGateBEnterCreate').disabled === false"), "")

    # --- settings changed after confirmation: the page must not POST ---
    posts_before = len(posts())
    page.js("document.querySelector('#confPlatform').value = '';"
            " document.querySelector('#confRequirements').value = '';")
    page.js("document.querySelector('#btnGateBEnterCreate').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 600)); return true; })()")
    check(
        "设置与已确认方案不一致时进入 Create 被前端拦下（零 POST）",
        len(posts()) == posts_before
        and "任务设置已更改" in str(page.js("document.querySelector('#wbToast').textContent"))
        and page.js("WB.app.live.snapshot.workflow.stage") == "PLAN",
        page.js("JSON.stringify({toast: document.querySelector('#wbToast').textContent,"
                " stage: WB.app.live.snapshot.workflow.stage})"),
    )
    page.js("document.querySelector('#confPlatform').value = 'x';"
            " document.querySelector('#confRequirements').value = '从技艺入手';")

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
            " await new Promise(r => setTimeout(r, 700));"
            " WB.storyApi.getTask = origGet;"
            " const rail = document.querySelector('.wb-gate[data-gate=\"A\"]');"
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
        " s.workflow.gates.A = {gate: 'A', decision: 'passed', decided_by: 'system'};"
    )
    check(
        "CONFLICT 且存在 passed 的 A 记录时左侧门禁不显示 SUFFICIENT",
        r_conflict["text"] == "CONFLICT" and r_conflict["state"] == "fail"
        and r_conflict["badge"] != "SUFFICIENT",
        r_conflict,
    )

    r_stale = rail_case(
        " s.workflow.evidence_status = 'SUFFICIENT';"
        " s.workflow.evidence_checked_revision = s.workflow.plan_revision - 1;"
        " s.workflow.gates.A = {gate: 'A', decision: 'passed', decided_by: 'system'};"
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
        " s.workflow.gates.A = {gate: 'A', decision: 'passed', decided_by: 'user'};"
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
        " s.workflow.gates.A = {gate: 'A', decision: 'passed', decided_by: 'system'};"
    )
    check(
        "完整可信服务器状态时左侧门禁与 Plan 面板同时显示通过",
        r_pass["text"] == "SUFFICIENT" and r_pass["state"] == "pass"
        and r_pass["badge"] == "SUFFICIENT" and "is-ok" in r_pass["badgeCls"]
        and r_pass["enterDisabled"] is False,
        r_pass,
    )

    # reload: the page must rebuild state from GET only (no paid POST, no review)
    goto(page, base + "/static/workbench.html?mode=live")
    page.wait_for("WB.app.live.taskId && WB.app.live.snapshot", timeout=40, label="live restore after reload")
    page.js("(async () => { await new Promise(r => setTimeout(r, 1200)); return true; })()")
    check(
        "刷新页面恢复 LIVE 状态但不重发付费 POST",
        page.js("WB.app.live.snapshot.joint_confirmed === true")
        and page.js("window.__api.filter(r => r.m === 'POST').length") == 0,
        page.js("JSON.stringify(window.__api.filter(r => r.m === 'POST').map(r => r.u))"),
    )
    check(
        "刷新后 Gate B 记录仍在、Gate A 仍为系统判定",
        page.js("WB.app.live.snapshot.workflow.gates.B.decision") == "approved"
        and page.js("WB.app.live.snapshot.workflow.gates.A.decided_by") == "system",
        page.js("JSON.stringify(WB.app.live.snapshot.workflow.gates)"),
    )

    # "查看阻断原因" must be read-only (FIX1: it used to POST enter-create)
    page.js("document.querySelector('.wb-stage-item[data-stage=\"CREATE\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    probe_posts = page.js("window.__api.filter(r => r.m === 'POST').length")
    probe_gets = page.js("window.__api.filter(r => r.m === 'GET').length")
    page.js("document.querySelector('#btnShowBlockReason').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 1200)); return true; })()")
    check(
        "「查看阻断原因」只读：零 POST、只多一次 GET、阶段不变",
        page.js("window.__api.filter(r => r.m === 'POST').length") == probe_posts
        and page.js("window.__api.filter(r => r.m === 'GET').length") > probe_gets
        and page.js("WB.app.live.snapshot.workflow.stage") == "PLAN",
        page.js("JSON.stringify({stage: WB.app.live.snapshot.workflow.stage,"
                " banner: document.querySelector('#createGateBText').textContent.trim().slice(0, 40)})"),
    )

    # enter Create with the version the page is showing
    page.js("document.querySelector('.wb-stage-item[data-stage=\"PLAN\"]').click()")
    page.js("(async () => { await new Promise(r => setTimeout(r, 300)); return true; })()")
    shown_rev = page.js("WB.app.live.snapshot.workflow.plan_revision")
    page.js("document.querySelector('#btnGateBEnterCreate').click()")
    page.wait_for("WB.app.live.snapshot.workflow.stage === 'CREATE'", timeout=30, label="entered create")
    sent = posts(suffix="/enter-create")
    body = json.loads(sent[0]["b"] or "{}") if sent else {}
    check(
        "进入 Create 的请求携带页面所见版本",
        len(sent) == 1 and body.get("expected_plan_revision") == shown_rev,
        sent[:1],
    )
    check("界面进入 Create", page.js("document.querySelector('#viewCreate').hidden") is False, "")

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

    # Full browser-side request record (method + url + body), written next to
    # the report so the "no /gate-b/check, one enter-create" claims are auditable.
    global API_LOG
    API_LOG = json.loads(page.js("JSON.stringify(window.__api || [])"))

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
        path.write_text(json.dumps({"results": RESULTS, "passed": passed, "failed": failed,
                                    "api": API_LOG},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"report: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
