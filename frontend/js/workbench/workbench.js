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
      planRejected: null,   // 最后一次生成 0 候选时的拒因摘要（note + rejected_statuses）
      evidenceIndex: null,  // generate 响应附带的证据索引（ev_id → statement/source），刷新页面后为空
      reviewInFlight: false,  // LIVE planning and candidate review
      evidenceResult: null,     // last validated gate-a/check response (per task/plan/pack)
      evidenceError: null,      // human-readable failure text for the Plan panel
      // S1-5D: formal Create / Evaluation / Fact Lock / Revision state
      // (all values originate from canonical backend responses).
      createData: null,
      activeRole: "target",      // "target" | "master"
      evaluationBundle: null,
      revisionResult: null,
      versions: [],
      createRunning: false,
      evalRunning: false,
      revisionRunning: false,
      createError: null,
      evalError: null,
    },
    ui: { stage: "DEFINE", nav: "studio", preview: "instagram", ctxOpen: false, modal: false, lastEvent: "" },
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

  /* Single source of truth for "Gate A is passed right now". Server state
     only: a SUFFICIENT verdict, a system-decided Gate A record, and a checked
     revision equal to the current Plan revision must all agree. Never infers a
     pass from the local evidenceResult cache. Used by both the left gate rail and
     the Plan-page panel so they can never disagree. */
  function isCurrentTrustedEvidencePass(wf) {
    if (!wf || wf.gate_schema_version !== 2 || !wf.gates) return false;
    const gate = wf.gates.A;
    return Boolean(
      wf.evidence_status === "SUFFICIENT" &&
      gate && gate.gate === "A" &&
      gate.decided_by === "system" &&
      ["passed", "approved"].includes(
        String(gate.decision || "").toLowerCase()
      ) &&
      Number.isInteger(wf.plan_revision) && wf.plan_revision > 0 &&
      Number.isInteger(wf.evidence_checked_revision) &&
      wf.evidence_checked_revision === wf.plan_revision
    );
  }

  function isCurrentJointPass(snap) {
    const wf = snap && snap.workflow;
    const joint = wf && wf.gates && wf.gates.B;
    return Boolean(wf && wf.gate_schema_version === 2 && snap.joint_confirmed === true &&
      joint && joint.gate === "B" && ["human", "user"].includes(joint.decided_by) &&
      ["approved", "passed"].includes(String(joint.decision || "").toLowerCase()) &&
      Number.isInteger(wf.plan_revision) && wf.plan_revision > 0 &&
      wf.confirmed_plan_revision === wf.plan_revision);
  }

  function gateView() {
    const snap = currentSnapshot();
    const out = {
      A: { state: "idle", text: "未评估" },
      B: { state: "idle", text: "未确认" },
      C: { state: "idle", text: "未批准" },
    };
    if (!snap || !snap.workflow || snap.workflow.gate_schema_version !== 2) return out;
    const gates = snap.workflow.gates || {};
    const pass = function (d) { return ["approved", "passed", "clear", "ok"].indexOf(String(d || "").toLowerCase()) >= 0; };

    if (APP.mode === "demo") {
      const d = snap.workflow.gates || {};
      out.B = d.B && d.B.status === "pass" ? { state: "pass", text: "已确认" } : { state: "fail", text: "未确认" };
      out.A = { state: "fail", text: "DEMO 示例" };
      out.C = d.C && d.C.status === "pass" ? { state: "pass", text: "已批准" } : d.C && d.C.status === "rejected" ? { state: "fail", text: "已拒绝" } : { state: "idle", text: "未批准" };
      return out;
    }
    if (gates.B) out.B = isCurrentJointPass(snap) ? { state: "pass", text: "已确认" } : { state: "fail", text: "未确认" };
    const ev = snap.workflow.evidence_status || "NOT_EVALUATED";
    /* Same trusted-pass rule as the Plan panel: a SUFFICIENT verdict whose
       version binding no longer matches the current Plan must never paint the
       rail green. */
    if (isCurrentTrustedEvidencePass(snap.workflow)) {
      out.A = { state: "pass", text: "SUFFICIENT" };
    } else if (ev === "SUFFICIENT") {
      out.A = { state: "fail", text: "状态不一致" };
    } else {
      out.A = { state: ev === "NOT_EVALUATED" ? "idle" : "fail", text: ev };
    }
    if (gates.C) out.C = pass(gates.C.decision) ? { state: "pass", text: "已批准" } : { state: "fail", text: "已拒绝" };
    return out;
  }

  function activateView(viewName) {
    $$(".wb-view").forEach(function (v) {
      const active = v.getAttribute("data-view") === viewName;
      v.classList.toggle("is-active", active);
      v.hidden = !active;
    });
  }

  /* 用户导航：创作台（阶段视图）/ 故事证据 / 知识图谱（2026-12-29 UX 重构）。 */
  function showNav(name) {
    APP.ui.nav = name;
    $$(".wb-nav-item").forEach(function (b) {
      const on = b.getAttribute("data-nav") === name;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    if (name === "studio") {
      setView(APP.ui.stage || "DEFINE");
    } else if (name === "evidence") {
      activateView("EVIDENCE");
      renderEvidencePage();
    } else if (name === "kg") {
      activateView("KG");
      renderKGPage();
      renderKGCatalog();
    }
  }

  function renderProgress(stage) {
    const order = { DEFINE: 1, GROUND: 2, PLAN: 3, CREATE: 4, REVISE_AUDIT: 4, APPROVE: 4 };
    const cur = order[stage] || 1;
    $$(".wb-progress-step").forEach(function (el) {
      const p = Number(el.getAttribute("data-p"));
      el.classList.toggle("is-active", p === cur);
      el.classList.toggle("is-done", p < cur);
    });
  }

  function setView(stage) {
    APP.ui.stage = stage;
    renderProgress(stage);
    $$(".wb-stage-item").forEach(function (b) {
      const on = b.getAttribute("data-stage") === stage;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    $("#stageChip").textContent = STAGE_LABEL[stage] || stage;
    /* 用户停在证据/图谱页时，后台阶段流转不抢屏（创作台回来时仍恢复到新阶段）。 */
    if (APP.ui.nav && APP.ui.nav !== "studio") return;
    activateView(stage);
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
        APP.live.evidenceResult = null;  // fresh task: no stale Gate A state
        APP.live.evidenceError = null;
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
    const recovery = $("#groundRecovery");
    const draftCard = $("#groundDraftCard");
    const nextBtn = $("#btnGroundNext");
    const reason = $("#groundNextReason");

    if (draftCard) draftCard.hidden = true;
    if (!snap) {
      liveGap.hidden = false;
      liveGap.querySelector("#groundLiveGapText").textContent = "还没有创建任务。请先在 Define 开始探索。";
      if (recovery) recovery.hidden = true;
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
      if (recovery) recovery.hidden = false;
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
        ? "可点击上方按钮返回重选主题、补充资料后重试，或先生成未核验草稿。"
        : "后端未回填 Ground 结果，Plan 会因缺少 Ground summary 被拒绝。";
      noteBox.textContent = emptyOutcome ? "" : "";
      return;
    }

    liveGap.hidden = true;
    if (recovery) recovery.hidden = true;
    // 知识摘要：把后端一句话摘要拆成统计徽章 + 核查状态说明
    const sumText = String(ground.summary || ground.retrieval_note || "");
    const mLocal = sumText.match(/本地检索\s*(\d+)\s*条/);
    const mUser = sumText.match(/用户材料\s*(\d+)\s*条/);
    const mMerge = sumText.match(/合并去重后\s*(\d+)\s*条证据\s*\/\s*(\d+)\s*个来源/);
    const mSeg = sumText.match(/按图谱词表拆词检索[：:]\s*([^\s。；;]+)/);
    if (mLocal || mMerge) {
      const stats = [];
      if (mLocal) stats.push(["本地知识库", mLocal[1]]);
      if (mUser) stats.push(["用户材料", mUser[1]]);
      if (mMerge) { stats.push(["合并证据", mMerge[1]]); stats.push(["来源", mMerge[2]]); }
      let tail = mMerge ? sumText.slice(sumText.indexOf(mMerge[0]) + mMerge[0].length) : "";
      tail = tail.replace(/^[；;。]\s*/, "").trim();
      // 复合主题被拆词检索时，明确告诉用户用了哪些片段，避免"为什么搜到曲子戏"的困惑
      const segTag = mSeg
        ? '<p class="wb-help wb-seg-hint">该主题在知识图谱中没有完全对应的条目，已按图谱词表拆分为 <b>' +
          U.esc(mSeg[1].replace(/（.*$/, "")) + "</b> 联合检索，因此结果可能包含邻近题材。</p>"
        : "";
      sumBox.innerHTML =
        '<div class="wb-stat-row">' + stats.map(function (p) {
          return '<span class="wb-stat"><b>' + U.esc(p[1]) + "</b><i>" + U.esc(p[0]) + "</i></span>";
        }).join("") + "</div>" +
        segTag +
        (tail ? '<p class="wb-help">' + U.esc(tail) + "</p>" : "");
    } else {
      sumBox.innerHTML = "<p>" + U.esc(ground.summary || ground.retrieval_note || "无摘要。") + "</p>";
    }
    const gaps = ground.gaps || ground.evidence_gaps || [];
    const gapsCard = $("#groundGapsCard");
    if (gapsCard) gapsCard.hidden = !gaps.length;
    gapBox.innerHTML = gaps.map(function (g) { return "<li>" + U.esc(g) + "</li>"; }).join("");
    noteBox.textContent = ground.note || "";
    count.textContent = sources.length + " 条";

    if (!sources.length) {
      srcBox.innerHTML = '<p class="wb-muted">Ground 未返回来源条目。</p>';
    } else {
      srcBox.innerHTML = sources.map(function (src) {
        const statusClass = { ok: "is-ok", warn: "is-warn", pending: "is-idle", failed: "is-bad" }[src.status] || "is-idle";
        const statusText = { ok: "已获得资料", warn: "需要补充资料", pending: "待确认", failed: "检索失败" }[src.status] || "待确认";
        const demoTag = src.source_type === "demo" ? '<span class="wb-tag is-warn">DEMO</span>' : "";
        const rawRef = String(src.url || src.uri || "");
        const href = U.safeHttpUrl(rawRef);
        let domain = "";
        try { domain = rawRef ? new URL(rawRef).hostname.replace(/^www\./, "") : ""; } catch (err) { domain = ""; }
        const title = String(src.title || "").trim() || domain || "本地知识库条目";
        const sid = String(src.source_id || "");
        const refHtml = href
          ? '<a class="wb-src-link" href="' + U.esc(href) + '" target="_blank" rel="noopener noreferrer">查看原文 ↗</a>'
          : (rawRef ? '<span class="src-plain">' + U.esc(rawRef) + "</span>" : "");
        // 标题已是域名时不再重复显示；本地库条目用统一标签替代"待确认"
        const metaDomain = domain && domain !== title ? "<span>" + U.esc(domain) + "</span>" : "";
        const isLocal = !rawRef;
        const statusLabel = isLocal && src.status === "pending" ? "本地证据库" : statusText;
        return '<article class="wb-source">' +
          "<h3>" + U.esc(title) + "</h3>" +
          '<div class="wb-src-meta">' + metaDomain + demoTag +
          '<span class="wb-tag ' + statusClass + '">' + statusLabel + "</span></div>" +
          (src.summary ? "<p>" + U.esc(src.summary) + "</p>" : "") +
          (src.knowledge_point ? '<div class="wb-src-meta"><span>知识点：' + U.esc(src.knowledge_point) + "</span></div>" : "") +
          (refHtml ? '<div class="wb-src-foot">' + refHtml + "</div>" : "") +
          "</article>";
      }).join("");
    }

    const canPlan = Boolean(APP.mode === "demo" ? ground : ground);
    nextBtn.disabled = !canPlan;
    reason.hidden = canPlan;
    if (!canPlan) reason.textContent = "Ground 结果缺失，无法进入 Plan。";
  }

  function backToDefine(focusId) {
    const snap = currentSnapshot();
    const topic = snap && snap.task && snap.task.topic ? snap.task.topic : "";
    showNav("studio");
    setView("DEFINE");
    if (topic) $("#topicInput").value = topic;
    if (focusId) setTimeout(function () {
      const el = $("#" + focusId);
      if (!el) return;
      el.focus();
      if (el.select) el.select();
    }, 60);
  }

  /* 共用：请求并渲染未核验草稿。prefix 为 "ground" 或 "plan"。 */
  async function requestUnverifiedDraft(prefix) {
    const tid = APP.live.taskId;
    const btn = $("#" + prefix + "DraftBtn");
    const hint = $("#" + prefix + "DraftHint");
    const card = $("#" + prefix + "DraftCard");
    if (!tid) { U.toast("还没有任务", "bad"); return; }
    U.setLoading(btn, true);
    if (hint) hint.hidden = false;
    try {
      const res = await U.getJSON("/api/story-tasks/" + encodeURIComponent(tid) + "/draft", {
        method: "POST", body: {}, timeout: 90000
      });
      let data = res && res.data !== undefined ? res.data : res;
      if (data && data.data && data.data.draft) data = data.data;
      const draft = data && data.draft ? data.draft : null;
      if (!res.ok || !draft || !draft.body) {
        const err = U.parseError(res);
        U.toast(err.message || "草稿生成失败，请稍后重试。", "bad");
        return;
      }
      const esc = U.esc;
      const qs = (draft.open_questions || []).map(function (q) {
        return "<li>" + esc(q) + "</li>";
      }).join("");
      $("#" + prefix + "DraftDisclaimer").textContent =
        (data.disclaimer || "未经证据核验，仅供构思参考，不可直接作为事实发布。") +
        " 本草稿不写入证据包、不通过 Gate A。";
      $("#" + prefix + "DraftBody").innerHTML =
        (draft.title ? "<h3>" + esc(draft.title) + "</h3>" : "") +
        (draft.central_message ? '<p><strong>核心表达：</strong>' + esc(draft.central_message) + "</p>" : "") +
        '<p style="white-space:pre-wrap">' + esc(draft.body) + "</p>" +
        (qs ? '<div class="wb-draft-questions"><strong>待核实问题</strong><ul>' + qs + "</ul></div>" : "");
      if (card) card.hidden = false;
      U.toast("已生成未核验草稿，请核对后再使用");
    } catch (err) {
      U.toast("草稿生成失败：" + (err && err.message ? err.message : "网络错误"), "bad");
    } finally {
      U.setLoading(btn, false);
      if (hint) hint.hidden = true;
    }
  }

  function requestGroundDraft() { return requestUnverifiedDraft("ground"); }
  function requestPlanDraft() { return requestUnverifiedDraft("plan"); }

  function bindGround() {
    $("#btnRefreshGround").addEventListener("click", refreshGround);
    const backBtn = $("#btnGroundBack");
    if (backBtn) backBtn.addEventListener("click", function () { backToDefine("topicInput"); });
    const matBtn = $("#btnGroundMaterials");
    if (matBtn) matBtn.addEventListener("click", function () { backToDefine("materialsInput"); });
    const kgBtn = $("#btnGroundViewKg");
    if (kgBtn) kgBtn.addEventListener("click", function () { showNav("kg"); });
    const draftBtn = $("#btnGroundDraft");
    if (draftBtn) draftBtn.addEventListener("click", requestGroundDraft);
    const copyBtn = $("#btnCopyDraft");
    if (copyBtn) copyBtn.addEventListener("click", async function () {
      const text = ($("#groundDraftBody") && $("#groundDraftBody").innerText) || "";
      try { await navigator.clipboard.writeText(text); copyBtn.textContent = "已复制 ✓"; }
      catch (err) { copyBtn.textContent = "复制失败，请手动选择"; }
      setTimeout(function () { copyBtn.textContent = "复制草稿"; }, 1800);
    });
    const backEv = $("#btnDraftBackEvidence");
    if (backEv) backEv.addEventListener("click", function () { backToDefine("materialsInput"); });
    $("#btnGroundNext").addEventListener("click", function () {
      if (APP.mode === "demo") {
        global.WB.demo.goPlan();
        renderShell();
        setView("PLAN");
      } else {
        if (!APP.live.snapshot || !APP.live.snapshot.ground) {
          U.toast("尚未获得资料，请先完成检索。", "bad");
          return;
        }
        setView("PLAN");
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
      // The user can return to Plan before this GET completes.
      await refreshEvidenceStatus();
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- PLAN ---------------- */
  /* 方向全部被拒时的恢复区：如实说明拒因并给出四条出口。 */
  const REJECT_LABELS = {
    MISSING_CRITICAL: "关键事实缺口（方案依赖了证据无法支撑的重要信息）",
    INSUFFICIENT: "证据不足",
    EVIDENCE_INSUFFICIENT: "证据不足",
    MODEL_ERROR: "模型输出异常（可重试）",
  };
  function paintPlanRejection(isDemo, directionCount, snap) {
    const box = $("#planRejectedRecovery");
    if (!box) return;
    const rej = (!isDemo && !APP.live.generatingPlan && !directionCount && !snap.plan)
      ? APP.live.planRejected : null;
    if (!rej) { box.hidden = true; return; }
    const counts = {};
    (rej.rejected || []).forEach(function (s) { counts[s] = (counts[s] || 0) + 1; });
    const reasons = Object.keys(counts).map(function (k) {
      return (REJECT_LABELS[k] || k) + " × " + counts[k];
    }).join("；");
    $("#planRejectedText").textContent =
      (rej.note || "这批方向没有通过证据检查。") +
      (reasons ? " 拒因：" + reasons + "。" : "") +
      " 证据检查不通过时系统不会硬编内容——你可以换角度重试、查看图谱覆盖范围、回去补充资料，或先用大模型写一份未核验草稿找感觉。";
    box.hidden = false;
  }

  function bindPlanRecovery() {
    const regen = $("#btnPlanRegenerate");
    if (regen) regen.addEventListener("click", function () {
      const fold = $("#btnDefineCheck");
      if (fold && $("#defineCheckBody") && $("#defineCheckBody").hidden) fold.click();
      const target = $("#defineCheckCard");
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    const kg = $("#btnPlanViewKg");
    if (kg) kg.addEventListener("click", function () { showNav("kg"); });
    const back = $("#btnPlanBackTopic");
    if (back) back.addEventListener("click", function () { backToDefine("topicInput"); });
    const draft = $("#btnPlanDraft");
    if (draft) draft.addEventListener("click", requestPlanDraft);
    const copy = $("#btnPlanCopyDraft");
    if (copy) copy.addEventListener("click", async function () {
      const text = ($("#planDraftBody") && $("#planDraftBody").innerText) || "";
      try { await navigator.clipboard.writeText(text); copy.textContent = "已复制 ✓"; }
      catch (err) { copy.textContent = "复制失败，请手动选择"; }
      setTimeout(function () { copy.textContent = "复制草稿"; }, 1800);
    });
  }

  function renderPlan() {
    renderEvidence();  // pure panel rendering; never triggers the check itself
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
    genBtn.hidden = isDemo || !APP.live.taskId || snap.workflow.stage !== "PLAN";

    liveGap.hidden = isDemo || Boolean(snap.plan) || rawDirections.length > 0;
    paintPlanRejection(isDemo, rawDirections.length, snap);
    if (!isDemo && APP.live.generatingPlan) {
      list.innerHTML = '<p class="wb-busy">正在生成故事方向…真实模型通常需要 30–90 秒，请稍候，页面会自动刷新结果。</p>';
    } else if (!isDemo && !snap.plan && !rawDirections.length) {
      list.innerHTML = APP.live.planRejected
        ? '<p class="wb-muted">这批方向都没有通过证据检查，详见下方说明与建议。</p>'
        : '<p class="wb-muted">还没有方向。先完成上方「传播任务设置」（内容形式、目标语言、传播平台必填），再点击「生成故事方向」。系统将只展示有依据的方向。</p>';
    } else if (!rawDirections.length) {
      list.innerHTML = '<p class="wb-muted">暂无方向。</p>';
    } else {
      const selectedKey = (APP.mode === "demo") ? global.WB.demo.getState().selectedDirection : null;
      // 2026-12-29：证据索引（生成响应附带）+ 来源标题映射，把 ev_ 哈希换成可读事实。
      const evMap = {};
      (APP.live.evidenceIndex || []).forEach(function (it) { evMap[it.evidence_id] = it; });
      const srcTitle = {};
      ((snap.ground && snap.ground.sources) || []).forEach(function (s) { srcTitle[s.source_id] = s; });
      const evLines = function (ids) {
        if (!ids || !ids.length) return "无";
        return '<ul class="wb-ev-list">' + ids.map(function (id) {
          const it = evMap[id];
          if (!it) return "<li><code class=\"wb-src-id\">" + U.esc(id) + "</code></li>";
          const src = srcTitle[it.source_id];
          let srcHtml = "";
          if (src) {
            let domain = "";
            const uri = String(src.uri || "");
            try { domain = uri ? new URL(uri).hostname.replace(/^www\./, "") : ""; } catch (e) { domain = ""; }
            const label = String(src.title || "").trim() || domain || "";
            if (domain && U.safeHttpUrl(uri)) {
              srcHtml = '<span class="wb-ev-src">—— <a href="' + U.esc(U.safeHttpUrl(uri)) + '" target="_blank" rel="noopener noreferrer">' + U.esc(label || domain) + "</a></span>";
            } else if (label) {
              srcHtml = '<span class="wb-ev-src">—— ' + U.esc(label) + "</span>";
            }
          }
          return "<li>" + U.esc(it.statement) + srcHtml + "</li>";
        }).join("") + "</ul>";
      };
      const gapLines = function (gaps) {
        if (!gaps || !gaps.length) return "无";
        return '<ul class="wb-ev-list is-gap">' + gaps.map(function (g) {
          return "<li>" + U.esc(g) + "</li>";
        }).join("") + "</ul>";
      };
      const cards = isDemo ? rawDirections : rawDirections.map(function (c, i) {
        const p = c.plan || {};
        const evUnion = [];
        (p.sections || []).forEach(function (s) {
          (s.evidence_ids || []).forEach(function (id) {
            if (evUnion.indexOf(id) < 0) evUnion.push(id);
          });
        });
        return {
          key: c.candidate_id, label: "方向 " + (i + 1),
          title: p.title || "", idea: p.central_message || "",
          angle: c.angle || p.title || "",
          content: (p.sections || []).map(function (s) { return s.title; }).join(" → "),
          audience_note: "",
          evidence_ids: evUnion,
          gaps: p.evidence_gaps || [],
        };
      });
      const lang = (snap.task && snap.task.language) || "";
      list.innerHTML = cards.map(function (d) {
        const sel = selectedKey === d.key ? " is-selected" : "";
        const row = function (label, value) {
          return value ? "<dt>" + label + "</dt><dd>" + value + "</dd>" : "";
        };
        return '<article class="wb-direction' + sel + '">' +
          '<h3><span>' + U.esc(d.title) + '</span><span class="wb-dir-key">' + U.esc(d.label || d.key) + "</span></h3>" +
          "<p>" + U.esc(d.idea) + "</p>" +
          "<dl>" +
          row("叙事切入", d.angle ? U.esc(d.angle) : "") +
          row("拟讲内容", d.content ? U.esc(d.content) : "") +
          row("受众解释", d.audience_note ? U.esc(d.audience_note) : "") +
          "<dt>关联证据</dt><dd>" + evLines(d.evidence_ids) + "</dd>" +
          "<dt>证据缺口</dt><dd>" + gapLines(d.gaps) + "</dd>" +
          "</dl>" +
          (!isDemo && lang && lang !== "Chinese" ? '<p class="wb-muted wb-lang-note">方向内容按目标语言（' + U.esc(lang) + '）生成，最终成稿同为该语言。</p>' : "") +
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
      ? Boolean(snap.joint_confirmed)
      : isCurrentJointPass(snap);
    const canConfirm = Boolean(plan) && !snap.plan_update_pending && !confirmed &&
      (isDemo || (isCurrentTrustedEvidencePass(snap.workflow) && !APP.live.reviewInFlight));
    confirmBtn.disabled = !canConfirm;
    hint.textContent = !plan
      ? (isDemo ? "先选择一个故事方向。" : "先生成并选择一个方向（真实模型输出），才能确认。")
      : snap.plan_update_pending ? "方案待重规划，不能确认。"
        : confirmed ? "本版本已确认；再次修改需要重新确认。" : "确认当前任务与已审查的方案。更改任务设置后，请重新生成并选择方向。";
    fillConfirmDefaults(snap);
  }

  function getDemoDirections() {
    return global.WB.demo.getState().directions;
  }

  /* ---------------- 用户视图：故事证据 / 知识图谱（2026-12-29） ---------------- */

  function renderEvidencePage() {
    const stats = $("#evStats");
    const list = $("#evItemList");
    const srcBox = $("#evSourceList");
    const srcCount = $("#evSourceCount");
    if (!stats || !list) return;
    const snap = currentSnapshot();
    const ground = snap && snap.ground;
    if (!snap || !snap.task || !ground || !(ground.sources || []).length) {
      stats.innerHTML = "";
      list.innerHTML = '<li class="wb-muted">还没有证据。先在创作台创建任务并完成知识准备。</li>';
      srcBox.innerHTML = '<p class="wb-muted">暂无来源。</p>';
      srcCount.textContent = "0 条";
      return;
    }
    const sources = ground.sources || [];
    const items = ground.evidence_items || [];
    const srcTitle = {};
    sources.forEach(function (s) { srcTitle[s.source_id] = s; });
    const evStatus = (snap.workflow && snap.workflow.evidence_status) || "NOT_EVALUATED";
    const statusText = { NOT_EVALUATED: "未核查", PRELIMINARY: "初步", VERIFIED: "已核验", MISSING: "有缺口" }[evStatus] || evStatus;
    stats.innerHTML =
      '<span class="wb-stat"><b>' + items.length + '</b><i>条事实</i></span>' +
      '<span class="wb-stat"><b>' + sources.length + '</b><i>个来源</i></span>' +
      '<span class="wb-stat"><b>' + U.esc(statusText) + '</b><i>核查状态</i></span>';

    if (!items.length) {
      list.innerHTML = '<li class="wb-muted">证据清单为空（旧任务可能早于本功能创建，重新生成一次方向即可看到）。</li>';
    } else {
      list.innerHTML = items.map(function (it) {
        const src = srcTitle[it.source_id];
        let domain = "";
        const uri = String((src && src.uri) || "");
        try { domain = uri ? new URL(uri).hostname.replace(/^www\./, "") : ""; } catch (e) { domain = ""; }
        const href = U.safeHttpUrl(uri);
        const srcHtml = domain && href
          ? '<a href="' + U.esc(href) + '" target="_blank" rel="noopener noreferrer">' + U.esc(domain) + "</a>"
          : '<span class="wb-muted">本地证据</span>';
        return "<li><div class=\"wb-ev-statement\">" + U.esc(it.statement) + "</div>" +
          '<div class="wb-ev-foot">' + srcHtml +
          (it.category ? '<span class="wb-src-id">' + U.esc(it.category) + "</span>" : "") +
          '<button type="button" class="wb-link-btn" data-kg-find="' + U.esc(String(it.statement || "").slice(0, 12)) + '">在图谱中查看 ↗</button>' +
          "</div></li>";
      }).join("");
      $$("#evItemList [data-kg-find]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const kw = btn.getAttribute("data-kg-find");
          showNav("kg");
          const box = $("#kgSearch");
          if (box) box.value = kw;
          filterKG(kw);
        });
      });
    }

    srcCount.textContent = sources.length + " 条";
    srcBox.innerHTML = sources.length ? sources.map(function (src) {
      const uri = String(src.uri || "");
      let domain = "";
      try { domain = uri ? new URL(uri).hostname.replace(/^www\./, "") : ""; } catch (e) { domain = ""; }
      const href = U.safeHttpUrl(uri);
      const title = String(src.title || "").trim() || domain || "本地知识库条目";
      const refHtml = href
        ? '<a class="wb-src-link" href="' + U.esc(href) + '" target="_blank" rel="noopener noreferrer">查看原文 ↗</a>'
        : "";
      return '<article class="wb-source">' +
        "<h3>" + U.esc(title) + "</h3>" +
        (domain && domain !== title ? '<div class="wb-src-meta"><span>' + U.esc(domain) + "</span></div>" : "") +
        (refHtml ? '<div class="wb-src-foot">' + refHtml + "</div>" : "") +
        "</article>";
    }).join("") : '<p class="wb-muted">暂无来源。</p>';
  }

  let kgCache = null;   // {ok, stats, records, total} | {ok:false, reason}
  let kgLoaded = false;

  async function renderKGPage() {
    const statsBox = $("#kgStats");
    const listBox = $("#kgList");
    const notCfg = $("#kgNotConfigured");
    if (!listBox) return;
    if (kgLoaded && kgCache) {
      paintKG(statsBox, notCfg);
      return;
    }
    listBox.innerHTML = '<p class="wb-muted">正在加载知识图谱…</p>';
    const res = await U.getJSON("/api/kg/all?limit=1000", { timeout: 60000 });
    const payload = (res && res.data !== undefined) ? res.data : res;
    kgCache = payload && payload.ok
      ? {
        ok: true,
        stats: payload.stats || {},
        records: payload.records || [],
        total: payload.total || 0,
        note: "",
        serverSearch: false
      }
      : { ok: false, reason: (payload && payload.reason) || "图谱不可用" };
    kgLoaded = true;
    paintKG(statsBox, notCfg);
    renderKGCatalog();
  }

  function paintKG(statsBox, notCfg) {
    if (!kgCache.ok) {
      notCfg.hidden = false;
      $("#kgNotConfiguredText").textContent = kgCache.reason;
      statsBox.innerHTML = "";
      $("#kgList").innerHTML = '<p class="wb-muted">图谱不可用时，创作流程不受影响。</p>';
      return;
    }
    notCfg.hidden = true;
    const s = kgCache.stats || {};
    statsBox.innerHTML =
      '<span class="wb-stat"><b>' + (s.Claim || 0) + '</b><i>条声明</i></span>' +
      '<span class="wb-stat"><b>' + (s.EvidenceSpan || 0) + '</b><i>个证据片段</i></span>' +
      '<span class="wb-stat"><b>' + (s.Source || 0) + '</b><i>个来源</i></span>' +
      '<span class="wb-stat"><b>' + (s.CulturalElement || 0) + '</b><i>个文化要素</i></span>';
    const kw = ($("#kgSearch") && $("#kgSearch").value || "").trim().toLowerCase();
    // 服务端检索返回的记录已经按覆盖度排好序，不再做本地子串过滤，
    // 否则会滤掉"statement 里没有关键词、但 excerpt/来源里有"的合法记录。
    const serverMode = Boolean(kgCache.serverSearch);
    const records = serverMode
      ? kgCache.records
      : kgCache.records.filter(function (r) {
        if (!kw) return true;
        return ((r.statement || "") + " " + (r.excerpt || "") + " " + (r.source_title || "")).toLowerCase().indexOf(kw) >= 0;
      });
    // 当前任务证据命中标注
    const snap = currentSnapshot();
    const myStatements = ((snap && snap.ground && snap.ground.evidence_items) || []).map(function (it) {
      return String(it.statement || "");
    });
    const noteHtml = kgCache.note
      ? '<p class="wb-help wb-seg-hint">' + U.esc(kgCache.note) + "</p>"
      : "";
    $("#kgList").innerHTML = (noteHtml ? noteHtml : "") + (records.length ? '<ul class="wb-kg-list">' + records.map(function (r) {
      const mine = myStatements.some(function (st) {
        return st && r.statement && (r.statement.indexOf(st.slice(0, 10)) >= 0 || st.indexOf(String(r.statement).slice(0, 10)) >= 0);
      });
      const href = U.safeHttpUrl(String(r.source_url || ""));
      const segs = r.matched_segments || [];
      const segTag = segs.length > 1
        ? '<span class="wb-tag is-idle">命中片段：' + U.esc(segs.join(" / ")) + "</span>"
        : "";
      return '<li class="wb-kg-item' + (mine ? " is-mine" : "") + '">' +
        (mine ? '<span class="wb-tag is-ok">本故事使用</span>' : "") + segTag +
        "<p><strong>" + U.esc(r.statement || "") + "</strong></p>" +
        (r.excerpt ? '<p class="wb-muted">「' + U.esc(String(r.excerpt).slice(0, 120)) + (String(r.excerpt).length > 120 ? "…" : "") + "」</p>" : "") +
        (href ? '<a class="wb-src-link" href="' + U.esc(href) + '" target="_blank" rel="noopener noreferrer">' + U.esc(r.source_title || "来源") + " ↗</a>" : "") +
        "</li>";
    }).join("") + "</ul>" : '<p class="wb-muted">没有匹配的声明。</p>');
  }
  async function filterKG(kw) {
    const statsBox = $("#kgStats");
    const notCfg = $("#kgNotConfigured");
    if (!kgCache || !kgCache.ok) return;
    const term = String(kw || "").trim();
    if (!term) {
      paintKG(statsBox, notCfg);
      return;
    }
    // 前端本地过滤只能覆盖已加载的 1000 条样本；复合主题（如「敦煌壁画」）在本地
    // 样本里根本不存在，必须走服务端检索——服务端支持按图谱词表拆词。
    const listBox = $("#kgList");
    if (listBox) listBox.innerHTML = '<p class="wb-muted">正在检索知识图谱…</p>';
    try {
      const res = await U.getJSON("/api/kg/preview", {
        method: "POST",
        body: { topic: term },
        timeout: 45000
      });
      const payload = (res && res.data !== undefined) ? res.data : res;
      if (payload && payload.ok && (payload.records || []).length) {
        kgCache.records = payload.records;
        kgCache.total = payload.count || payload.records.length;
        kgCache.serverSearch = true;
        const segs = payload.segments || [];
        if (payload.expanded && segs.length > 1) {
          kgCache.note = "已按图谱词表拆词检索：" + segs.join(" / ") + "（图谱中没有与该主题完全对应的条目，结果含邻近题材）。";
        } else {
          kgCache.note = "服务端检索命中 " + (payload.records || []).length + " 条。";
        }
        paintKG(statsBox, notCfg);
        return;
      }
      // 服务端没命中 → 回落到本地样本过滤，并说明情况
      kgCache.serverSearch = false;
      kgCache.note = (payload && payload.reason)
        ? "服务端检索无结果：" + payload.reason
        : "服务端检索无结果，以下是本地已加载样本中的匹配。";
    } catch (err) {
      kgCache.note = "服务端检索失败，以下是本地已加载样本中的匹配。";
    }
    paintKG(statsBox, notCfg);
  }

  /* 知识库总览：门类 / 地区 / 来源 / 本地证据库的真实覆盖统计 */
  let kgCatalogLoaded = false;
  let kgCatalogCache = null;

  async function renderKGCatalog() {
    const box = $("#kgCatalog");
    const tag = $("#kgCatalogTag");
    if (!box) return;
    if (kgCatalogLoaded) { paintKGCatalog(); return; }
    box.innerHTML = '<p class="wb-muted">正在统计知识库覆盖范围…</p>';
    let res;
    try {
      res = await U.getJSON("/api/kg/overview", { timeout: 30000 });
    } catch (err) {
      kgCatalogLoaded = true;
      kgCatalogCache = { ok: false, reason: "统计失败：" + (err && err.message ? err.message : "请求异常") };
      paintKGCatalog();
      return;
    }
    const payload = (res && res.data && typeof res.data === "object") ? res.data : res;
    kgCatalogLoaded = true;
    kgCatalogCache = (payload && payload.ok) ? payload : { ok: false, reason: (payload && payload.reason) || "暂不可用" };
    paintKGCatalog();
  }

  function paintKGCatalog() {
    const box = $("#kgCatalog");
    const tag = $("#kgCatalogTag");
    if (!box) return;
    if (!kgCatalogCache || !kgCatalogCache.ok) {
      if (tag) { tag.textContent = "不可用"; tag.className = "wb-tag is-warn"; }
      box.innerHTML = '<p class="wb-muted">' + U.esc((kgCatalogCache && kgCatalogCache.reason) || "暂不可用") + "</p>";
      return;
    }
    const g = kgCatalogCache.graph || {};
    const lk = kgCatalogCache.local_knowledge || {};
    if (tag) {
      tag.textContent = "真实统计";
      tag.className = "wb-tag is-ok";
    }

    const cats = g.categories || [];
    const maxCat = cats.reduce(function (m, c) { return Math.max(m, c.count || 0); }, 0) || 1;
    const catHTML = cats.map(function (c) {
      const pct = Math.round((c.count / maxCat) * 100);
      return '<li class="wb-cat-row">' +
        '<span class="wb-cat-name">' + U.esc(c.name) + "</span>" +
        '<span class="wb-cat-bar"><i style="width:' + pct + '%"></i></span>' +
        '<span class="wb-cat-num">' + (c.count || 0) + "</span></li>";
    }).join("");

    const provs = (g.provinces || []).slice(0, 12);
    const provHTML = provs.map(function (p) {
      return '<span class="wb-chip-sm">' + U.esc(p.name) + " " + p.count + "</span>";
    }).join("");

    const sites = (g.source_sites || []).slice(0, 8);
    const siteHTML = sites.map(function (s) {
      return '<span class="wb-chip-sm">' + U.esc(s.name) + " " + s.count + "</span>";
    }).join("");

    const unesco = (g.unesco || []).filter(function (u) {
      return u.name && !/名录$/.test(u.name);
    }).slice(0, 10);
    const unescoHTML = unesco.map(function (u) {
      return '<span class="wb-chip-sm is-gold">' + U.esc(u.name) + "</span>";
    }).join("");

    const dip = lk.diplomacy_topics || [];
    const dipHTML = dip.slice(0, 20).map(function (d) {
      return '<span class="wb-chip-sm">' + U.esc(d.name) + " " + d.count + "</span>";
    }).join("");

    const lf = lk.longform || [];
    const lfHTML = lf.map(function (l) {
      return '<span class="wb-chip-sm">' + U.esc(l.name) + " " + l.count + " 篇</span>";
    }).join("");

    box.innerHTML =
      '<div class="wb-cat-grid">' +
        '<section class="wb-cat-sec"><h3>非遗十大门类 <em>共 ' +
          (cats.reduce(function (s, c) { return s + (c.count || 0); }, 0)) +
          " 个国家级项目</em></h3><ul class=\"wb-cat-list\">" + catHTML + "</ul></section>" +
        '<section class="wb-cat-sec"><h3>来源站点 <em>按真实引用数</em></h3><div class="wb-chip-row">' +
          (siteHTML || '<span class="wb-muted">—</span>') + "</div></section>" +
        '<section class="wb-cat-sec"><h3>地区覆盖 <em>共 ' + (g.region_total || 0) + " 个地区实体</em></h3>" +
          '<div class="wb-chip-row">' + (provHTML || '<span class="wb-muted">—</span>') + "</div></section>" +
        '<section class="wb-cat-sec"><h3>UNESCO 名录 <em>' +
          (unesco.length) + " 项</em></h3><div class=\"wb-chip-row\">" +
          (unescoHTML || '<span class="wb-muted">—</span>') + "</div></section>" +
        '<section class="wb-cat-sec"><h3>本地外交证据库 <em>共 ' +
          (lk.diplomacy_evidence_total || 0) + " 条</em></h3><div class=\"wb-chip-row\">" +
          (dipHTML || '<span class="wb-muted">—</span>') + "</div></section>" +
        '<section class="wb-cat-sec"><h3>长文语料 <em>真实报道样本</em></h3><div class="wb-chip-row">' +
          (lfHTML || '<span class="wb-muted">—</span>') + "</div></section>" +
      "</div>" +
      '<p class="wb-muted wb-cat-note">' +
        U.esc((kgCatalogCache.notes || []).join(" ")) +
        " 当前图谱资产共 " + (g.entities_total || 0) + " 个实体、" + (g.facts_total || 0) +
        " 条事实关系；非遗主题可直接在创作台发起。" +
      "</p>";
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
    const settings = collectConfirmation();
    if (!settings.genre || !settings.language || !settings.platform) {
      $("#btnDefineCheck").setAttribute("aria-expanded", "true");
      $("#defineCheckBody").hidden = false;
      U.toast("请先完成任务设置：内容形式、目标语言、传播平台为必填", "bad");
      return;
    }
    const id = APP.live.taskId;
    const version = APP.live.snapshot.workflow.plan_revision;
    if (APP.live.reviewInFlight) return;
    const btn = $("#btnGeneratePlan");
    APP.live.reviewInFlight = true;
    APP.live.generatingPlan = true;
    APP.live.candidates = [];
    renderPlan();
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.generatePlanCandidates(id, settings, version);
      if (APP.mode !== "live" || APP.live.taskId !== id ||
          APP.live.snapshot.workflow.plan_revision !== version) return;
      if (!res.ok) {
        APP.live.reviewInFlight = false;
        await refreshEvidenceStatus();
        U.toast("生成失败：" + U.describeError(res.error), "bad");
        return;
      }
      if (res.data && res.data.task) APP.live.snapshot = res.data.task;
      renderShell();
      if (JSON.stringify(settings) !== JSON.stringify(collectConfirmation())) {
        U.toast("生成期间设置已更改，请重新生成方向", "bad");
        return;
      }
      APP.live.candidateSettings = JSON.stringify(settings);
      APP.live.candidates = (res.data && res.data.candidates) || [];
      APP.live.evidenceIndex = (res.data && res.data.evidence_index) || null;
      APP.live.planRejected = APP.live.candidates.length
        ? null
        : {
            note: (res.data && res.data.note) || "没有证据充分的方向。",
            rejected: (res.data && res.data.rejected_statuses) || [],
          };
      if (!APP.live.candidates.length) {
        U.toast(res.data.note || "请补充相关证据", "bad");
      }
      renderPlan();
    } finally {
      APP.live.reviewInFlight = false;
      APP.live.generatingPlan = false;
      U.setLoading(btn, false);
      if (APP.mode === "live" && APP.live.taskId === id) renderPlan();
    }
  }

  async function chooseCandidate(key) {
    const cand = (APP.live.candidates || []).find(c => c.candidate_id === key);
    const id = APP.live.taskId;
    if (!cand || !APP.live.taskId) {
      U.toast("候选方向已过期，请重新生成", "bad");
      return;
    }
    if (!APP.live.candidateSettings ||
        JSON.stringify(collectConfirmation()) !== APP.live.candidateSettings) {
      APP.live.candidates = [];
      renderPlan();
      U.toast("任务设置已更改，请重新生成方向", "bad");
      return;
    }
    const res = await global.WB.storyApi.submitPlan(id, cand.candidate_id);
    if (APP.mode !== "live" || APP.live.taskId !== id) return;
    if (!res.ok) { U.toast("方案保存失败：" + U.describeError(res.error), "bad"); return; }
    APP.live.snapshot = res.data;
    APP.live.candidates = [];
    // New Plan revision: any previous Gate A verdict belongs to the old one.
    APP.live.evidenceResult = null;
    APP.live.evidenceError = null;
    renderShell();
    renderPlan();
    const rev = APP.live.snapshot && APP.live.snapshot.workflow
      ? APP.live.snapshot.workflow.plan_revision : "?";
    U.toast("方向已保存为方案 v" + rev + "；确认前可继续修改。");
  }

  function fillConfirmDefaults(snap) {
    const t = snap.task || {};
    // Hydrate once per task and mode. Empty values can be deliberate edits.
    const form = $("#confAudience");
    const owner = APP.mode + "/" + (t.task_id || "");
    if (form.dataset.owner === owner) return;
    form.dataset.owner = owner;
    const set = function (id, value) {
      const elx = $(id);
      if (elx) elx.value = value || "";
    };
    set("#confAudience", t.audience);
    set("#confGenre", t.genre);
    set("#confLanguage", t.language);
    set("#confPlatform", U.platformToUi(t.platform));
    set("#confRequirements", t.user_requirements);
    const know = $("#confKnowledge");
    if (know) know.value = t.audience_knowledge || "unknown";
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
    $("#btnGateBRefresh").addEventListener("click", refreshEvidenceStatus);
    $("#btnGateBEnterCreate").addEventListener("click", enterReviewedCreate);
    $$(".wb-modal").forEach(function (m) {
      m.addEventListener("click", function (e) { if (e.target === m) toggleConfirm(false); });
    });
  }

  async function sendFeedback() {
    const box = $("#feedbackInput");
    const text = box.value.trim();
    if (!text) { U.toast("先写一句修改意见", "bad"); box.focus(); return; }
    if (APP.mode === "live" && (APP.live.reviewInFlight || !APP.live.snapshot || !APP.live.snapshot.plan)) {
      U.toast("请先选择已检查的方向", "bad"); return;
    }
    if (APP.mode === "live" && !settingsMatch(APP.live.snapshot)) {
      U.toast("设置已更改，请重新生成方向再提交反馈", "bad"); return;
    }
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
        const id = APP.live.taskId;
        APP.live.reviewInFlight = true;
        renderPlan();
        const res = await global.WB.storyApi.sendFeedback(id, text, APP.live.snapshot.workflow.plan_revision);
        APP.live.reviewInFlight = false;
        if (APP.mode !== "live" || id !== APP.live.taskId) return;
        APP.live.candidates = [];
        if (!res.ok) await refreshEvidenceStatus();
        if (!res.ok) { U.toast("反馈提交失败：" + U.describeError(res.error), "bad"); return; }
        APP.live.snapshot = res.data.task || APP.live.snapshot;
        APP.live.evidenceIndex = (res.data && res.data.evidence_index) || APP.live.evidenceIndex;
        box.value = "";
        // The old Plan is invalidated; a previous Gate A verdict is stale.
        APP.live.evidenceResult = null;
        APP.live.evidenceError = null;
        renderShell();
        renderPlan();
        const rev = res.data.plan_revision || {};
        if (rev.status === "SUCCEEDED") {
          U.toast("真实模型已生成新方案 v" + rev.plan_version + "；旧方案已失效，需重新确认 Gate B。");
        } else if (rev.status === "FAILED") {
          U.toast("反馈已记录，但模型修订失败：" + (rev.message || rev.code || "未知原因") + "（旧方案保持失效）", "bad");
        } else {
          U.toast("反馈已记录；当前没有旧方案可修订。", "bad");
        }
      }
    } finally {
      APP.live.reviewInFlight = false;
      U.setLoading(btn, false);
    }
  }

  function openConfirmModal() {
    const snap = currentSnapshot();
    if (!snap || !snap.plan) { U.toast("还没有可确认的方案", "bad"); return; }
    const conf = collectConfirmation();
    if (!conf.genre || !conf.language || !conf.platform) {
      U.toast("先完成任务设置：内容形式、目标语言、传播平台为必填", "bad");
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
      APP.live.modalTaskId = t.task_id;
      APP.live.modalRevision = snap.workflow && snap.workflow.plan_revision;
      $("#confirmDefineSummary").innerHTML = [
        "<dt>主题</dt><dd>" + U.esc(t.topic || "—") + "</dd>",
        "<dt>受众</dt><dd>" + U.esc(conf.audience || t.audience || "未填写") + "</dd>",
        "<dt>内容形式</dt><dd>" + U.esc(conf.genre || t.genre || "未选择") + "</dd>",
        "<dt>语言</dt><dd>" + U.esc(conf.language || t.language || "未选择") + "</dd>",
        "<dt>平台</dt><dd>" + U.esc(U.platformLabel(conf.platform) || "未选择") + "</dd>",
        "<dt>补充要求</dt><dd>" + U.esc(conf.user_requirements || "无") + "</dd>",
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

  function settingsMatch(snap) {
    if (!snap || !snap.task) return false;
    const values = collectConfirmation();
    values.platform = U.platformToBackend(values.platform);
    return Object.keys(values).every(k => (values[k] || "") === (snap.task[k] || ""));
  }

  async function submitConfirm() {
    const conf = collectConfirmation();
    const errBox = $("#confirmError");
    errBox.hidden = true;
    if (!conf.genre) { errBox.textContent = "请主动选择内容形式（不会自动识别）。"; errBox.hidden = false; return; }
    if (!conf.language) { errBox.textContent = "请选择目标语言。"; errBox.hidden = false; return; }
    if (!conf.platform) { errBox.textContent = "请选择传播平台（暂不确定也是一种选择）。"; errBox.hidden = false; return; }
    const btn = $("#btnSubmitConfirm");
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
        U.toast("Gate B 已通过（DEMO 模拟）");
      } else {
        if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
        const id = APP.live.taskId;
        if (id !== APP.live.modalTaskId) { toggleConfirm(false); return; }
        const res = await global.WB.storyApi.confirm(id, conf, APP.live.modalRevision);
        if (APP.mode !== "live" || APP.live.taskId !== id) return;
        if (!res.ok) {
          errBox.textContent = (res.error.gate ? "Gate " + res.error.gate + "：" : "") + res.error.message;
          errBox.hidden = false;
          return;
        }
        APP.live.snapshot = res.data;
        APP.live.evidenceResult = null;
        APP.live.evidenceError = null;
        toggleConfirm(false);
        renderShell();
        renderPlan();
        U.toast("任务与方案已确认，可进入创作。");
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* Strict binding: a Gate A result may only be displayed when it provably
     belongs to the CURRENT server snapshot — same task, same Plan revision,
     same EvidencePack, and the server itself has recorded the verdict for
     exactly this revision. Any missing/mismatched field fails closed. */
  function evidenceResultMatchesSnapshot(result, snap) {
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
  function evidenceDetailHtml(r) {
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

  /* Pure rendering of the Plan-page Gate A panel. Never triggers the check. */
  function renderEvidence() {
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
    const jointPassed = isCurrentJointPass(snap);
    const ev = wf.evidence_status || "NOT_EVALUATED";
    /* Passed means exactly what the left gate rail means: the shared trusted
       rule over server state (SUFFICIENT + system Gate A + current revision). */
    const evidencePassed = isCurrentTrustedEvidencePass(wf);
    /* SUFFICIENT without a matching passed gate record is an inconsistency:
       show it honestly and keep Create disabled. */
    const evidenceInconsistent = !evidencePassed && ev === "SUFFICIENT";
    const inFlight = APP.live.reviewInFlight;

    panel.setAttribute("aria-busy", inFlight ? "true" : "false");

    let badgeText = "未评估";
    let badgeCls = "is-idle";
    if (inFlight) { badgeText = "检查中"; badgeCls = "is-warn"; }
    else if (evidencePassed) { badgeText = "SUFFICIENT"; badgeCls = "is-ok"; }
    else if (ev !== "NOT_EVALUATED") { badgeText = ev; badgeCls = "is-bad"; }
    badge.className = "wb-tag " + badgeCls;
    badge.textContent = badgeText;

    if (inFlight) {
      if (APP.live.generatingPlan) {
        progress.textContent = "正在生成方向并评估证据（含 Gate A），通常 30–90 秒……";
        instruction.textContent = "生成中每个方向都会做证据评估；完成后选择方向即自动记录 Gate A 结果。请勿重复提交。";
      } else {
        progress.textContent = "正在处理方案修订，请稍候……";
        instruction.textContent = "系统正在执行上一次提交，请勿重复操作。";
      }
    }
    else if (!jointPassed && evidencePassed) progress.textContent = "证据支持检查已通过，请确认传播任务与故事方案。";
    else if (evidenceInconsistent) progress.textContent = "服务器证据状态与门禁记录不一致，请刷新状态。";
    else if (evidencePassed) progress.textContent = "当前方案的证据支持检查已通过，可进入 Create。";
    else if (ev === "PARTIAL") progress.textContent = "部分内容缺少证据支持，请修改方案。";
    else if (ev === "MISSING_CRITICAL") progress.textContent = "存在关键证据缺口，需要修改方案或补充资料。";
    else if (ev === "CONFLICT") progress.textContent = "发现相互矛盾的证据，请核对方案。";
    else progress.textContent = "等待证据检查。";

    instruction.hidden = false;
    if (!inFlight) {
      instruction.textContent = ev === "NOT_EVALUATED" && !APP.live.evidenceError
        ? "生成时会检查每个方向，选择后在此显示该方案的检查状态。"
        : "「刷新检查状态」只读取服务器最新状态，不会再次调用模型。";
    }

    errBox.hidden = !APP.live.evidenceError;
    if (APP.live.evidenceError) errBox.textContent = APP.live.evidenceError;

    // Show details only when they provably belong to the CURRENT server
    // snapshot (task id, plan revision, pack id, and recorded verdict all match).
    const r = APP.live.evidenceResult;
    const detailFresh = evidenceResultMatchesSnapshot(r, snap);
    details.hidden = !detailFresh;
    details.innerHTML = detailFresh ? evidenceDetailHtml(r) : "";

    refreshBtn.disabled = inFlight || !APP.live.taskId;
    enterBtn.disabled = !(jointPassed && evidencePassed && !inFlight && wf.stage === "PLAN");
  }

  /* Refresh button: GET only. Never POSTs, never calls the model. */
  async function refreshEvidenceStatus() {
    if (APP.mode !== "live" || !APP.live.taskId) return;
    if (APP.live.reviewInFlight) { U.toast("检查正在进行，请稍候。", "bad"); return; }
    const btn = $("#btnGateBRefresh");
    const expectedTaskId = APP.live.taskId;
    const atRequest = APP.live.snapshot;
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.getTask(expectedTaskId);
      // A stale async response for another task must never overwrite this one.
      if (APP.mode !== "live" || APP.live.taskId !== expectedTaskId || APP.live.reviewInFlight) return;
      // Confirmation and entering CREATE change the snapshot without bumping
      // plan_revision. Do not restore an earlier read over either action.
      if (APP.live.snapshot !== atRequest && (!res.ok || !APP.live.snapshot ||
          res.data.workflow.plan_revision <= APP.live.snapshot.workflow.plan_revision)) return;
      if (!res.ok) {
        U.toast("刷新失败：" + (res.error ? U.describeError(res.error) : "未知错误"), "bad");
        return;
      }
      const previous = APP.live.snapshot;
      if (previous && previous.workflow.plan_revision > res.data.workflow.plan_revision) return;
      if (!previous || previous.workflow.plan_revision !== res.data.workflow.plan_revision) {
        // Follow settings changed in a second tab only for a clean form.
        if (previous && settingsMatch(previous)) delete $("#confAudience").dataset.owner;
        APP.live.candidates = [];
        APP.live.evidenceError = null;
        if (APP.ui.modal) toggleConfirm(false);
      }
      APP.live.snapshot = res.data;
      // Cached details bound to an older revision/pack must not survive a refresh.
      if (APP.live.evidenceResult && !evidenceResultMatchesSnapshot(APP.live.evidenceResult, APP.live.snapshot)) {
        APP.live.evidenceResult = null;
      }
      renderShell();
      renderGround();
      renderPlan();
      renderCreate();
      U.toast("已读取服务器最新状态");
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* Enter Create through the server gate; the panel button never bypasses it. */
  async function enterReviewedCreate() {
    if (APP.mode !== "live" || !APP.live.taskId) return;
    if (APP.live.reviewInFlight) { U.toast("证据检查正在进行，请稍候。", "bad"); return; }
    if (!settingsMatch(APP.live.snapshot)) {
      U.toast("任务设置已更改，请重新生成并确认方向", "bad"); return;
    }
    const btn = $("#btnGateBEnterCreate");
    const id = APP.live.taskId;
    const version = APP.live.snapshot.workflow.plan_revision;
    if ($("#planVersionBadge").textContent !== "v" + version) {
      renderPlan();
      U.toast("方案版本已变化，请核对当前方案再进入创作。", "bad");
      return;
    }
    U.setLoading(btn, true);
    try {
      const res = await global.WB.storyApi.enterCreate(id, version);
      if (APP.mode !== "live" || APP.live.taskId !== id ||
          !APP.live.snapshot || APP.live.snapshot.workflow.plan_revision !== version) return;
      if (res.ok) {
        APP.live.snapshot = res.data;
        renderShell();
        renderCreate();
        setView("CREATE");
        U.toast("已进入 Create");
      } else {
        APP.live.evidenceError = "后端拒绝进入 Create（" + res.error.code + "）：" + res.error.message;
        renderEvidence();
        U.toast(res.error.message || "请刷新后核对当前方案", "bad");
      }
    } finally {
      U.setLoading(btn, false);
    }
  }

  /* ---------------- CREATE ---------------- */
  function shortId(id) {
    const s = String(id || "");
    return s.length > 14 ? s.slice(0, 8) + "…" + s.slice(-4) : s;
  }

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
    const roleSwitch = $("#liveRoleSwitch");
    const versionInfo = $("#liveVersionInfo");
    const genError = $("#genError");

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
      $("#createNotConnected").hidden = true;
      roleSwitch.hidden = true;
      versionInfo.hidden = true;
      genError.hidden = true;
      editor.readOnly = false;
      $("#btnSaveContent").disabled = false;
      genBtn.disabled = false;
      genBtn.textContent = "生成内容";
      note.textContent = "Generation Adapter：DEMO 使用本地演示器，产出的内容标注为 DEMO。";
      auditReason.hidden = true;
    } else {
      const wf = snap.workflow || {};
      const stageOk = ["CREATE", "REVISE_AUDIT", "APPROVE"].includes(wf.stage);
      const gateOk = isCurrentTrustedEvidencePass(wf) && isCurrentJointPass(snap);
      const canCreate = stageOk && gateOk;
      banner.hidden = canCreate;
      if (!canCreate) {
        bannerText.textContent = "当前阶段为 " + (wf.stage || "PLAN") +
          "，证据状态 " + (wf.evidence_status || "NOT_EVALUATED") +
          "。可信 Gate A 与人工确认 Gate B 都满足时后端才允许进入 Create。";
      }
      $("#createNotConnected").hidden = true;
      editor.readOnly = true;
      $("#btnSaveContent").disabled = true;
      note.textContent = "Generation Adapter：LIVE 调用 trigger-only 正式 Create；前端只读取后端确认状态与内容版本，正式稿件只读。";
      genBtn.disabled = !canCreate || APP.live.createRunning || Boolean(APP.live.content);
      genBtn.textContent = APP.live.createRunning ? "生成中…" : (APP.live.content ? "已生成正式内容" : "生成正式内容");
      roleSwitch.hidden = !APP.live.createData;
      versionInfo.hidden = !APP.live.createData;
      if (APP.live.createData) {
        const d = APP.live.createData;
        $("#btnRoleMaster").classList.toggle("is-active", APP.live.activeRole === "master");
        $("#btnRoleTarget").classList.toggle("is-active", APP.live.activeRole === "target");
        versionInfo.innerHTML =
          "<div>目标稿版本：<code>" + U.esc(d.content_version_id) + "</code></div>" +
          "<div>中文母稿版本：<code>" + U.esc(d.master_content_version_id) + "</code></div>" +
          "<div>EvidencePack：<code>" + U.esc(d.evidence_pack_id) + "</code> · Claim 数：" +
          U.esc(String((d.claim_ids || []).length)) + "</div>";
      }
      if (APP.live.createError) {
        genError.hidden = false;
        genError.textContent = "生成失败：" + APP.live.createError;
      } else if (APP.live.evalError) {
        genError.hidden = false;
        genError.textContent = "评价提示：" + APP.live.evalError;
      } else {
        genError.hidden = true;
      }
      auditBtn.disabled = !APP.live.content;
      auditReason.hidden = Boolean(APP.live.content);
      if (!APP.live.content) auditReason.textContent = "没有内容版本，无法进入审计。";
    }

    const content = isDemo ? snap.content : APP.live.content;
    if (content) {
      if (editor.value !== content.text) editor.value = content.text;
      badge.hidden = false;
      badge.textContent = isDemo ? "v" + content.version : shortId(content.content_version_id || content.version);
      genStatus.textContent = isDemo
        ? (content.label || "已生成") + " · 版本 v" + content.version
        : APP.live.genStatus || "正式内容已生成 · " + shortId(content.content_version_id);
      updatePreview(content.text);
      if (isDemo) { auditBtn.disabled = false; auditReason.hidden = true; }
    } else {
      badge.hidden = true;
      genStatus.textContent = APP.live.genStatus || "尚未生成";
    }
    $("#editorMeta").textContent = isDemo && content && content.savedAt
      ? "已保存 " + U.fmtTime(content.savedAt)
      : (isDemo ? "未保存" : "LIVE 正式稿件只读（版本来自服务端）");
  }

  function updatePreview(text) {
    const t = text || "";
    const tags = APP.mode === "demo" ? "#SuzhouEmbroidery #Craft" : "";
    const box = $("#mockPreview");
    if (!t) { box.innerHTML = '<p class="wb-muted">生成后显示预览。</p>'; return; }
    box.className = "wb-mock" + (APP.ui.preview === "x" ? " is-x" : "");
    box.innerHTML = APP.ui.preview === "x"
      ? "<p><strong>ChinaStory</strong> <span class=\"wb-muted\">@chinastory</span></p><p>" + U.esc(t) + "</p>" + (tags ? "<p class=\"wb-muted\">" + tags + "</p>" : "")
      : "<p class=\"wb-muted\">chinastory_official</p><p>" + U.esc(t) + "</p>" + (tags ? "<p class=\"wb-muted\">" + tags + "</p>" : "");
  }

  function bindCreate() {
    $("#btnGenerate").addEventListener("click", generateContent);
    $("#btnSaveContent").addEventListener("click", saveContent);
    $("#btnCopyContent").addEventListener("click", copyContent);
    $("#btnGoAudit").addEventListener("click", goAudit);
    $("#btnShowBlockReason").addEventListener("click", showBlockReason);
    $("#btnRoleMaster").addEventListener("click", function () { switchLiveRole("master"); });
    $("#btnRoleTarget").addEventListener("click", function () { switchLiveRole("target"); });
    $$(".wb-seg-btn[data-preview]").forEach(function (b) {
      b.addEventListener("click", function () {
        APP.ui.preview = b.getAttribute("data-preview");
        $$(".wb-seg-btn[data-preview]").forEach(function (x) { x.classList.toggle("is-active", x === b); });
        const content = APP.mode === "demo" ? (currentSnapshot() && currentSnapshot().content) : APP.live.content;
        if (content) updatePreview(content.text);
      });
    });
  }

  async function switchLiveRole(role) {
    const d = APP.live.createData;
    if (!d || APP.mode !== "live") return;
    const part = role === "master" ? d.master : d.target;
    if (!part || !part.content) return;
    APP.live.activeRole = role;
    APP.live.content = {
      text: part.content,
      content_version_id: part.content_version_id,
      version: shortId(part.content_version_id),
      label: role === "master" ? "中文母稿" : "英语目标稿",
    };
    APP.live.genStatus = (role === "master" ? "中文母稿" : "英语目标稿") + " · " + shortId(part.content_version_id);
    APP.live.evalError = null;
    renderCreate();
    renderAudit();
    renderApprove();
    try {
      await loadEvaluationForVersion(part.content_version_id, true);
      renderAudit();
      renderApprove();
    } catch (e) { /* read-only view errors are rendered by the adapter */ }
  }

  async function generateContent() {
    const btn = $("#btnGenerate");
    const snap = currentSnapshot();
    U.setLoading(btn, true);
    APP.live.createRunning = APP.mode === "live";
    $("#genStatus").textContent = APP.mode === "live" ? "正在生成中文母稿与英语目标稿（真实模型）…" : "生成中…";
    try {
      const request = {
        task_id: snap && snap.task ? snap.task.task_id : null,
        mode: APP.mode,
      };
      const res = await global.WB.generation.generateContent(request, APP.mode);
      if (res.status === "NOT_CONNECTED") {
        APP.live.genStatus = "NOT_CONNECTED";
        APP.live.createError = "NOT_CONNECTED · 正式生成能力不可用";
        $("#genStatus").textContent = APP.live.createError;
        U.toast("正式生成能力不可用", "bad");
        return;
      }
      if (res.status !== "SUCCEEDED") {
        APP.live.createError = res.error || "未知错误";
        APP.live.genStatus = "生成失败";
        $("#genStatus").textContent = "生成失败";
        U.toast("生成失败：" + APP.live.createError, "bad");
        return;
      }
      if (APP.mode === "demo") {
        renderShell();
        renderCreate();
        U.toast("已生成 DEMO 示例内容");
      } else if (!res.data) {
        APP.live.createError = "INVALID_CREATE_RESPONSE";
        U.toast("正式生成响应缺少版本数据", "bad");
      } else {
        APP.live.createData = res.data;
        APP.live.activeRole = "target";
        APP.live.createError = null;
        APP.live.evalError = null;
        APP.live.revisionResult = null;
        APP.live.content = {
          text: res.content,
          content_version_id: res.content_version_id,
          version: shortId(res.content_version_id),
          label: "英语目标稿",
        };
        APP.live.genStatus = "正式内容已生成 · " + shortId(res.content_version_id);
        renderShell();
        renderCreate();
        U.toast("正式生成完成，正在执行 Part 1 / Part 3 评价");
        await runEvaluation({ auto: true });
        setView("REVISE_AUDIT");
      }
    } finally {
      APP.live.createRunning = false;
      U.setLoading(btn, false);
      renderCreate();
    }
  }

  function saveContent() {
    if (APP.mode === "live") {
      U.toast("LIVE 正式稿件只读：正式编辑接口未接通，不得沿用旧版本 ID 继续评价或修订。", "bad");
      return;
    }
    const text = $("#contentEditor").value;
    global.WB.demo.saveContent(text);
    renderShell();
    renderCreate();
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
    if (APP.mode === "demo") { U.toast("DEMO 模式为示例门禁，不涉及真实 Gate A", "bad"); return; }
    if (!APP.live.taskId) { U.toast("还没有任务", "bad"); return; }
    // "查看阻断原因" is a read-only action. It must never advance the stage.
    await refreshEvidenceStatus();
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
  async function sha256Hex(text) {
    const bytes = new TextEncoder().encode(String(text || ""));
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest))
      .map(function (b) { return b.toString(16).padStart(2, "0"); }).join("");
  }

  function renderAudit() {
    const snap = currentSnapshot();
    const contentBox = $("#auditContent");
    const claimBox = $("#claimList");
    const statusBox = $("#factStatus");
    const evalGrid = $("#evalGrid");
    const issuesBox = $("#evalIssues");
    const notConnected = $("#evalNotConnected");
    const evalSource = $("#evalSource");
    const part1Detail = $("#part1Detail");
    const factLockBox = $("#factLockBox");
    const evidenceLinks = $("#evidenceLinks");
    const evalSuggestions = $("#evalSuggestions");
    const revisionResults = $("#revisionResults");
    const versionHistory = $("#versionHistory");
    const evalError = $("#evalError");
    const isDemo = APP.mode === "demo";

    if (isDemo) {
      part1Detail.innerHTML = "";
      factLockBox.hidden = true;
      evidenceLinks.innerHTML = "";
      evalSuggestions.innerHTML = "";
      revisionResults.innerHTML = "";
      versionHistory.innerHTML = "";
      evalError.hidden = true;
      $("#part2Status").textContent = "NOT_CONNECTED";
      $("#btnRunRevision").disabled = true;
      $("#btnRunEval").disabled = false;
      $("#btnRevise").disabled = false;
      $("#reviseInstruction").disabled = false;
      $("#revisionStatus").textContent = "仅 LIVE 支持正式自主修订";
    } else {
      $("#btnRevise").disabled = true;
      $("#reviseInstruction").disabled = true;
      $("#btnRunEval").disabled = APP.live.evalRunning || !APP.live.content;
      $("#btnRunRevision").disabled = APP.live.revisionRunning || !APP.live.evaluationBundle || !APP.live.evaluationBundle.evaluation;
      if (APP.live.evalError) {
        evalError.hidden = false;
        evalError.textContent = APP.live.evalError;
      } else {
        evalError.hidden = true;
      }
    }

    if (!snap || !(isDemo ? snap.content : APP.live.content)) {
      contentBox.innerHTML = '<p class="wb-muted">还没有内容版本。真实流程需要先通过 Gate A 和 Gate B 才能进入 Create。</p>';
      claimBox.innerHTML = "";
      statusBox.innerHTML = "<li><span>Claim 提取</span><b>无内容</b></li>";
      evalGrid.innerHTML = "";
      issuesBox.innerHTML = "";
      notConnected.hidden = false;
      evalSource.textContent = isDemo ? "示例评价" : "尚未评价";
      part1Detail.innerHTML = "";
      factLockBox.hidden = true;
      evidenceLinks.innerHTML = "";
      evalSuggestions.innerHTML = "";
      return;
    }

    const content = isDemo ? snap.content : APP.live.content;
    contentBox.textContent = content.text;

    if (isDemo) {
      const claims = snap.claims || [];
      claimBox.innerHTML = claims.length
        ? claims.map(function (c) {
          const label = { EXTRACTED: "已提取", LOCATED: "已定位", BOUND: "已关联证据", VERIFIED: "已核验" }[c.status] || c.status;
          return '<li class="wb-claim"><div>' + U.esc(c.text) + "</div>" +
            '<div class="wb-claim-meta"><code>' + U.esc(c.id) + "</code><span>" + label + "</span>" +
            (c.evidence && c.evidence.length ? "<span>证据：" + U.esc(c.evidence.join("、")) + "</span>" : "<span>无证据引用</span>") +
            "<span>" + U.esc(c.note || "") + "</span></div></li>";
        }).join("")
        : '<li class="wb-muted">DEMO 无 Claim 数据。</li>';
      const counts = claims.reduce(function (acc, c) { acc[c.status] = (acc[c.status] || 0) + 1; return acc; }, {});
      statusBox.innerHTML = [
        "<li><span>Claim 已提取</span><b>" + (counts.EXTRACTED || 0) + "</b></li>",
        "<li><span>原文已定位</span><b>" + (counts.LOCATED || 0) + "</b></li>",
        "<li><span>已关联证据</span><b>" + (counts.BOUND || 0) + "</b></li>",
        "<li><span>证据支持已核验</span><b>0</b></li>",
        "<li><span>尚未核验</span><b>" + claims.length + "</b></li>",
      ].join("");
      const evaluation = snap.evaluation;
      if (!evaluation) {
        notConnected.hidden = false;
        evalGrid.innerHTML = "";
        issuesBox.innerHTML = "";
        evalSource.textContent = "示例评价";
      } else {
        notConnected.hidden = true;
        evalGrid.innerHTML = evaluation.dimensions.map(function (d) {
          return '<div class="wb-eval-dim"><h4>' + U.esc(d.code) + " · " + U.esc(d.name) + "</h4>" +
            '<div class="wb-eval-score">' + U.esc(String(d.score)) + "</div><p>" + U.esc(d.reason) + "</p></div>";
        }).join("");
        issuesBox.innerHTML = (evaluation.issues || []).map(function (i) {
          return '<div class="wb-issue' + (i.level === "bad" ? " is-bad" : "") + '">' + U.esc(i.text) + "</div>";
        }).join("");
        evalSource.textContent = evaluation.source || "示例评价";
      }
      return;
    }

    /* ---------------- LIVE: canonical backend results only ---------------- */
    const bundle = APP.live.evaluationBundle || {};
    const part1 = bundle.part1 || null;
    const lock = bundle.fact_lock || null;
    const traces = bundle.claim_traces || [];
    const dims = bundle.dimensions || [];
    const dimName = global.WB.evaluation.DIMENSION_NAME || {};
    const items = (bundle.evidence_pack && bundle.evidence_pack.items) || [];
    const sources = (bundle.evidence_pack && bundle.evidence_pack.sources) || [];
    const itemById = {};
    items.forEach(function (it) { itemById[it.evidence_id] = it; });
    const srcById = {};
    sources.forEach(function (s) { srcById[s.source_id] = s; });

    const traceById = {};
    traces.forEach(function (t) { traceById[t.claim_id] = t; });
    const claims = ((bundle.claims || [])).filter(function (c) {
      const ids = bundle.content_version && bundle.content_version.claim_ids;
      return !ids || ids.length === 0 || ids.includes(c.claim_id);
    });
    claimBox.innerHTML = claims.length
      ? claims.map(function (c) {
        const trace = traceById[c.claim_id];
        const evText = (c.evidence_ids || []).map(function (id) {
          const it = itemById[id];
          const excerpt = it && it.spans && it.spans.length ? it.spans[0].text : "";
          return U.esc(id) + (excerpt ? "：" + U.esc(excerpt.slice(0, 140)) : "");
        }).join("；");
        return '<li class="wb-claim"><div>' + U.esc(c.text) + "</div>" +
          '<div class="wb-claim-meta"><code>' + U.esc(c.claim_id) + "</code>" +
          (trace ? "<span>Part 1：" + U.esc(trace.status) + "</span>" : "<span>Part 1：未记录</span>") +
          "<span>" + (evText || "无证据引用") + "</span>" +
          (trace && trace.detail ? "<span>" + U.esc(trace.detail) + "</span>" : "") +
          "</div></li>";
      }).join("")
      : '<li class="wb-muted">当前版本未返回 Claim 快照（证据包或 Claim Store 未绑定）。</li>';

    const p1Status = part1 ? (part1.status || "UNKNOWN") : "NOT_EVALUATED";
    statusBox.innerHTML = [
      "<li><span>Part 1 事实核验</span><b>" + U.esc(p1Status) + "</b></li>",
      "<li><span>阻断 Claim</span><b>" + U.esc(String((part1 && part1.blocking_claim_ids || []).length)) + "</b></li>",
      "<li><span>通过事实 Claim</span><b>" + U.esc(String((part1 && part1.passed_factual_claim_ids || []).length)) + "</b></li>",
      "<li><span>Fact Lock 受保护事实</span><b>" + U.esc(String(lock && lock.fact_count !== undefined ? lock.fact_count : 0)) + "</b></li>",
      "<li><span>Claim 快照</span><b>" + U.esc(String(claims.length)) + "</b></li>",
    ].join("");

    part1Detail.innerHTML = part1
      ? '<p><strong>Part 1：</strong>' + U.esc(p1Status) +
        (part1.semantic_status ? " · 语义：" + U.esc(part1.semantic_status) : "") +
        (part1.preservation_status ? " · 保护：" + U.esc(part1.preservation_status) : "") + "</p>" +
        (part1.blocking_claim_ids && part1.blocking_claim_ids.length
          ? '<p class="wb-warn-text">阻断 Claim：' + U.esc(part1.blocking_claim_ids.join("、")) + "</p>" : "") +
        (part1.reason ? '<p class="wb-muted">' + U.esc(part1.reason) + "</p>" : "")
      : '<p class="wb-muted">尚无 Part 1 核验结果。</p>';

    if (lock && lock.fact_count !== undefined) {
      factLockBox.hidden = false;
      factLockBox.innerHTML = "<h3>Fact Lock · " + U.esc(String(lock.fact_count)) + " 条受保护事实</h3>" +
        '<p class="wb-muted">版本 <code>' + U.esc(shortId(lock.version_id)) + "</code> · 评价 <code>" +
        U.esc(shortId(lock.evaluation_id)) + "</code> · SHA-256 <code>" + U.esc(shortId(lock.content_sha256)) + "</code></p>" +
        (lock.facts || []).map(function (f) {
          const evHtml = (f.evidence || []).map(function (ev) {
            const src = srcById[ev.source_ref];
            const link = src && src.uri
              ? '<a href="' + U.esc(src.uri) + '" target="_blank" rel="noopener">' + U.esc(src.title || src.uri) + "</a>"
              : U.esc(ev.source_ref || "来源未标注");
            return '<div class="wb-quote">证据 <code>' + U.esc(ev.evidence_id) + "</code> · " + link +
              (ev.source_locator ? " · " + U.esc(ev.source_locator) : "") +
              '<br>原文：' + U.esc(ev.original_excerpt || "（无原文摘录）") + "</div>";
          }).join("");
          return '<div class="wb-factlock-item"><strong>' + U.esc(f.statement) + "</strong>" +
            '<div class="wb-claim-meta"><code>' + U.esc(f.claim_id) + "</code></div>" + evHtml + "</div>";
        }).join("");
    } else {
      factLockBox.hidden = false;
      factLockBox.innerHTML = '<p class="wb-muted">未生成 Fact Lock：Part 1 未通过或尚无评价，不伪造受保护事实。</p>';
    }

    evidenceLinks.innerHTML = sources.length
      ? "<h3>证据原文与来源（本地 EvidencePack）</h3><ul>" + sources.map(function (s) {
        return "<li><code>" + U.esc(s.source_id) + "</code> " + U.esc(s.title || s.source_id) +
          (s.source_type ? "（" + U.esc(s.source_type) + "）" : "") +
          (s.uri ? ' · <a href="' + U.esc(s.uri) + '" target="_blank" rel="noopener">来源链接</a>' : "") + "</li>";
      }).join("") + "</ul>"
      : '<p class="wb-muted">当前未加载证据包来源。</p>';

    const evaluation = bundle.evaluation || null;
    if (!evaluation || !dims.length) {
      notConnected.hidden = false;
      evalGrid.innerHTML = "";
      issuesBox.innerHTML = "";
      evalSuggestions.innerHTML = "";
      evalSource.textContent = evaluation ? "Part 1 阻断 · 无 Part 3 评分" : "尚未评价";
      $("#part2Status").textContent = "NOT_CONNECTED";
    } else {
      notConnected.hidden = true;
      evalSource.textContent = (bundle.evaluation_id ? shortId(bundle.evaluation_id) : "") +
        (bundle.rubric_version ? " · " + bundle.rubric_version : "") + (bundle.reused ? " · 读取已有评价" : " · 本次评价");
      evalGrid.innerHTML = dims.map(function (d) {
        const name = dimName[d.dimension_id] || d.dimension_id;
        return '<div class="wb-eval-dim"><h4>' + U.esc(d.dimension_id) + " · " + U.esc(name) + "</h4>" +
          '<div class="wb-eval-score">' + U.esc(String(d.score)) + "</div>" +
          "<p>" + U.esc(d.rationale || "") + "</p>" +
          (d.problems && d.problems.length ? "<p class=\"wb-warn-text\">问题：" + U.esc(d.problems.join("；")) + "</p>" : "") +
          (d.revision_suggestion ? '<p class="wb-muted">建议：' + U.esc(d.revision_suggestion) + "</p>" : "") + "</div>";
      }).join("");
      const prio = (bundle.priority_issues || []).map(function (i) {
        return '<div class="wb-issue is-bad"><strong>' + U.esc(i.severity || "ISSUE") + " · " +
          U.esc(i.dimension_id || "") + "</strong> " + U.esc(i.problem || "") +
          (i.reason ? "（" + U.esc(i.reason) + "）" : "") + "</div>";
      });
      const legacy = (bundle.issues || []).map(function (t) { return '<div class="wb-issue">' + U.esc(t) + "</div>"; });
      issuesBox.innerHTML = prio.concat(legacy).join("");
      evalSuggestions.innerHTML = (bundle.revision_suggestions || []).length
        ? "<h3>修订建议（评价发现，非可执行指令）</h3><ul>" + (bundle.revision_suggestions || []).map(function (s) {
          return "<li><strong>" + U.esc(dimName[s.target_dimension] || s.target_dimension) + "</strong> · " +
            U.esc(s.problem || "") + " → " + U.esc(s.instruction || "") +
            (s.requires_fact_recheck ? "（需事实复核）" : "") + "</li>";
        }).join("") + "</ul>"
        : "";
      $("#part2Status").textContent = bundle.part2_status || "NOT_CONNECTED";
    }

    renderRevisionResults();
    renderVersionHistory();
  }

  function renderRevisionResults() {
    const box = $("#revisionResults");
    const status = $("#revisionStatus");
    const r = APP.live.revisionResult;
    if (APP.live.revisionRunning) {
      status.textContent = "正在优化…（同步接口，完成后展示各轮真实记录）";
      box.innerHTML = "";
      return;
    }
    if (!r) {
      status.textContent = "尚未执行";
      box.innerHTML = "";
      return;
    }
    status.textContent = "修订状态：" + U.esc(r.status) + " · " + U.esc(shortId(r.revision_id));
    const iterations = r.iterations || [];
    const baseScores = (r.base_evaluation && r.base_evaluation.dimensions) || [];
    const newScores = (r.new_evaluation && r.new_evaluation.dimensions) || [];
    const scoreTable = newScores.length
      ? "<h4>修订前后六维评分对比</h4><ul>" + newScores.map(function (d) {
        const before = baseScores.find(function (b) { return b.dimension_id === d.dimension_id; });
        return "<li>" + U.esc(d.dimension_id) + "：" + U.esc(before ? String(before.score) : "—") +
          " → <strong>" + U.esc(String(d.score)) + "</strong></li>";
      }).join("") + "</ul>"
      : "";
    box.innerHTML =
      '<div class="wb-revision-round"><h4>修订结果 · ' + U.esc(r.status) + "</h4>" +
      "<p>基类版本 <code>" + U.esc(shortId(r.base_version_id)) + "</code> → 新版本 <code>" +
      U.esc(shortId(r.new_version_id)) + "</code> · 新评价 <code>" + U.esc(shortId(r.new_evaluation_id)) + "</code></p>" +
      "<p>Fact Lock：" + (r.fact_lock && r.fact_lock.fact_count !== undefined
        ? U.esc(String(r.fact_lock.fact_count)) + " 条受保护事实"
        : U.esc(r.fact_lock && r.fact_lock.status ? r.fact_lock.status : "未建立")) + "</p>" +
      scoreTable +
      (iterations.length ? "<h4>真实轮次记录（" + iterations.length + " 轮）</h4>" + iterations.map(function (it, idx) {
        return '<div class="wb-revision-round"><h5>第 ' + (idx + 1) + ' 轮 · ' + U.esc(it.status || it.stop_reason || "") + "</h5>" +
          (it.content || it.new_content ? "<pre>" + U.esc(it.content || it.new_content) + "</pre>" : "") +
          "<p class=\"wb-muted\">" + U.esc(JSON.stringify(it).slice(0, 600)) + "</p></div>";
      }).join("") : "") +
      "</div>";
  }

  function renderVersionHistory() {
    const box = $("#versionHistory");
    const versions = APP.live.versions || [];
    if (APP.mode !== "live" || !versions.length) { box.innerHTML = ""; return; }
    box.innerHTML = "<h3>当前服务会话内容版本（内存 Store，不跨重启持久化）</h3><ul>" +
      versions.map(function (v) {
        const active = APP.live.content && APP.live.content.content_version_id === v.content_version_id;
        return "<li><code>" + U.esc(shortId(v.content_version_id)) + "</code> · " +
          U.esc(v.content_role || "legacy") + " · " + U.esc(v.language || "—") +
          " · " + U.esc(v.status || "Draft") + (active ? " · <strong>当前显示</strong>" : "") +
          ' · <button type="button" class="wb-link-btn" data-view-version="' + U.esc(v.content_version_id) + '">查看</button></li>';
      }).join("") + "</ul>";
    $$("[data-view-version]").forEach(function (b) {
      b.addEventListener("click", function () { viewVersion(b.getAttribute("data-view-version")); });
    });
  }

  async function refreshVersionHistory() {
    if (APP.mode !== "live" || !APP.live.taskId) return;
    const res = await global.WB.storyApi.listContentVersions(APP.live.taskId);
    if (res.ok && Array.isArray(res.data)) {
      APP.live.versions = res.data;
      renderVersionHistory();
    }
  }

  async function loadEvaluationForVersion(versionId, readOnly) {
    if (APP.mode !== "live" || !versionId) return;
    const bundle = await global.WB.evaluation.loadFormalBundle(
      versionId, APP.live.taskId || "", "", Boolean(readOnly)
    );
    if (bundle.status === "SUCCEEDED") {
      APP.live.evaluationBundle = bundle;
      APP.live.evalError = null;
    } else if (bundle.status === "FAILED") {
      APP.live.evalError = bundle.error || "评价读取失败";
    }
    renderAudit();
    renderApprove();
    return bundle;
  }

  async function viewVersion(versionId) {
    const v = (APP.live.versions || []).find(function (x) { return x.content_version_id === versionId; });
    if (!v) { U.toast("版本不在当前会话中", "bad"); return; }
    APP.live.activeRole = v.content_role === "master" ? "master" : "target";
    APP.live.content = {
      text: v.content,
      content_version_id: v.content_version_id,
      version: shortId(v.content_version_id),
      label: v.content_role === "master" ? "中文母稿" : "目标稿",
    };
    APP.live.revisionResult = null;
    APP.live.genStatus = "查看版本 " + shortId(v.content_version_id);
    renderCreate();
    renderAudit();
    renderApprove();
    await loadEvaluationForVersion(v.content_version_id, true);
    U.toast("已切换到 " + shortId(v.content_version_id) + "（仅当前服务会话内存）");
  }

  function bindAudit() {
    $("#btnRevise").addEventListener("click", reviseContent);
    $("#btnRunEval").addEventListener("click", function () { runEvaluation({}); });
    $("#btnRunRevision").addEventListener("click", runRevision);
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

  async function runEvaluation(opts) {
    const snap = currentSnapshot();
    const btn = $("#btnRunEval");
    if (APP.mode === "demo") {
      if (!snap || !snap.content) { U.toast("没有内容版本，无法评价", "bad"); return; }
      U.setLoading(btn, true);
      try {
        await global.WB.evaluation.evaluateContent({
          task_id: snap.task && snap.task.task_id,
          content_version_id: "demo-content-v" + snap.content.version,
          mode: "demo",
        }, "demo");
        renderShell();
        renderAudit();
        U.toast("已生成示例评价（DEMO，非真实 Skill）");
      } finally { U.setLoading(btn, false); }
      return;
    }
    const content = APP.live.content;
    if (!content || !content.content_version_id) { U.toast("没有正式内容版本，无法评价", "bad"); return; }
    APP.live.evalRunning = true;
    renderAudit();
    $("#evalNotConnected").hidden = false;
    $("#evalNotConnected").innerHTML = "<strong>正在执行 Part 1 / Part 3 评价…</strong><p>读取已有评价或调用真实评价模型，不生成虚假分数。</p>";
    try {
      const expectedSha256 = await sha256Hex(content.text);
      const bundle = await global.WB.evaluation.evaluateContent({
        task_id: APP.live.taskId,
        content_version_id: content.content_version_id,
        expected_content_sha256: expectedSha256,
        mode: "live",
      }, "live");
      if (bundle.status === "SUCCEEDED") {
        APP.live.evaluationBundle = bundle;
        APP.live.evalError = null;
        U.toast(bundle.reused
          ? "已读取已有评价：" + (bundle.result_status || "")
          : "评价完成：" + (bundle.result_status || ""));
      } else {
        APP.live.evalError = bundle.error || "评价失败";
        U.toast(APP.live.evalError, "bad");
      }
      await refreshVersionHistory();
      renderAudit();
      renderApprove();
    } finally {
      APP.live.evalRunning = false;
      $("#evalNotConnected").innerHTML = "<strong>尚无真实评价</strong><p>未评价或被 Part 1 阻断的内容不生成任何分数。DEMO 模式展示的是标注为「示例评价」的交互示意。</p>";
      renderAudit();
    }
  }

  async function runRevision() {
    if (APP.mode !== "live") { U.toast("DEMO 请使用上方修改说明", "bad"); return; }
    const bundle = APP.live.evaluationBundle;
    const content = APP.live.content;
    if (!bundle || !bundle.evaluation || !bundle.evaluation_id || !content) {
      U.toast("需要已评价的正式内容版本才能执行自主修订", "bad"); return;
    }
    if (APP.live.revisionRunning) return;
    APP.live.revisionRunning = true;
    $("#revisionStatus").textContent = "正在优化…（后端同步接口，完成后展示各轮真实记录）";
    renderAudit();
    try {
      const expectedSha256 = await sha256Hex(content.text);
      const res = await global.WB.storyApi.runRevision({
        content_version_id: content.content_version_id,
        evaluation_id: bundle.evaluation_id,
        task_id: APP.live.taskId || "",
        expected_content_sha256: expectedSha256,
        max_iterations: 1,
      });
      if (!res.ok) {
        const err = res.error || {};
        APP.live.evalError = "自主修订失败：" + (err.code ? err.code + ": " : "") + (err.message || "");
        $("#revisionStatus").textContent = "修订失败：" + (err.code || "REVISION_FAILED");
        U.toast(APP.live.evalError, "bad");
        return;
      }
      APP.live.revisionResult = res.data;
      APP.live.evalError = null;
      if (res.data && res.data.new_version_id) {
        await refreshVersionHistory();
        await loadEvaluationForVersion(res.data.new_version_id, true);
      }
      U.toast("自主修订完成：" + (res.data && res.data.status ? res.data.status : "OK"));
    } finally {
      APP.live.revisionRunning = false;
      renderAudit();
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
        U.toast("LIVE 自由文本修改意见未接通：请使用「执行自主优化与复评」。", "bad");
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
    const isDemo = APP.mode === "demo";
    const bundle = APP.live.evaluationBundle || {};
    const p1Status = isDemo ? "示例：4 条 Claim，0 条已核验"
      : (bundle.part1 ? bundle.part1.status || "UNKNOWN" : "尚未核验");
    const evalStatus = isDemo ? "示例评价（非真实 Skill）"
      : (bundle.evaluation ? (bundle.result_status || "已评价") + " · " + shortId(bundle.evaluation_id) : "尚未评价");
    const issues = isDemo ? "工时说法缺一手来源；人物细节需真实访谈"
      : ((bundle.priority_issues || []).length ? bundle.priority_issues.map(function (i) { return i.problem || i.dimension_id || ""; }).join("；") : "—");
    const lock = isDemo ? null : bundle.fact_lock;
    summary.innerHTML = [
      "<dt>任务</dt><dd>" + U.esc((snap.task && snap.task.topic) || "—") + "</dd>",
      "<dt>方案</dt><dd>" + U.esc(plan ? plan.title + "（v" + plan.version + "）" : "—") + "</dd>",
      "<dt>内容版本</dt><dd>" + U.esc(content ? (isDemo ? "v" + content.version : shortId(content.content_version_id)) : "—") + "</dd>",
      "<dt>Part 1 事实核验</dt><dd>" + U.esc(p1Status) + "</dd>",
      "<dt>Fact Lock</dt><dd>" + U.esc(lock && lock.fact_count !== undefined ? String(lock.fact_count) + " 条受保护事实" : "未建立") + "</dd>",
      "<dt>内容评价</dt><dd>" + U.esc(evalStatus) + "</dd>",
      "<dt>Part 2</dt><dd>NOT_CONNECTED</dd>",
      "<dt>未解决问题</dt><dd>" + U.esc(issues) + "</dd>",
      "<dt>Gate C</dt><dd>" + (isDemo && snap.approved ? "已批准（DEMO）" : "未批准（fail-closed）") + "</dd>",
    ].join("");

    if (isDemo) {
      gap.hidden = true;
      approveBtn.disabled = !content || Boolean(snap.approved);
      reason.textContent = snap.approved ? "" : "DEMO 模式允许完成模拟审核。";
      done.hidden = !snap.approved;
      if (snap.approved) done.textContent = "DEMO 已完成：六阶段全链路已走通（演示数据）。";
    } else {
      gap.hidden = false;
      approveBtn.disabled = true;
      reason.textContent = "LIVE 保持 Gate C 阻断：需要可信人工审核身份与服务端持久化 ACCEPT 精确绑定；本轮未接入身份验证，不得由前端伪造。";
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

  /* mode switching removed: LIVE is the only mode (2026-12-29 cleanup) */

  async function restoreLive() {
    const id = APP.live.taskId || localStorage.getItem("wb.live.taskId");
    if (!id) return;
    APP.live.taskId = id;
    const atRequest = APP.live.snapshot;
    const res = await global.WB.storyApi.getTask(id);
    if (APP.mode !== "live" || APP.live.taskId !== id || APP.live.snapshot !== atRequest) return;
    if (res.ok) {
      APP.live.snapshot = res.data;
      APP.ui.stage = res.data.workflow.stage;
      await refreshVersionHistory();
      const target = (APP.live.versions || []).slice().reverse().find(function (v) {
        return v.content_role === "target";
      });
      if (target) {
        APP.live.createData = null;
        APP.live.activeRole = "target";
        APP.live.content = {
          text: target.content,
          content_version_id: target.content_version_id,
          version: shortId(target.content_version_id),
          label: "英语目标稿",
        };
        APP.live.genStatus = "已恢复当前会话版本 " + shortId(target.content_version_id);
        await loadEvaluationForVersion(target.content_version_id, true);
      }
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
    $("#drawerScrim").addEventListener("click", function () {
      document.querySelector(".wb-shell").classList.remove("is-ctx-open");
      this.hidden = true;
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

    // 用户导航（2026-12-29 UX 重构）
    $$(".wb-nav-item").forEach(function (b) {
      b.addEventListener("click", function () { showNav(b.getAttribute("data-nav")); });
    });
    const kgSearch = $("#kgSearch");
    if (kgSearch) {
      // 服务端检索有网络开销，输入做 400ms 防抖，避免每敲一个字就发一次请求。
      let kgSearchTimer = null;
      kgSearch.addEventListener("input", function () {
        const value = kgSearch.value;
        if (kgSearchTimer) clearTimeout(kgSearchTimer);
        kgSearchTimer = setTimeout(function () { filterKG(value); }, 400);
      });
    }
  }

  async function boot() {
    bindShell();
    bindDefine();
    bindGround();
    bindPlan();
    bindPlanRecovery();
    bindCreate();
    bindAudit();
    bindApprove();

    await restoreLive();
    renderShell();
    setView(APP.ui.stage || "DEFINE");
    renderGround();
    renderPlan();
    renderCreate();
    renderAudit();
    renderApprove();
  }

  global.WB.app = APP;
  global.WB.showNav = showNav;
  global.WB.getActiveTaskId = function () { return APP.live.taskId || ""; };
  document.addEventListener("DOMContentLoaded", boot);
})(window);
