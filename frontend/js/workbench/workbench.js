/* Six-stage workbench application.
   State model:
     live : every field comes from GET /api/story-tasks/{id}; the page never
            writes Gate A/B/C locally.
     demo : fully local (WB.demo), never touches the network.
   The two state trees are kept apart; switching modes discards nothing on the
   server and never auto-falls back from LIVE to DEMO. */
(function (global) {
  "use strict";
  const U = global.WB.util;
  const $ = U.$;
  const $$ = U.$$;

  const STAGES = ["DEFINE", "GROUND", "PLAN", "CREATE", "REVISE_AUDIT", "APPROVE"];
  const STAGE_LABEL = {
    DEFINE: "Define", GROUND: "Ground", PLAN: "Plan",
    CREATE: "Create", REVISE_AUDIT: "Revise & Audit", APPROVE: "Approve",
  };
  const APP = {
    mode: "live",
    live: {
      taskId: null,
      snapshot: null,
      content: null,
      evaluation: null,
      genStatus: null,
      error: null,
      blocking: null,
      candidates: [],   // P0-2: real model plan candidates (draft proposals)
      gateBInFlight: false,  // P0-2: exactly one auto Gate B check per Gate A confirm
      gateBResult: null,     // last validated gate-b/check response (per task/plan/pack)
      gateBError: null,      // human-readable failure text for the Plan panel
    },
    ui: { stage: "DEFINE", preview: "instagram", ctxOpen: false, modal: false, lastEvent: "" },
  };

  /* ---------------- state helpers ---------------- */
  function currentSnapshot() {
    if (APP.mode === "demo") return global.WB.demo.toSnapshot();
    return APP.live.snapshot;
  }
  function currentStage() {
    const snap = currentSnapshot();
    if (!snap || !snap.workflow) return "DEFINE";
    return snap.workflow.stage || "DEFINE";
  }
  function stageIndex(stage) { return STAGES.indexOf(stage); }

  function stageStatus(stage) {
    const snap = currentSnapshot();
    const idx = stageIndex(stage);
    if (!snap || !snap.workflow) return idx === 0 ? "running" : "todo";
    const cur = stageIndex(snap.workflow.stage);
    if (snap.workflow.status === "blocked" && idx === cur) return "blocked";
    if (idx < cur) return "done";
    if (idx === cur) return "running";
    return "todo";
  }

  /* Single source of truth for "Gate B is passed right now". Server state
     only: a SUFFICIENT verdict, a system-decided Gate B record, and a checked
     revision equal to the current Plan revision must all agree. Never infers a
     pass from the local gateBResult cache. Used by both the left gate rail and
     the Plan-page panel so they can never disagree. */
  function isCurrentTrustedGateBPass(wf) {
    if (!wf || !wf.gates) return false;
    const gate = wf.gates.B;
    return Boolean(
      wf.evidence_status === "SUFFICIENT" &&
      gate &&
      gate.decided_by === "system" &&
      ["passed", "approved"].includes(
        String(gate.decision || "").toLowerCase()
      ) &&
      Number.isInteger(wf.plan_revision) &&
      Number.isInteger(wf.evidence_checked_revision) &&
      wf.evidence_checked_revision === wf.plan_revision
    );
  }

  function gateView() {
    const snap = currentSnapshot();
    const out = {
      A: { state: "idle", text: "未确认" },
      B: { state: "idle", text: "未评估" },
      C: { state: "idle", text: "未批准" },
    };
    if (!snap || !snap.workflow) return out;
    const gates = snap.workflow.gates || {};
    const pass = function (d) { return ["approved", "passed", "clear", "ok"].indexOf(String(d || "").toLowerCase()) >= 0; };

    if (APP.mode === "demo") {
      const d = snap.workflow.gates || {};
      out.A = d.A && d.A.status === "pass" ? { state: "pass", text: "已确认" } : { state: "fail", text: "未确认" };
      out.B = { state: "fail", text: "DEMO 示例" };
      out.C = d.C && d.C.status === "pass" ? { state: "pass", text: "已批准" } : d.C && d.C.status === "rejected" ? { state: "fail", text: "已拒绝" } : { state: "idle", text: "未批准" };
      return out;
    }
    if (gates.A) out.A = pass(gates.A.decision) ? { state: "pass", text: "已确认" } : { state: "fail", text: "已拒绝" };
    const ev = snap.workflow.evidence_status || "NOT_EVALUATED";
    /* Same trusted-pass rule as the Plan panel: a SUFFICIENT verdict whose
       version binding no longer matches the current Plan must never paint the
       rail green. */
    if (isCurrentTrustedGateBPass(snap.workflow)) {
      out.B = { state: "pass", text: "SUFFICIENT" };
    } else if (ev === "SUFFICIENT") {
      out.B = { state: "fail", text: "状态不一致" };
    } else {
      out.B = { state: ev === "NOT_EVALUATED" ? "idle" : "fail", text: ev };
    }
    if (gates.C) out.C = pass(gates.C.decision) ? { state: "pass", text: "已批准" } : { state: "fail", text: "已拒绝" };
    return out;
  }

  function setView(stage) {
    APP.ui.stage = stage;
    $$(".wb-view").forEach(function (v) {
      const active = v.getAttribute("data-view") === stage;
      v.classList.toggle("is-active", active);
      v.hidden = !active;
    });
    $$(".wb-stage-item").forEach(function (b) {
      const on = b.getAttribute("data-stage") === stage;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    $("#stageChip").textContent = STAGE_LABEL[stage] || stage;
    if (stage === "GROUND") renderGround();
    if (stage === "PLAN") renderPlan();
    if (stage === "CREATE") renderCreate();
    if (stage === "REVISE_AUDIT") renderAudit();
    if (stage === "APPROVE") renderApprove();
  }

  function renderShell() {
    const snap = currentSnapshot();
    const stage = currentStage();
    const gates = gateView();

    $$(".wb-stage-item").forEach(function (b) {
      const s = stageStatus(b.getAttribute("data-stage"));
      b.setAttribute("data-status", s);
      const label = { done: "已完成", running: "进行中", todo: "待开始", blocked: "被阻断" }[s];
      const stateEl = b.querySelector("[data-state-label]");
      if (stateEl) stateEl.textContent = label;
    });

    Object.keys(gates).forEach(function (key) {
      const node = $('.wb-gate[data-gate="' + key + '"]');
      if (!node) return;
      node.setAttribute("data-state", gates[key].state === "pass" ? "pass" : gates[key].state === "fail" ? "fail" : "idle");
      node.querySelector("[data-gate-state]").textContent = gates[key].text;
    });

    $("#taskName").textContent = snap && snap.task && snap.task.topic
      ? "任务 · " + snap.task.topic + (snap.task.task_id ? "（" + String(snap.task.task_id).slice(0, 8) + "）" : "")
      : (APP.mode === "demo" ? "演示任务 · 苏绣" : "未开始任务");
    $("#stageChip").textContent = STAGE_LABEL[stage] || stage;
    $("#demoBadge").hidden = APP.mode !== "demo";
    $("#ctxMode").textContent = APP.mode === "demo" ? "DEMO" : "LIVE";
    document.body.setAttribute("data-mode", APP.mode);

    renderContext(snap, gates);
  }

  function renderContext(snap, gates) {
    const ctxTask = $("#ctxTask");
    const ctxSources = $("#ctxSources");
    const ctxWorkflow = $("#ctxWorkflow");
    const ctxVersions = $("#ctxVersions");
    const raw = $("#ctxRaw");

    if (!snap) {
      ctxTask.innerHTML = "<dt>状态</dt><dd>尚未开始任务</dd><dt>模式</dt><dd>" + (APP.mode === "demo" ? "DEMO" : "LIVE") + "</dd>";
      ctxSources.innerHTML = "<dt>来源</dt><dd>0</dd>";
      ctxWorkflow.innerHTML = "<dt>阶段</dt><dd>Define</dd>";
      ctxVersions.innerHTML = '<li class="wb-muted">暂无版本。</li>';
      raw.textContent = "{}";
      return;
    }
    const t = snap.task || {};
    ctxTask.innerHTML = [
      "<dt>主题</dt><dd>" + U.esc(t.topic || "—") + "</dd>",
      "<dt>任务 ID</dt><dd><code>" + U.esc(t.task_id || "—") + "</code></dd>",
      "<dt>内容形式</dt><dd>" + U.esc(t.genre || "未确认") + "</dd>",
      "<dt>语言</dt><dd>" + U.esc(t.language || "未确认") + "</dd>",
      "<dt>平台</dt><dd>" + U.esc(U.platformLabel(t.platform) || "未确认") + "</dd>",
      "<dt>受众</dt><dd>" + U.esc(t.audience || "未确认") + "</dd>",
    ].join("");

    const sources = snap.ground && snap.ground.sources ? snap.ground.sources : [];
    ctxSources.innerHTML = [
      "<dt>来源</dt><dd>" + sources.length + "</dd>",
      "<dt>证据包</dt><dd>" + U.esc((snap.ground && (snap.ground.evidence_pack_id || snap.ground.packId)) || "未回填") + "</dd>",
      "<dt>缺口</dt><dd>" + ((snap.ground && snap.ground.gaps && snap.ground.gaps.length) || 0) + "</dd>",
    ].join("");

    ctxWorkflow.innerHTML = [
      "<dt>阶段</dt><dd>" + U.esc(STAGE_LABEL[snap.workflow.stage] || snap.workflow.stage) + "</dd>",
      "<dt>状态</dt><dd>" + U.esc(snap.workflow.status || "—") + "</dd>",
      "<dt>方案版本</dt><dd>" + U.esc(snap.workflow.plan_revision != null ? "v" + snap.workflow.plan_revision : "—") + "</dd>",
      "<dt>证据状态</dt><dd>" + U.esc(snap.workflow.evidence_status || "NOT_EVALUATED") + "</dd>",
      "<dt>Gate A</dt><dd>" + gates.A.text + "</dd>",
      "<dt>Gate B</dt><dd>" + gates.B.text + "</dd>",
      "<dt>Gate C</dt><dd>" + gates.C.text + "</dd>",
    ].join("");

    const versions = [];
    if (snap.plan) versions.push("Plan v" + (snap.plan.version || 0) + " · " + U.esc(snap.plan.title || ""));
    if (snap.content) versions.push("Content v" + (snap.content.version || 1) + (snap.content.label ? " · " + U.esc(snap.content.label) : ""));
    if (snap.evaluation) versions.push("Evaluation · " + U.esc(snap.evaluation.source || "示例评价"));
    ctxVersions.innerHTML = versions.length
      ? versions.map(function (v) { return "<li>" + v + "</li>"; }).join("")
      : '<li class="wb-muted">暂无版本。</li>';

    raw.textContent = JSON.stringify(snap, null, 2).slice(0, 6000);
  }

  /* ---------------- DEFINE ---------------- */
  function bindDefine() {
    $$("#topicGrid .wb-topic").forEach(function (btn) {
      btn.addEventListener("click", function () {
        $$("#topicGrid .wb-topic").forEach(function (b) { b.classList.remove("is-picked"); });
        btn.classList.add("is-picked");
        $("#topicInput").value = btn.getAttribute("data-topic-hint");
        $("#topicInput").focus();
      });
    });
    $("#materialsInput").addEventListener("input", function () {
      const text = this.value.trim();
      const hint = $("#materialsHint");
      if (!text) { hint.textContent = "未添加材料。Ground 阶段只使用真实检索结果与这里的材料。"; return; }
      const parts = text.split(/\n\s*-{3,}\s*\n|\n{2,}/).filter(function (x) { return x.trim().length >= 8; });
      hint.textContent = "已准备 " + (parts.length || 1) + " 段材料，将在 Ground 阶段与检索结果合并。";
    });

    $("#btnStartExplore").addEventListener("click", startExplore);
    $("#topicInput").addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); startExplore(); }
    });
  }

  async function startExplore() {
    const topic = $("#topicInput").value.trim();
    const materials = $("#materialsInput").value.trim();
    const errBox = $("#defineError");
    errBox.hidden = true;
    if (!topic) {
      errBox.textContent = "请先填写具体主题。";
      errBox.hidden = false;
      $("#topicInput").focus();
      return;
    }
    const btn = $("#btnStartExplore");
    U.setLoading(btn, true);
    const gap = $("#groundLiveGap");
    const gapText = $("#groundLiveGapText");
    if (gap) gap.hidden = false;
    if (gapText) gapText.textContent = "正在创建任务并检索资料…";
    try {
      if (APP.mode === "demo") {
        await global.WB.demo.start(topic, materials);
        APP.ui.stage = "GROUND";
      } else {
        const res = await global.WB.storyApi.createTask(topic, materials);
        if (!res.ok) {
          errBox.textContent = "创建任务失败：" + U.describeError(res.error);
          errBox.hidden = false;
          return;
        }
        APP.live.taskId = res.data.task.task_id;
        APP.live.snapshot = res.data;
        APP.live.candidates = [];  // fresh task: no stale candidates
        APP.live.gateBResult = null;  // fresh task: no stale Gate B state
        APP.live.gateBError = null;
        localStorage.setItem("wb.live.taskId", APP.live.taskId);
        APP.ui.stage = "GROUND";
        U.toast("任务已创建，进入 Ground");
      }
      renderShell();
      setView("GROUND");
    } catch (err) {
      errBox.textContent = "创建任务失败：" + (err && err.message ? err.message : "网络错误");
      errBox.hidden = false;
      if (gapText) gapText.textContent = "任务创建失败，未进入 Ground。请检查错误提示后重试。";
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- GROUND ---------------- */
  function renderGround() {
    const snap = currentSnapshot();
    const srcBox = $("#groundSources");
    const sumBox = $("#groundSummary");
    const gapBox = $("#groundGaps");
    const noteBox = $("#groundNote");
    const count = $("#groundSourceCount");
    const liveGap = $("#groundLiveGap");
    const nextBtn = $("#btnGroundNext");
    const reason = $("#groundNextReason");

    if (!snap) {
      liveGap.hidden = false;
      liveGap.querySelector("#groundLiveGapText").textContent = "还没有创建任务。请先在 Define 开始探索。";
      sumBox.innerHTML = '<p class="wb-muted">尚无任务。</p>';
      gapBox.innerHTML = '<li class="wb-muted">暂无缺口信息。</li>';
      srcBox.innerHTML = '<p class="wb-muted">暂无来源。</p>';
      count.textContent = "0 条";
      nextBtn.disabled = true;
      reason.hidden = false; reason.textContent = "需要先创建任务。";
      return;
    }

    const ground = snap.ground;
    const sources = (ground && ground.sources) || [];
    if (!ground) {
      const realGaps = snap.ground_gaps || [];
      const emptyOutcome = realGaps.length > 0 || Boolean(snap.ground_note);
      liveGap.hidden = false;
      liveGap.querySelector("#groundLiveGapText").textContent = emptyOutcome
        ? "Ground 检索未产生可用证据：任务保持 GROUND，未伪造证据包。真实缺口见下方，Plan 无法开始。"
        : "后端 Story Task 尚未回填 EvidencePack：当前阶段为 " + (snap.workflow.stage || "GROUND") +
          "，证据状态 " + (snap.workflow.evidence_status || "NOT_EVALUATED") + "。这是真实缺口，不补假数据。";
      sumBox.innerHTML = emptyOutcome
        ? "<p>" + U.esc(snap.ground_note || "Ground 检索未产生可用证据。") + "</p>"
        : '<p class="wb-muted">真实 Ground 检索服务尚未接入，因此没有知识摘要。</p>';
      gapBox.innerHTML = emptyOutcome && realGaps.length
        ? realGaps.map(function (g) { return "<li>" + U.esc(g) + "</li>"; }).join("")
        : (emptyOutcome
          ? '<li>Ground 检索未产生可用证据。</li>'
          : '<li>缺少 EvidencePack 回填：Plan 阶段将无法保存方案（后端会拒绝）。</li>');
      srcBox.innerHTML = '<p class="wb-muted">没有真实来源。LIVE 模式不会用演示资料代替。</p>';
      count.textContent = "0 条";
      nextBtn.disabled = true;
      reason.hidden = false;
      reason.textContent = emptyOutcome
        ? "Ground 检索未产生可用证据：请补充主题关键词或参考资料后新建任务。"
        : "后端未回填 Ground 结果，Plan 会因缺少 Ground summary 被拒绝。";
      noteBox.textContent = emptyOutcome ? "" : "";
      return;
    }

    liveGap.hidden = true;
    sumBox.innerHTML = "<p>" + U.esc(ground.summary || ground.retrieval_note || "无摘要。") + "</p>";
    const gaps = ground.gaps || ground.evidence_gaps || [];
    gapBox.innerHTML = gaps.length
      ? gaps.map(function (g) { return "<li>" + U.esc(g) + "</li>"; }).join("")
      : '<li class="wb-muted">未报告缺口。</li>';
    noteBox.textContent = ground.note || "";
    count.textContent = sources.length + " 条";

    if (!sources.length) {
      srcBox.innerHTML = '<p class="wb-muted">Ground 未返回来源条目。</p>';
    } else {
      srcBox.innerHTML = sources.map(function (src) {
        const statusClass = { ok: "is-ok", warn: "is-warn", pending: "is-idle", failed: "is-bad" }[src.status] || "is-idle";
        const statusText = { ok: "已获得资料", warn: "需要补充资料", pending: "资料来源待确认", failed: "检索失败" }[src.status] || "待确认";
        const demoTag = src.source_type === "demo" ? '<span class="wb-tag is-warn">DEMO</span>' : "";
        const rawRef = String(src.url || src.uri || "");
        const href = U.safeHttpUrl(rawRef);
        const refHtml = rawRef
          ? (href
            ? '<a href="' + U.esc(href) + '" target="_blank" rel="noopener noreferrer">' + U.esc(rawRef) + "</a>"
            : '<span class="src-plain">' + U.esc(rawRef) + "</span>")
          : "";
        return '<article class="wb-source">' +
          "<h3>" + U.esc(src.title) + "</h3>" +
          '<div class="wb-src-meta">' + demoTag +
          "<span>" + U.esc(src.institution || src.source_id || "未知机构") + "</span>" +
          '<span class="wb-tag ' + statusClass + '">' + statusText + "</span></div>" +
          "<p>" + U.esc(src.summary || "") + "</p>" +
          (src.knowledge_point ? '<div class="wb-src-meta"><span>知识点：' + U.esc(src.knowledge_point) + "</span></div>" : "") +
          refHtml +
          "</article>";
      }).join("");
    }

    const canPlan = Boolean(APP.mode === "demo" ? ground : ground);
    nextBtn.disabled = !canPlan;
    reason.hidden = canPlan;
    if (!canPlan) reason.textContent = "Ground 结果缺失，无法进入 Plan。";
  }

  function bindGround() {
    $("#btnRefreshGround").addEventListener("click", refreshGround);
    $("#btnGroundNext").addEventListener("click", function () {
      if (APP.mode === "demo") {
        global.WB.demo.goPlan();
        renderShell();
        setView("PLAN");
      } else {
        setView("PLAN");
        U.toast("Plan 阶段需要真实 Ground 结果；当前后端尚未回填。", "bad");
      }
    });
  }

  async function refreshGround() {
    const btn = $("#btnRefreshGround");
    U.setLoading(btn, true);
    try {
      if (APP.mode === "demo") {
        await U.sleep(300);
        renderGround();
        U.toast("演示资料已刷新（本地数据，无网络请求）");
        return;
      }
      if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
      const res = await global.WB.storyApi.getTask(APP.live.taskId);
      if (!res.ok) { U.toast(U.describeError(res.error), "bad"); return; }
      APP.live.snapshot = res.data;
      renderShell();
      renderGround();
      U.toast("已读取后端最新状态");
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- PLAN ---------------- */
  function renderPlan() {
    renderGateB();  // pure panel rendering; never triggers the check itself
    const snap = currentSnapshot();
    const list = $("#planDirections");
    const preview = $("#planPreview");
    const meta = $("#planMeta");
    const chat = $("#planChat");
    const liveGap = $("#planLiveGap");
    const confirmBtn = $("#btnOpenConfirm");
    const hint = $("#confirmHint");
    const count = $("#planDirectionCount");
    const pending = $("#planPendingFlag");
    const versionBadge = $("#planVersionBadge");

    if (!snap) {
      liveGap.hidden = false;
      list.innerHTML = '<p class="wb-muted">还没有任务。</p>';
      preview.innerHTML = '<p class="wb-muted">先创建任务。</p>';
      confirmBtn.disabled = true;
      hint.textContent = "需要先创建任务并完成 Ground。";
      count.textContent = "0 个";
      versionBadge.textContent = "v0";
      return;
    }

    const isDemo = APP.mode === "demo";
    const rawDirections = isDemo
      ? (snap.ground && snap.ground.directions) || getDemoDirections()
      : (APP.live.candidates || []);
    count.textContent = rawDirections.length + " 个";
    const genBtn = $("#btnGeneratePlan");
    genBtn.hidden = isDemo || !APP.live.taskId || Boolean(snap.plan);

    liveGap.hidden = isDemo || Boolean(snap.plan) || rawDirections.length > 0;
    if (!isDemo && !snap.plan && !rawDirections.length) {
      list.innerHTML = '<p class="wb-muted">还没有方向。点击「生成故事方向」：真实模型会基于已回填的 Ground 证据生成 2–3 个候选方向；不会伪造方向。</p>';
    } else if (!rawDirections.length) {
      list.innerHTML = '<p class="wb-muted">暂无方向。</p>';
    } else {
      const selectedKey = (APP.mode === "demo") ? global.WB.demo.getState().selectedDirection : null;
      const cards = isDemo ? rawDirections : rawDirections.map(function (c, i) {
        const p = c.plan || {};
        const evUnion = [];
        (p.sections || []).forEach(function (s) {
          (s.evidence_ids || []).forEach(function (id) {
            if (evUnion.indexOf(id) < 0) evUnion.push(id);
          });
        });
        return {
          key: "c" + i, label: "方向 " + (i + 1),
          title: p.title || "", idea: p.central_message || "",
          angle: c.angle || p.title || "",
          content: (p.sections || []).map(function (s) { return s.title; }).join(" → "),
          audience_note: "",
          evidence_ids: evUnion,
          gaps: p.evidence_gaps || [],
        };
      });
      list.innerHTML = cards.map(function (d) {
        const sel = selectedKey === d.key ? " is-selected" : "";
        return '<article class="wb-direction' + sel + '">' +
          '<h3><span>' + U.esc(d.title) + '</span><span class="wb-dir-key">' + U.esc(d.label || d.key) + "</span></h3>" +
          "<p>" + U.esc(d.idea) + "</p>" +
          "<dl><dt>叙事切入</dt><dd>" + U.esc(d.angle) + "</dd>" +
          "<dt>拟讲内容</dt><dd>" + U.esc(d.content) + "</dd>" +
          "<dt>受众解释</dt><dd>" + U.esc(d.audience_note) + "</dd>" +
          "<dt>关联证据</dt><dd>" + U.esc((d.evidence_ids || []).join("、") || "无") + "</dd>" +
          "<dt>证据缺口</dt><dd>" + U.esc((d.gaps || []).join("；") || "无") + "</dd></dl>" +
          '<button type="button" class="wb-secondary" data-choose="' + U.esc(d.key) + '">选择这个方向</button>' +
          "</article>";
      }).join("");
      $$("#planDirections [data-choose]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const key = btn.getAttribute("data-choose");
          if (isDemo) chooseDirection(key);
          else chooseCandidate(key);
        });
      });
    }

    const plan = snap.plan;
    versionBadge.textContent = "v" + (snap.workflow.plan_revision || (plan && plan.version) || 0);
    pending.hidden = !snap.plan_update_pending;
    if (!plan) {
      preview.innerHTML = '<p class="wb-muted">选择一个故事方向后显示方案。</p>';
      meta.innerHTML = "";
    } else {
      preview.innerHTML =
        "<p><strong>" + U.esc(plan.title) + "</strong></p>" +
        "<p>" + U.esc(plan.central_message || "") + "</p>" +
        "<ul>" + (plan.sections || []).map(function (s) {
          return "<li><strong>" + U.esc(s.title) + "</strong> — " + U.esc(s.purpose || "") +
            (s.fact_gaps && s.fact_gaps.length ? '<br><small class="wb-muted">缺口：' + U.esc(s.fact_gaps.join("；")) + "</small>" : "") + "</li>";
        }).join("") + "</ul>";
      meta.innerHTML =
        '<span class="wb-tag is-idle">角度：' + U.esc((plan.selected_angles || []).join("、") || "—") + "</span>" +
        '<span class="wb-tag is-idle">状态：' + U.esc(plan.planning_status || "DRAFT") + "</span>" +
        ((plan.evidence_gaps || []).length ? '<span class="wb-tag is-warn">缺口 ' + plan.evidence_gaps.length + " 项</span>" : "");
      if (!isDemo && snap.plan) {
        preview.innerHTML += '<p class="wb-help">该方案由后端存储；本页面不会替它生成内容。</p>';
      }
    }

    const fb = snap.feedback || [];
    chat.innerHTML = fb.length
      ? fb.map(function (f, i) {
        return '<div class="wb-chat-msg is-user">' + U.esc(f) + "<small>反馈 #" + (i + 1) +
          (isDemo ? " · 演示器已据此改写方案" : " · 已记录，旧方案失效，需真实规划服务产出新方案") + "</small></div>";
      }).join("")
      : '<p class="wb-muted">还没有反馈。用一句话说明你希望怎么改。</p>';

    const confirmed = isDemo
      ? (snap.gates && snap.gates.A && snap.gates.A.status === "pass")
      : Boolean(snap.joint_confirmed);
    const canConfirm = Boolean(plan) && !snap.plan_update_pending && !confirmed;
    confirmBtn.disabled = !canConfirm;
    hint.textContent = !plan
      ? (isDemo ? "先选择一个故事方向。" : "先生成并选择一个方向（真实模型输出），才能确认。")
      : snap.plan_update_pending ? "方案待重规划，不能确认。"
        : confirmed ? "本版本已确认；再次修改需要重新确认。" : "确认后锁定本次 Define 决策与 Plan 版本，并自动运行一次证据检查（Gate B）。";
    fillConfirmDefaults(snap);
  }

  function getDemoDirections() {
    return global.WB.demo.getState().directions;
  }

  function chooseDirection(key) {
    if (APP.mode !== "demo") { U.toast("LIVE 模式没有本地方向可选择", "bad"); return; }
    global.WB.demo.selectDirection(key);
    renderShell();
    renderPlan();
    U.toast("已选择方向 " + key + "，方案版本已更新");
  }

  /* P0-2: LIVE generation & candidate selection -------------------------- */

  async function generatePlan() {
    if (APP.mode === "demo") { U.toast("演示模式使用本地方向，无需生成", "bad"); return; }
    if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
    const btn = $("#btnGeneratePlan");
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.generatePlanCandidates(APP.live.taskId);
      if (!res.ok) {
        U.toast("生成失败：" + U.describeError(res.error), "bad");
        return;
      }
      APP.live.candidates = (res.data && res.data.candidates) || [];
      if (!APP.live.candidates.length) {
        U.toast("模型没有返回可用方向", "bad");
      }
      renderPlan();
    } finally {
      U.setLoading(btn, false);
    }
  }

  async function chooseCandidate(key) {
    const index = Number(key);
    const cand = (APP.live.candidates || [])[index];
    if (!cand || !APP.live.taskId) {
      U.toast("候选方向已过期，请重新生成", "bad");
      return;
    }
    const res = await global.WB.storyApi.submitPlan(APP.live.taskId, cand.plan);
    if (!res.ok) { U.toast("方案保存失败：" + U.describeError(res.error), "bad"); return; }
    APP.live.snapshot = res.data;
    APP.live.candidates = [];
    // New Plan revision: any previous Gate B verdict belongs to the old one.
    APP.live.gateBResult = null;
    APP.live.gateBError = null;
    renderShell();
    renderPlan();
    const rev = APP.live.snapshot && APP.live.snapshot.workflow
      ? APP.live.snapshot.workflow.plan_revision : "?";
    U.toast("方向已保存为方案 v" + rev + "；确认前可继续修改。");
  }

  function fillConfirmDefaults(snap) {
    const t = snap.task || {};
    const set = function (id, value) {
      const elx = $(id);
      if (elx && !elx.value) elx.value = value || "";
    };
    set("#confAudience", t.audience);
    set("#confGenre", t.genre);
    set("#confLanguage", t.language);
    set("#confPlatform", U.platformToUi(t.platform));
  }

  function bindPlan() {
    $("#btnDefineCheck").addEventListener("click", function () {
      const body = $("#defineCheckBody");
      const open = body.hidden;
      body.hidden = !open;
      this.setAttribute("aria-expanded", open ? "true" : "false");
    });
    $("#btnSendFeedback").addEventListener("click", sendFeedback);
    $("#btnGeneratePlan").addEventListener("click", generatePlan);
    $("#btnOpenConfirm").addEventListener("click", openConfirmModal);
    $("#btnCloseConfirm").addEventListener("click", function () { toggleConfirm(false); });
    $("#btnCancelConfirm").addEventListener("click", function () { toggleConfirm(false); });
    $("#btnSubmitConfirm").addEventListener("click", submitConfirm);
    $("#btnGateBRefresh").addEventListener("click", refreshGateBStatus);
    $("#btnGateBEnterCreate").addEventListener("click", gateBEnterCreate);
    $$(".wb-modal").forEach(function (m) {
      m.addEventListener("click", function (e) { if (e.target === m) toggleConfirm(false); });
    });
  }

  async function sendFeedback() {
    const box = $("#feedbackInput");
    const text = box.value.trim();
    if (!text) { U.toast("先写一句修改意见", "bad"); box.focus(); return; }
    const btn = $("#btnSendFeedback");
    U.setLoading(btn, true);
    try {
      if (APP.mode === "demo") {
        await global.WB.demo.applyFeedback(text);
        box.value = "";
        renderShell();
        renderPlan();
        U.toast("演示方案已更新（版本号已变化）");
      } else {
        if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
        const res = await global.WB.storyApi.sendFeedback(APP.live.taskId, text);
        if (!res.ok) { U.toast("反馈提交失败：" + U.describeError(res.error), "bad"); return; }
        APP.live.snapshot = res.data.task || APP.live.snapshot;
        box.value = "";
        // The old Plan is invalidated; a previous Gate B verdict is stale.
        APP.live.gateBResult = null;
        APP.live.gateBError = null;
        renderShell();
        renderPlan();
        const rev = res.data.plan_revision || {};
        if (rev.status === "SUCCEEDED") {
          U.toast("真实模型已生成新方案 v" + rev.plan_version + "；旧方案已失效，需重新确认 Gate A。");
        } else if (rev.status === "FAILED") {
          U.toast("反馈已记录，但模型修订失败：" + (rev.message || rev.code || "未知原因") + "（旧方案保持失效）", "bad");
        } else {
          U.toast("反馈已记录；当前没有旧方案可修订。", "bad");
        }
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  function openConfirmModal() {
    const snap = currentSnapshot();
    if (!snap || !snap.plan) { U.toast("还没有可确认的方案", "bad"); return; }
    const conf = collectConfirmation();
    if (!conf.audience || !conf.genre || !conf.language) {
      U.toast("先在「确认传播任务设置」里填写受众、内容形式与语言", "bad");
      $("#btnDefineCheck").setAttribute("aria-expanded", "true");
      $("#defineCheckBody").hidden = false;
      return;
    }
    toggleConfirm(true);
  }

  function toggleConfirm(open, message) {
    const modal = $("#confirmModal");
    if (open) {
      const snap = currentSnapshot();
      const t = snap.task || {};
      // Show what the user just filled in, not the older snapshot values
      // (the confirmation is only persisted after the modal is submitted).
      const conf = collectConfirmation();
      $("#confirmDefineSummary").innerHTML = [
        "<dt>主题</dt><dd>" + U.esc(t.topic || "—") + "</dd>",
        "<dt>受众</dt><dd>" + U.esc(conf.audience || t.audience || "未填写") + "</dd>",
        "<dt>内容形式</dt><dd>" + U.esc(conf.genre || t.genre || "未选择") + "</dd>",
        "<dt>语言</dt><dd>" + U.esc(conf.language || t.language || "未选择") + "</dd>",
        "<dt>平台</dt><dd>" + U.esc(U.platformLabel(conf.platform || t.platform) || "未选择") + "</dd>",
      ].join("");
      const plan = snap.plan;
      $("#confirmPlanSummary").innerHTML = plan
        ? "<p><strong>" + U.esc(plan.title) + "</strong>（v" + U.esc(plan.version || 0) + "）</p><p>" +
        U.esc(plan.central_message) + "</p><ul>" +
        (plan.sections || []).map(function (s) { return "<li>" + U.esc(s.title) + "</li>"; }).join("") + "</ul>"
        : '<p class="wb-muted">没有方案。</p>';
      $("#confirmError").hidden = true;
    }
    modal.hidden = !open;
    APP.ui.modal = open;
  }

  function collectConfirmation() {
    return {
      audience: $("#confAudience").value.trim(),
      genre: $("#confGenre").value,
      language: $("#confLanguage").value,
      platform: $("#confPlatform").value || null,
      audience_knowledge: $("#confKnowledge").value || "unknown",
      user_requirements: $("#confRequirements").value.trim(),
    };
  }

  async function submitConfirm() {
    const conf = collectConfirmation();
    const errBox = $("#confirmError");
    errBox.hidden = true;
    if (!conf.audience) { errBox.textContent = "请填写目标受众。"; errBox.hidden = false; return; }
    if (!conf.genre) { errBox.textContent = "请主动选择内容形式（不会自动识别）。"; errBox.hidden = false; return; }
    if (!conf.language) { errBox.textContent = "请选择目标语言。"; errBox.hidden = false; return; }
    const btn = $("#btnSubmitConfirm");
    let autoGateBTaskId = null;
    U.setLoading(btn, true);
    try {
      if (APP.mode === "demo") {
        try {
          await global.WB.demo.confirm(conf);
        } catch (err) {
          errBox.textContent = err.message;
          errBox.hidden = false;
          return;
        }
        toggleConfirm(false);
        renderShell();
        renderPlan();
        U.toast("Gate A 已通过（DEMO 模拟）");
      } else {
        if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
        const res = await global.WB.storyApi.confirm(APP.live.taskId, conf);
        if (!res.ok) {
          errBox.textContent = (res.error.gate ? "Gate " + res.error.gate + "：" : "") + res.error.message;
          errBox.hidden = false;
          return;
        }
        APP.live.snapshot = res.data;
        APP.live.gateBResult = null;
        APP.live.gateBError = null;
        toggleConfirm(false);
        renderShell();
        renderPlan();
        autoGateBTaskId = APP.live.taskId;
        U.toast("Gate A 已确认，正在自动审查证据");
      }
    } finally {
      U.setLoading(btn, false);
    }
    // P0-2: the Gate B evidence check starts automatically exactly once per
    // successful LIVE Gate A confirmation — no manual button, no retry here.
    if (
      autoGateBTaskId &&
      APP.mode === "live" &&
      APP.live.taskId === autoGateBTaskId
    ) {
      await runGateBAfterConfirm(autoGateBTaskId);
    }
  }

  /* ---------------- Gate B (auto check after Gate A confirm) ---------------- */

  /* Map a failed gate-b/check attempt to a fixed, honest user-facing text.
     Never fabricates a pass; network timeouts stay explicitly uncertain. */
  function gateBErrorText(error) {
    if (!error) return "证据检查未完成。";
    /* gateCode = backend business code (MODEL_OUTPUT_INVALID, ...);
       error.code keeps meaning the HTTP status (409/503/...). */
    const code = String(error.gateCode == null ? "" : error.gateCode);
    const status = error.status;
    if (code === "NETWORK" || status === 0) {
      return String(error.message || "").indexOf("超时") >= 0
        ? "检查结果暂不确定，请先刷新状态，不要重复提交。"
        : "网络连接失败，请稍后点击「刷新检查状态」。";
    }
    if (code === "GATE_B_LIVE_DISABLED") return "当前环境尚未启用真实模型评估。";
    if (code === "MODEL_OUTPUT_INVALID") return "证据检查未能得出有效结论，本次未通过门禁。";
    if (code === "MODEL_UNAVAILABLE" || code === "MODEL_CALL_FAILED") {
      return "可信评估模型当前不可用，本次未产生任何结论。";
    }
    if (code === "EVALUATION_IN_PROGRESS") return "该任务的证据检查正在进行中，请稍后刷新状态查看。";
    if (code === "ALREADY_EVALUATED") return "当前方案已完成证据检查，请点击「刷新检查状态」查看结论。";
    if (code === "GATE_A_REQUIRED" || code === "STAGE_INVALID" || code === "PLAN_MISSING") {
      return "请先确认传播任务与故事方案。";
    }
    if (code === "STALE_PLAN" || code === "PLAN_UPDATE_PENDING" || code === "STALE_EVIDENCE_PACK") {
      return "方案已发生变化，旧结论不会写入；请基于最新方案重新完成确认。";
    }
    if (code === "PLAN_CONTEXT_INVALID") return "方案与证据包引用不一致，请重新生成方案。";
    if (status === 503) return "评估服务暂不可用（503），本次未产生任何结论。";
    if (status === 409) return "工作流状态冲突（409）：" + (error.message || "");
    return error.message || "证据检查未完成。";
  }

  /* Strict binding: a Gate B result may only be displayed when it provably
     belongs to the CURRENT server snapshot — same task, same Plan revision,
     same EvidencePack, and the server itself has recorded the verdict for
     exactly this revision. Any missing/mismatched field fails closed. */
  function gateBResultMatchesSnapshot(result, snap) {
    if (!result || !snap || !snap.task ||
        !snap.workflow || !snap.ground) {
      return false;
    }

    const wf = snap.workflow;
    const packId = snap.ground.evidence_pack_id;

    return Boolean(
      packId &&
      result.task_id === snap.task.task_id &&
      Number(result.plan_revision) === Number(wf.plan_revision) &&
      Number(wf.evidence_checked_revision) ===
        Number(wf.plan_revision) &&
      result.evidence_pack_id === packId &&
      result.evidence_status === wf.evidence_status &&
      wf.evidence_status !== "NOT_EVALUATED"
    );
  }

  /* Render the validated check response (only ever a server response). */
  function gateBDetailHtml(r) {
    const sup = {
      DIRECT_SUPPORT: "直接支持",
      INDIRECT_INFERENCE: "推断支持（基于当前证据的推断，不等于事实已被证明）",
      UNSUPPORTED: "无证据支持",
      CONTRADICTED: "存在相反证据",
    };
    const line = function (label, v) {
      if (!v) return "";
      const t = sup[v.support_type] || v.support_type || "—";
      const ev = (v.evidence_ids || []).join("、");
      return "<li><strong>" + U.esc(label) + "</strong>：" + U.esc(t) +
        (v.critical_gap ? "（关键缺口）" : "") +
        (ev ? " · 证据：" + U.esc(ev) : "") + "</li>";
    };
    const items = [line("中心信息", r.central_message)];
    (r.sections || []).forEach(function (s) {
      items.push(line("段落 " + (s.index != null ? s.index : "?") + " · " + (s.title || ""), s));
    });
    const gapItems = (r.gaps || []).map(function (g) {
      return "<li>" + U.esc(g.id || "") + "：" + U.esc(g.blocks_create ? "阻断本次内容生成" : "不阻断") +
        (g.reason ? " — " + U.esc(g.reason) : "") + "</li>";
    });
    return "<p>以下为本次可信评估对方案各部分的支持判断：</p><ul>" + items.join("") + "</ul>" +
      (gapItems.length ? "<p>缺口判断：</p><ul>" + gapItems.join("") + "</ul>" : "");
  }

  /* Pure rendering of the Plan-page Gate B panel. Never triggers the check. */
  function renderGateB() {
    const panel = $("#gateBPanel");
    if (!panel) return;
    const badge = $("#gateBStatusBadge");
    const progress = $("#gateBProgress");
    const instruction = $("#gateBInstruction");
    const details = $("#gateBDetails");
    const errBox = $("#gateBError");
    const refreshBtn = $("#btnGateBRefresh");
    const enterBtn = $("#btnGateBEnterCreate");

    if (APP.mode !== "live" || !APP.live.taskId || !APP.live.snapshot) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;

    const snap = APP.live.snapshot;
    const wf = snap.workflow || {};
    const gates = wf.gates || {};
    const gateAPassed = Boolean(snap.joint_confirmed) &&
      gates.A && ["approved", "passed"].indexOf(String(gates.A.decision || "").toLowerCase()) >= 0;
    const ev = wf.evidence_status || "NOT_EVALUATED";
    /* Passed means exactly what the left gate rail means: the shared trusted
       rule over server state (SUFFICIENT + system Gate B + current revision). */
    const gateBPassed = isCurrentTrustedGateBPass(wf);
    /* SUFFICIENT without a matching passed gate record is an inconsistency:
       show it honestly and keep Create disabled. */
    const gateBInconsistent = !gateBPassed && ev === "SUFFICIENT";
    const inFlight = APP.live.gateBInFlight;

    panel.setAttribute("aria-busy", inFlight ? "true" : "false");

    let badgeText = "未评估";
    let badgeCls = "is-idle";
    if (inFlight) { badgeText = "检查中"; badgeCls = "is-warn"; }
    else if (gateBPassed) { badgeText = "SUFFICIENT"; badgeCls = "is-ok"; }
    else if (ev !== "NOT_EVALUATED") { badgeText = ev; badgeCls = "is-bad"; }
    badge.className = "wb-tag " + badgeCls;
    badge.textContent = badgeText;

    if (inFlight) progress.textContent = "正在审查当前方案的证据，请稍候……";
    else if (!gateAPassed) progress.textContent = "请先确认传播任务与故事方案。";
    else if (gateBInconsistent) progress.textContent = "服务器证据状态与门禁记录不一致，请刷新状态。";
    else if (gateBPassed) progress.textContent = "当前方案的证据支持检查已通过，可进入 Create。";
    else if (ev === "PARTIAL") progress.textContent = "部分内容缺少证据支持，请修改方案。";
    else if (ev === "MISSING_CRITICAL") progress.textContent = "存在关键证据缺口，需要修改方案或补充资料。";
    else if (ev === "CONFLICT") progress.textContent = "发现相互矛盾的证据，请核对方案。";
    else progress.textContent = "等待证据检查。";

    instruction.hidden = false;
    instruction.textContent = inFlight
      ? "本次检查在 Gate A 确认后由系统自动运行一次；请勿重复提交。"
      : (ev === "NOT_EVALUATED" && !APP.live.gateBError
        ? "确认任务与故事方案后，系统会自动运行一次证据检查。"
        : "「刷新检查状态」只读取服务器最新状态，不会再次调用模型。");

    errBox.hidden = !APP.live.gateBError;
    if (APP.live.gateBError) errBox.textContent = APP.live.gateBError;

    // Show details only when they provably belong to the CURRENT server
    // snapshot (task id, plan revision, pack id, and recorded verdict all match).
    const r = APP.live.gateBResult;
    const detailFresh = gateBResultMatchesSnapshot(r, snap);
    details.hidden = !detailFresh;
    details.innerHTML = detailFresh ? gateBDetailHtml(r) : "";

    refreshBtn.disabled = inFlight || !APP.live.taskId;
    enterBtn.disabled = !(gateAPassed && gateBPassed && !inFlight && wf.stage === "PLAN");
  }

  function gateBPreconditionsMet(expectedTaskId) {
    if (APP.mode !== "live") return false;
    if (!expectedTaskId || APP.live.taskId !== expectedTaskId) return false;
    if (APP.live.gateBInFlight) return false;
    const snap = APP.live.snapshot;
    if (!snap || !snap.workflow || !snap.plan) return false;
    if (snap.workflow.stage !== "PLAN") return false;
    if (snap.joint_confirmed !== true) return false;
    if (snap.plan_update_pending === true) return false;
    const gates = snap.workflow.gates || {};
    if (!gates.A || ["approved", "passed"].indexOf(String(gates.A.decision || "").toLowerCase()) < 0) return false;
    if (snap.workflow.evidence_status !== "NOT_EVALUATED") return false;
    return true;
  }

  /* P0-2: Gate B automatic check after a successful LIVE Gate A confirmation.
     Exactly one POST per call; on any outcome the server state is read back
     via GET (a timed-out POST may still have completed server-side), and the
     panel always reflects the server truth — never a local pass verdict. */
  async function runGateBAfterConfirm(expectedTaskId) {
    if (!gateBPreconditionsMet(expectedTaskId)) return;
    const snapAtStart = APP.live.snapshot;
    const expectedRevision = snapAtStart.workflow.plan_revision;
    const expectedPackId = snapAtStart.ground && snapAtStart.ground.evidence_pack_id
      ? snapAtStart.ground.evidence_pack_id : null;

    APP.live.gateBInFlight = true;
    APP.live.gateBError = null;
    APP.live.gateBResult = null;
    renderGateB();

    try {
      // Exactly one POST — no automatic retry on any failure path.
      let post;

      try {
        post = await global.WB.storyApi.gateBCheck(expectedTaskId);
      } catch (err) {
        post = {
          ok: false,
          error: {
            code: "NETWORK",
            status: 0,
            message: "证据检查请求中断，结果尚不确定。"
          }
        };
      }

      // Always read the server truth back, even after a failed POST: a
      // timed-out request may still have completed server-side.
      let back;

      try {
        back = await global.WB.storyApi.getTask(expectedTaskId);
      } catch (err) {
        back = { ok: false };
      }

      if (
        APP.mode !== "live" ||
        APP.live.taskId !== expectedTaskId
      ) {
        return;
      }

      if (!back || !back.ok || !back.data) {
        APP.live.gateBResult = null;
        APP.live.gateBError =
          "检查请求已结束，但尚未成功读取服务器状态。" +
          "请点击「刷新检查状态」，不要重复提交。";
        return;
      }

      const latest = back.data;

      if (
        !latest.task ||
        latest.task.task_id !== expectedTaskId ||
        !latest.workflow
      ) {
        APP.live.gateBResult = null;
        APP.live.gateBError =
          "服务器返回的任务信息不一致，请刷新状态。";
        return;
      }

      APP.live.snapshot = latest;

      const sameTarget = Boolean(
        Number(latest.workflow.plan_revision) ===
          Number(expectedRevision) &&
        latest.ground &&
        latest.ground.evidence_pack_id === expectedPackId
      );

      const postDetailValid = Boolean(
        post.ok &&
        sameTarget &&
        gateBResultMatchesSnapshot(post.data, latest)
      );

      APP.live.gateBResult =
        postDetailValid ? post.data : null;

      if (post.ok) {
        if (postDetailValid) {
          APP.live.gateBError = null;
          U.toast(
            "Gate B 检查完成：" +
            latest.workflow.evidence_status
          );
        } else {
          APP.live.gateBError =
            "评估明细与当前服务器状态不一致，" +
            "本页面不会展示过期结果。";
        }
      } else {
        const serverEvaluated = Boolean(
          sameTarget &&
          latest.workflow.evidence_status &&
          latest.workflow.evidence_status !== "NOT_EVALUATED" &&
          Number(latest.workflow.evidence_checked_revision) ===
            Number(expectedRevision)
        );

        if (serverEvaluated) {
          // POST failed (e.g. browser timeout) but the backend finished and
          // wrote a trusted verdict for this revision; the server state wins.
          APP.live.gateBError = null;
          U.toast("证据检查已完成，已读取服务器结论。");
        } else {
          APP.live.gateBError = gateBErrorText(post.error);
        }
      }
    } catch (err) {
      APP.live.gateBError = "暂时无法确认检查结果，请刷新状态。不要重复提交。";
    } finally {
      APP.live.gateBInFlight = false;
      renderShell();
      renderPlan();
      renderCreate();
    }
  }

  /* Refresh button: GET only. Never POSTs, never calls the model. */
  async function refreshGateBStatus() {
    if (APP.mode !== "live" || !APP.live.taskId) return;
    if (APP.live.gateBInFlight) { U.toast("检查正在进行，请稍候。", "bad"); return; }
    const btn = $("#btnGateBRefresh");
    const expectedTaskId = APP.live.taskId;
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.getTask(expectedTaskId);
      // A stale async response for another task must never overwrite this one.
      if (APP.mode !== "live" || APP.live.taskId !== expectedTaskId) return;
      if (!res.ok) {
        U.toast("刷新失败：" + (res.error ? U.describeError(res.error) : "未知错误"), "bad");
        return;
      }
      APP.live.snapshot = res.data;
      // Cached details bound to an older revision/pack must not survive a refresh.
      if (APP.live.gateBResult && !gateBResultMatchesSnapshot(APP.live.gateBResult, APP.live.snapshot)) {
        APP.live.gateBResult = null;
      }
      renderShell();
      renderPlan();
      renderCreate();
      U.toast("已读取服务器最新状态");
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* Enter Create through the server gate; the panel button never bypasses it. */
  async function gateBEnterCreate() {
    if (APP.mode !== "live" || !APP.live.taskId) return;
    if (APP.live.gateBInFlight) { U.toast("证据检查正在进行，请稍候。", "bad"); return; }
    const btn = $("#btnGateBEnterCreate");
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.enterCreate(APP.live.taskId);
      if (res.ok) {
        APP.live.snapshot = res.data;
        renderShell();
        renderCreate();
        setView("CREATE");
        U.toast("已进入 Create");
      } else {
        APP.live.gateBError = "后端拒绝进入 Create（" + res.error.code + "）：" + res.error.message;
        renderGateB();
        U.toast("后端拒绝进入 Create", "bad");
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- CREATE ---------------- */
  function renderCreate() {
    const snap = currentSnapshot();
    const banner = $("#createGateB");
    const bannerText = $("#createGateBText");
    const planEcho = $("#createPlanEcho");
    const genBtn = $("#btnGenerate");
    const editor = $("#contentEditor");
    const badge = $("#contentVersionBadge");
    const genStatus = $("#genStatus");
    const note = $("#genAdapterNote");
    const auditBtn = $("#btnGoAudit");
    const auditReason = $("#auditNextReason");

    if (!snap) {
      banner.hidden = false;
      bannerText.textContent = "还没有任务。";
      genBtn.disabled = true;
      auditBtn.disabled = true;
      return;
    }

    const isDemo = APP.mode === "demo";
    planEcho.innerHTML = snap.plan
      ? "<p><strong>" + U.esc(snap.plan.title) + "</strong>（v" + U.esc(snap.plan.version || 0) + "）</p><p>" + U.esc(snap.plan.central_message || "") + "</p>"
      : '<p class="wb-muted">暂无已确认方案。</p>';

    if (isDemo) {
      banner.hidden = true;
      genBtn.disabled = false;
      note.textContent = "Generation Adapter：DEMO 使用本地演示器，产出的内容标注为 DEMO。";
    } else {
      const canCreate = snap.workflow.stage === "CREATE" || snap.workflow.stage === "REVISE_AUDIT" || snap.workflow.stage === "APPROVE";
      banner.hidden = canCreate;
      if (!canCreate) {
        bannerText.textContent = "当前阶段为 " + (snap.workflow.stage || "PLAN") +
          "，证据状态 " + (snap.workflow.evidence_status || "NOT_EVALUATED") +
          "。Gate A + 可信 Gate B 都满足时后端才允许进入 Create。";
      }
      genBtn.disabled = true;
      note.textContent = "Generation Adapter：LIVE 正式生成 Skill 尚未接入，按钮不可用；本页不会调用生成接口，也不会写入内容版本。";
      auditBtn.disabled = true;
      auditReason.hidden = false;
      auditReason.textContent = "没有内容版本，无法进入审计。";
    }

    const content = isDemo ? snap.content : APP.live.content;
    if (content) {
      if (editor.value !== content.text) editor.value = content.text;
      badge.hidden = false;
      badge.textContent = "v" + content.version;
      genStatus.textContent = (content.label || "已生成") + " · 版本 v" + content.version;
      updatePreview(content.text);
      if (isDemo) { auditBtn.disabled = false; auditReason.hidden = true; }
    } else {
      badge.hidden = true;
      genStatus.textContent = APP.live.genStatus || "尚未生成";
    }
    $("#editorMeta").textContent = content && content.savedAt ? "已保存 " + U.fmtTime(content.savedAt) : "未保存";
  }

  function updatePreview(text) {
    const t = text || "";
    const tags = "#SuzhouEmbroidery #Craft";
    const box = $("#mockPreview");
    if (!t) { box.innerHTML = '<p class="wb-muted">生成后显示预览。</p>'; return; }
    box.className = "wb-mock" + (APP.ui.preview === "x" ? " is-x" : "");
    box.innerHTML = APP.ui.preview === "x"
      ? "<p><strong>ChinaStory</strong> <span class=\"wb-muted\">@chinastory</span></p><p>" + U.esc(t) + "</p><p class=\"wb-muted\">" + tags + "</p>"
      : "<p class=\"wb-muted\">chinastory_official</p><p>" + U.esc(t) + "</p><p class=\"wb-muted\">" + tags + "</p>";
  }

  function bindCreate() {
    $("#btnGenerate").addEventListener("click", generateContent);
    $("#btnSaveContent").addEventListener("click", saveContent);
    $("#btnCopyContent").addEventListener("click", copyContent);
    $("#btnGoAudit").addEventListener("click", goAudit);
    $("#btnShowBlockReason").addEventListener("click", showBlockReason);
    $$(".wb-seg-btn[data-preview]").forEach(function (b) {
      b.addEventListener("click", function () {
        APP.ui.preview = b.getAttribute("data-preview");
        $$(".wb-seg-btn[data-preview]").forEach(function (x) { x.classList.toggle("is-active", x === b); });
        const snap = currentSnapshot();
        const content = APP.mode === "demo" ? snap && snap.content : APP.live.content;
        if (content) updatePreview(content.text);
      });
    });
  }

  async function generateContent() {
    const btn = $("#btnGenerate");
    const snap = currentSnapshot();
    U.setLoading(btn, true);
    $("#genStatus").textContent = "生成中…";
    try {
      const request = {
        task_id: snap && snap.task ? snap.task.task_id : null,
        task_context: snap ? snap.task : null,
        plan: snap ? snap.plan : null,
        plan_version: snap && snap.workflow ? snap.workflow.plan_revision : 0,
        evidence_refs: snap && snap.ground && snap.ground.sources ? snap.ground.sources.map(function (s) { return s.id || s.source_id; }) : [],
        genre: snap && snap.task ? snap.task.genre : null,
        language: snap && snap.task ? snap.task.language : null,
        platform: snap && snap.task ? snap.task.platform : null,
        requirements: snap && snap.task ? snap.task.user_requirements : "",
        mode: APP.mode,
      };
      const res = await global.WB.generation.generateContent(request, APP.mode);
      if (res.status === "NOT_CONNECTED") {
        APP.live.genStatus = "NOT_CONNECTED";
        $("#genStatus").textContent = "NOT_CONNECTED · 生成 Skill 待接入";
        U.toast("真实 Generation Skill 尚未接入", "bad");
        return;
      }
      if (res.status !== "SUCCEEDED") {
        $("#genStatus").textContent = "生成失败";
        U.toast("生成失败：" + (res.error || "未知错误"), "bad");
        return;
      }
      if (APP.mode === "demo") {
        renderShell();
        renderCreate();
        U.toast("已生成 DEMO 示例内容");
      } else {
        APP.live.content = { text: res.content, version: 1, label: "真实生成", content_version_id: res.content_version_id };
        renderCreate();
        U.toast("已生成");
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  function saveContent() {
    const text = $("#contentEditor").value;
    if (APP.mode === "demo") {
      global.WB.demo.saveContent(text);
      renderShell();
      renderCreate();
    } else {
      if (!APP.live.content) { U.toast("还没有内容", "bad"); return; }
      APP.live.content = Object.assign({}, APP.live.content, { text: text, savedAt: new Date().toISOString() });
      $("#editorMeta").textContent = "已保存 " + U.fmtTime(APP.live.content.savedAt);
    }
    U.toast("已保存编辑");
  }

  async function copyContent() {
    const text = $("#contentEditor").value;
    if (!text) { U.toast("没有内容", "bad"); return; }
    try {
      await navigator.clipboard.writeText(text);
      U.toast("已复制");
    } catch (e) {
      U.toast("复制失败，请手动选择", "bad");
    }
  }

  async function showBlockReason() {
    if (APP.mode === "demo") { U.toast("DEMO 模式为示例门禁，不涉及真实 Gate B", "bad"); return; }
    if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
    const res = await global.WB.storyApi.enterCreate(APP.live.taskId);
    const banner = $("#createGateB");
    banner.hidden = false;
    if (res.ok) {
      APP.live.snapshot = res.data;
      renderShell();
      renderCreate();
      U.toast("后端已允许进入 Create");
    } else {
      $("#createGateBText").textContent = "后端拒绝（" + res.error.code + "）：" +
        (res.error.gate ? "Gate " + res.error.gate + " · " : "") + res.error.message;
      U.toast("后端拒绝进入 Create", "bad");
    }
  }

  async function goAudit() {
    const snap = currentSnapshot();
    if (APP.mode === "demo") {
      global.WB.demo.getState().stage = "REVISE_AUDIT";
      renderShell();
      setView("REVISE_AUDIT");
      return;
    }
    if (!APP.live.taskId || !APP.live.content) { U.toast("没有内容版本", "bad"); return; }
    setView("REVISE_AUDIT");
  }

  /* ---------------- AUDIT ---------------- */
  function renderAudit() {
    const snap = currentSnapshot();
    const contentBox = $("#auditContent");
    const claimBox = $("#claimList");
    const statusBox = $("#factStatus");
    const evalGrid = $("#evalGrid");
    const issuesBox = $("#evalIssues");
    const notConnected = $("#evalNotConnected");
    const evalSource = $("#evalSource");

    if (!snap) {
      contentBox.innerHTML = '<p class="wb-muted">还没有内容版本。</p>';
      claimBox.innerHTML = "";
      statusBox.innerHTML = '<li class="wb-muted">无核查数据。</li>';
      return;
    }
    const content = APP.mode === "demo" ? snap.content : APP.live.content;
    if (!content) {
      contentBox.innerHTML = '<p class="wb-muted">还没有内容版本。真实流程需要先通过 Gate B 进入 Create。</p>';
      claimBox.innerHTML = "";
      statusBox.innerHTML = "<li><span>Claim 提取</span><b>无内容</b></li>";
      evalGrid.innerHTML = "";
      issuesBox.innerHTML = "";
      notConnected.hidden = false;
      return;
    }
    contentBox.textContent = content.text;
    const claims = APP.mode === "demo" ? snap.claims : [];
    claimBox.innerHTML = claims.length
      ? claims.map(function (c) {
        const label = { EXTRACTED: "已提取", LOCATED: "已定位", BOUND: "已关联证据", VERIFIED: "已核验" }[c.status] || c.status;
        return '<li class="wb-claim"><div>' + U.esc(c.text) + "</div>" +
          '<div class="wb-claim-meta"><code>' + U.esc(c.id) + "</code><span>" + label + "</span>" +
          (c.evidence && c.evidence.length ? "<span>证据：" + U.esc(c.evidence.join("、")) + "</span>" : "<span>无证据引用</span>") +
          "<span>" + U.esc(c.note || "") + "</span></div></li>";
      }).join("")
      : '<li class="wb-muted">LIVE 未返回 Claim 结果（需要内容版本与提取服务）。</li>';

    const counts = claims.reduce(function (acc, c) { acc[c.status] = (acc[c.status] || 0) + 1; return acc; }, {});
    statusBox.innerHTML = [
      "<li><span>Claim 已提取</span><b>" + (counts.EXTRACTED || 0) + "</b></li>",
      "<li><span>原文已定位</span><b>" + (counts.LOCATED || 0) + "</b></li>",
      "<li><span>已关联证据</span><b>" + (counts.BOUND || 0) + "</b></li>",
      "<li><span>证据支持已核验</span><b>0</b></li>",
      "<li><span>尚未核验</span><b>" + claims.length + "</b></li>",
    ].join("");

    const evaluation = APP.mode === "demo" ? snap.evaluation : APP.live.evaluation;
    if (!evaluation) {
      notConnected.hidden = false;
      evalGrid.innerHTML = "";
      issuesBox.innerHTML = "";
      evalSource.textContent = "Evaluation Skill 待接入";
    } else {
      notConnected.hidden = false;
      evalGrid.innerHTML = evaluation.dimensions.map(function (d) {
        return '<div class="wb-eval-dim"><h4>' + U.esc(d.code) + " · " + U.esc(d.name) + "</h4>" +
          '<div class="wb-eval-score">' + U.esc(String(d.score)) + "</div><p>" + U.esc(d.reason) + "</p></div>";
      }).join("");
      issuesBox.innerHTML = (evaluation.issues || []).map(function (i) {
        return '<div class="wb-issue' + (i.level === "bad" ? " is-bad" : "") + '">' + U.esc(i.text) + "</div>";
      }).join("");
      evalSource.textContent = evaluation.source || "示例评价";
    }
  }

  function bindAudit() {
    $("#btnRevise").addEventListener("click", reviseContent);
    $("#btnRunEval").addEventListener("click", runEvaluation);
    $("#btnGoApprove").addEventListener("click", function () {
      if (APP.mode === "demo") {
        global.WB.demo.getState().stage = "APPROVE";
        renderShell();
        setView("APPROVE");
      } else {
        setView("APPROVE");
      }
    });
  }

  async function runEvaluation() {
    const snap = currentSnapshot();
    const btn = $("#btnRunEval");
    const content = APP.mode === "demo" ? snap && snap.content : APP.live.content;
    if (!content) { U.toast("没有内容版本，无法评价", "bad"); return; }
    U.setLoading(btn, true);
    try {
      const request = {
        task_id: snap && snap.task ? snap.task.task_id : null,
        content_version_id: APP.mode === "demo" ? "demo-content-v" + content.version : (content.content_version_id || null),
        content: content.text,
        task_context: snap ? snap.task : null,
        plan: snap ? snap.plan : null,
        mode: APP.mode,
      };
      const res = await global.WB.evaluation.evaluateContent(request, APP.mode);
      if (res.status === "NOT_CONNECTED") {
        if (APP.mode === "demo") { U.toast("DEMO 评价失败", "bad"); return; }
        U.toast("Evaluation Skill 待接入（NOT_CONNECTED）", "bad");
        return;
      }
      if (APP.mode === "demo") {
        renderShell();
        renderAudit();
        U.toast("已生成示例评价（DEMO，非真实 Skill）");
      } else {
        APP.live.evaluation = res;
        renderAudit();
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  async function reviseContent() {
    const instruction = $("#reviseInstruction").value.trim();
    if (!instruction) { U.toast("写一句修改说明", "bad"); return; }
    const btn = $("#btnRevise");
    U.setLoading(btn, true);
    try {
      if (APP.mode === "demo") {
        await global.WB.demo.revise(instruction);
        $("#reviseInstruction").value = "";
        renderShell();
        renderAudit();
        renderCreate();
        U.toast("已生成新版本，旧核查状态不复用");
      } else {
        U.toast("LIVE 修改需要真实版本服务，当前未接入", "bad");
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- APPROVE ---------------- */
  function renderApprove() {
    const snap = currentSnapshot();
    const contentBox = $("#approveContent");
    const summary = $("#approveSummary");
    const gap = $("#approveLiveGap");
    const approveBtn = $("#btnApprove");
    const reason = $("#approveReason");
    const done = $("#approveDone");

    if (!snap) {
      contentBox.innerHTML = '<p class="wb-muted">还没有内容。</p>';
      summary.innerHTML = "<dt>状态</dt><dd>未开始</dd>";
      approveBtn.disabled = true;
      return;
    }
    const content = APP.mode === "demo" ? snap.content : APP.live.content;
    contentBox.textContent = content ? content.text : "还没有内容版本。";

    const plan = snap.plan;
    summary.innerHTML = [
      "<dt>任务</dt><dd>" + U.esc((snap.task && snap.task.topic) || "—") + "</dd>",
      "<dt>方案</dt><dd>" + U.esc(plan ? plan.title + "（v" + plan.version + "）" : "—") + "</dd>",
      "<dt>内容版本</dt><dd>" + U.esc(content ? "v" + content.version : "—") + "</dd>",
      "<dt>事实核查</dt><dd>" + (APP.mode === "demo" ? "示例：4 条 Claim，0 条已核验" : "无真实核查结果") + "</dd>",
      "<dt>内容评价</dt><dd>" + (APP.mode === "demo" ? "示例评价（非真实 Skill）" : "Evaluation Skill 待接入") + "</dd>",
      "<dt>未解决问题</dt><dd>" + (APP.mode === "demo" ? "工时说法缺一手来源；人物细节需真实访谈" : "—") + "</dd>",
      "<dt>Gate C</dt><dd>" + (snap.approved ? "已批准（DEMO）" : "未批准") + "</dd>",
    ].join("");

    if (APP.mode === "demo") {
      gap.hidden = true;
      approveBtn.disabled = !content || Boolean(snap.approved);
      reason.textContent = snap.approved ? "" : "DEMO 模式允许完成模拟审核。";
      done.hidden = !snap.approved;
      if (snap.approved) done.textContent = "DEMO 已完成：六阶段全链路已走通（演示数据）。";
    } else {
      gap.hidden = false;
      approveBtn.disabled = true;
      reason.textContent = "LIVE 不可用：需要真实内容版本、评价记录与 persisted 人工 ACCEPT 绑定。";
      done.hidden = true;
    }
  }

  function bindApprove() {
    $("#btnApprove").addEventListener("click", async function () {
      const btn = $("#btnApprove");
      U.setLoading(btn, true);
      try {
        await global.WB.demo.approve();
        renderShell();
        renderApprove();
        U.toast("已通过 Gate C（DEMO 模拟）");
      } catch (err) {
        U.toast(err.message, "bad");
      } finally {
        U.setLoading(btn, false);
      }
    });
    $("#btnReject").addEventListener("click", function () {
      if (APP.mode !== "demo") { U.toast("LIVE 拒绝需要真实审核记录", "bad"); return; }
      global.WB.demo.reject();
      renderShell();
      renderApprove();
      U.toast("已拒绝（DEMO 模拟）", "bad");
    });
    $("#btnBackRevise").addEventListener("click", function () {
      if (APP.mode === "demo") { global.WB.demo.getState().stage = "REVISE_AUDIT"; renderShell(); }
      setView("REVISE_AUDIT");
    });
  }

  /* ---------------- mode switching ---------------- */
  function syncModeButtons(mode) {
    $$(".wb-mode-btn").forEach(function (b) {
      const on = b.getAttribute("data-mode") === mode;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  function setMode(mode) {
    if (mode === APP.mode) return;
    if (APP.live.gateBInFlight) {
      U.toast("证据检查正在进行，请检查完成后再切换模式。", "bad");
      return;
    }
    if (mode === "demo") {
      const ok = window.confirm("切换到 DEMO 演示模式？\n\n演示数据与真实任务完全隔离：不会写入后端，也不会修改任何门禁状态。已进行的演示进度会保留。");
      if (!ok) return;
      APP.mode = "demo";
      if (!global.WB.demo.state) global.WB.demo.restore();
      const s = global.WB.demo.getState();
      APP.ui.stage = s.stage || "DEFINE";
    } else {
      APP.mode = "live";
      APP.ui.stage = APP.live.snapshot ? APP.live.snapshot.workflow.stage : "DEFINE";
      if (!APP.live.snapshot && APP.live.taskId) restoreLive();
    }
    try { localStorage.setItem("wb.mode", mode); } catch (e) { /* ignore */ }
    syncModeButtons(mode);
    renderShell();
    setView(APP.ui.stage);
    U.toast(mode === "demo" ? "已切换到 DEMO：演示数据，不会写入后端" : "已切换到 LIVE：读取真实接口");
  }

  async function restoreLive() {
    const id = APP.live.taskId || localStorage.getItem("wb.live.taskId");
    if (!id) return;
    APP.live.taskId = id;
    const res = await global.WB.storyApi.getTask(id);
    if (res.ok) {
      APP.live.snapshot = res.data;
      APP.ui.stage = res.data.workflow.stage;
    } else {
      APP.live.snapshot = null;
      localStorage.removeItem("wb.live.taskId");
    }
  }

  /* ---------------- boot ---------------- */
  function bindShell() {
    $$(".wb-stage-item").forEach(function (b) {
      b.addEventListener("click", function () { setView(b.getAttribute("data-stage")); });
    });
    $$(".wb-mode-btn").forEach(function (b) {
      b.addEventListener("click", function () { setMode(b.getAttribute("data-mode")); });
    });
    $("#btnContextToggle").addEventListener("click", function () {
      const shell = document.querySelector(".wb-shell");
      const btn = this;
      if (window.matchMedia("(max-width: 1280px)").matches) {
        const open = !shell.classList.contains("is-ctx-open");
        shell.classList.toggle("is-ctx-open", open);
        $("#drawerScrim").hidden = !open;
        btn.setAttribute("aria-expanded", open ? "true" : "false");
      } else {
        const collapsed = shell.classList.toggle("is-ctx-collapsed");
        btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      }
    });
    $("#drawerScrim").addEventListener("click", function () {
      document.querySelector(".wb-shell").classList.remove("is-ctx-open");
      this.hidden = true;
      $("#btnContextToggle").setAttribute("aria-expanded", "false");
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        if (!$("#confirmModal").hidden) toggleConfirm(false);
        const shell = document.querySelector(".wb-shell");
        if (shell.classList.contains("is-ctx-open")) {
          shell.classList.remove("is-ctx-open");
          $("#drawerScrim").hidden = true;
        }
      }
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
        const stage = APP.ui.stage;
        if (stage === "DEFINE") startExplore();
        if (stage === "PLAN") sendFeedback();
      }
    });
  }

  async function boot() {
    bindShell();
    bindDefine();
    bindGround();
    bindPlan();
    bindCreate();
    bindAudit();
    bindApprove();

    const params = new URLSearchParams(location.search);
    const modeParam = params.get("mode");
    const wantDemo = modeParam === "demo";
    const wantLive = modeParam === "live";
    const fresh = params.get("fresh") === "1";
    let lastMode = "live";
    try { lastMode = localStorage.getItem("wb.mode") || "live"; } catch (e) { /* ignore */ }

    if (wantDemo) {
      // Explicit demo link. ?fresh=1 restarts the walkthrough; otherwise a
      // previous demo session is restored (mode is still clearly DEMO).
      APP.mode = "demo";
      if (fresh || !global.WB.demo.restore()) global.WB.demo.reset();
      APP.ui.stage = global.WB.demo.getState().stage || "DEFINE";
      syncModeButtons("demo");
      if (fresh) {
        // One-shot flag: drop it from the URL so a later reload resumes the
        // walkthrough instead of silently wiping it.
        try {
          const clean = new URL(location.href);
          clean.searchParams.delete("fresh");
          history.replaceState(null, "", clean);
        } catch (e) { /* ignore */ }
      }
    } else if (!wantLive && lastMode === "demo") {
      // The user was in the demo when they reloaded: come back to the same
      // demo stage instead of silently dropping their progress. This is a
      // remembered user choice, never a fallback from a failed LIVE call.
      APP.mode = "demo";
      if (!global.WB.demo.restore()) global.WB.demo.reset();
      APP.ui.stage = global.WB.demo.getState().stage || "DEFINE";
      syncModeButtons("demo");
    } else {
      await restoreLive();
    }
    renderShell();
    setView(APP.ui.stage || "DEFINE");
    renderGround();
    renderPlan();
    renderCreate();
    renderAudit();
    renderApprove();
  }

  global.WB.app = APP;
  document.addEventListener("DOMContentLoaded", boot);
})(window);
