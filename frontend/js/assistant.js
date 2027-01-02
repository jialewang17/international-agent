/* ChinaStory 智能助手 v3：任务引导 / 图谱问答 / 评论回应 / 证据速查
   全部走正式只读 API 与既有评论回复链路；绝不编造事实或证据。 */
(() => {
  "use strict";

  const root = document.createElement("div");
  root.className = "cs-assistant-root";
  root.innerHTML = `
    <div class="cs-fab-hint" id="csFabHint">智能助手 · 点我</div>
    <button type="button" class="cs-assistant-fab" id="csFab" aria-label="打开智能助手" aria-expanded="false">
      <span class="cs-fab-ring"></span>
      <svg viewBox="0 0 48 48" aria-hidden="true">
        <defs><linearGradient id="csG" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#3FD8C6"/><stop offset="1" stop-color="#C39A5A"/>
        </linearGradient></defs>
        <path d="M24 7 L29 17 L40 19 L32 27 L34 39 L24 33 L14 39 L16 27 L8 19 L19 17 Z"
              fill="none" stroke="url(#csG)" stroke-width="2.4" stroke-linejoin="round"/>
        <circle cx="24" cy="24" r="3.4" fill="#EAFBF8"/>
      </svg>
      <span class="cs-fab-dot"></span>
    </button>

    <div class="cs-assistant-panel" id="csPanel" role="dialog" aria-label="智能助手" hidden>
      <div class="cs-assistant-head">
        <div class="cs-head-logo" aria-hidden="true">故</div>
        <div class="cs-head-text">
          <div class="cs-assistant-title">ChinaStory 智能助手</div>
          <div class="cs-assistant-sub"><span class="cs-dot" id="csKgDot"></span><span id="csKgLabel">正在检查图谱…</span></div>
        </div>
        <button type="button" class="cs-assistant-close" id="csClose" aria-label="关闭助手">✕</button>
      </div>

      <div class="cs-assistant-tabs" role="tablist">
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="guide" aria-selected="true">引导</button>
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="ask" aria-selected="false">图谱问答</button>
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="reply" aria-selected="false">评论回应</button>
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="evidence" aria-selected="false">证据速查</button>
      </div>

      <div class="cs-assistant-body">
        <section data-section="guide">
          <div class="cs-guide-hero">
            <div class="cs-guide-kicker" id="csStageKicker">当前阶段 · Define</div>
            <h3 id="csGuideTitle">先定一个中国故事主题</h3>
            <p id="csGuideDesc">输入主题，系统会先从知识库与图谱检索可核验证据，再给出可选方向。</p>
          </div>
          <div class="cs-guide-actions" id="csGuideActions"></div>
          <div class="cs-block-title">快捷入口</div>
          <div class="cs-shortcuts">
            <button type="button" class="cs-chip-btn" data-nav="studio">回到创作台</button>
            <button type="button" class="cs-chip-btn" data-nav="evidence">故事证据</button>
            <button type="button" class="cs-chip-btn" data-nav="kg">知识图谱全貌</button>
            <button type="button" class="cs-chip-btn" data-tab-go="ask">查图谱事实</button>
            <button type="button" class="cs-chip-btn" data-tab-go="reply">写评论回应</button>
          </div>
          <div class="cs-block-title">常见问题</div>
          <div class="cs-faq">
            <details><summary>为什么主题要先检索证据？</summary><p>项目规范要求每个事实主张都能对应可核验来源，检索不足时不会硬编，避免生成无据内容。</p></details>
            <details><summary>目标受众必须填吗？</summary><p>选填。必填只有内容形式、目标语言和传播平台；留空时系统会按主题与平台自动适配表达。</p></details>
            <details><summary>为什么「敦煌壁画」检索不到证据？</summary><p>当前接入的是 6114 份非物质文化遗产事实库，覆盖苏绣、年画、剪纸、昆曲等非遗主题；敦煌壁画属物质文化遗产，库内没有可核验条目。此时可在 Ground 页返回重选主题、补充带来源的资料，或先生成明确标注「未核验」的灵感草稿。</p></details>
            <details><summary>为什么方向生成需要一些时间？</summary><p>系统会同时生成多个叙事方向并对每个方向做证据充分性检查（Gate A），通常 30–90 秒；完成后可直接在创作台选择。</p></details>
          </div>
        </section>

        <section data-section="ask" hidden>
          <p class="cs-section-lede">输入关键词，直接检索非遗图谱中的真实事实与原文证据。</p>
          <div class="cs-search-row">
            <input type="text" id="csAskInput" placeholder="例如：苏绣、传承人、民间文学" />
            <button type="button" class="cs-btn" id="csAskBtn">检索</button>
          </div>
          <div class="cs-quick-topics">
            <button type="button" class="cs-chip-btn" data-ask="苏绣">苏绣</button>
            <button type="button" class="cs-chip-btn" data-ask="传承人">传承人</button>
            <button type="button" class="cs-chip-btn" data-ask="国家级">国家级非遗</button>
            <button type="button" class="cs-chip-btn" data-ask="民间文学">民间文学</button>
          </div>
          <div id="csAskResult" class="cs-result"></div>
        </section>

        <section data-section="reply" hidden>
          <p class="cs-section-lede">基于 ABSA 主题识别 + 外交部表态证据库，生成可追溯的评论回应。</p>
          <div class="cs-field">
            <label for="csReplyComment">海外评论原文（必填）</label>
            <textarea id="csReplyComment" rows="3" placeholder="粘贴需要回应的评论…"></textarea>
          </div>
          <div class="cs-field-row">
            <div class="cs-field"><label for="csReplyLang">回复语言</label>
              <select id="csReplyLang"><option value="English">English</option><option value="中文">中文</option>
                <option value="Japanese">日本語</option><option value="Korean">한국어</option>
                <option value="French">Français</option><option value="German">Deutsch</option></select></div>
            <div class="cs-field"><label for="csReplyPlatform">平台</label>
              <select id="csReplyPlatform"><option value="twitter">X / Twitter</option><option value="instagram">Instagram</option>
                <option value="youtube">YouTube</option><option value="tiktok">TikTok</option></select></div>
          </div>
          <div class="cs-field-row">
            <div class="cs-field"><label for="csReplyTone">语气</label>
              <select id="csReplyTone"><option value="serious">认真专业</option><option value="friendly">亲切友好</option><option value="humorous">轻松幽默</option></select></div>
            <div class="cs-field"><label for="csReplyPost">原贴文（选填）</label>
              <input id="csReplyPost" type="text" placeholder="提供上下文更准" /></div>
          </div>
          <div class="cs-actions"><button type="button" class="cs-btn" id="csReplyBtn">生成回应</button></div>
          <div id="csReplyResult" class="cs-result"></div>
        </section>

        <section data-section="evidence" hidden>
          <p class="cs-section-lede">当前故事用到的可核验证据，可快速筛选定位。</p>
          <div class="cs-search-row">
            <input type="text" id="csEvFilter" placeholder="在当前故事证据中筛选…" />
            <button type="button" class="cs-btn cs-btn-ghost" id="csEvRefresh">刷新</button>
          </div>
          <div id="csEvResult" class="cs-result"></div>
        </section>
      </div>
    </div>`;
  document.body.appendChild(root);

  const $ = (sel) => root.querySelector(String(sel).startsWith("#") ? sel : "#" + sel);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeUrl = (u) => { try { const x = new URL(String(u)); return /^https?:$/.test(x.protocol) ? x.href : ""; } catch (_) { return ""; } };
  const host = (u) => { try { return new URL(u).hostname; } catch (_) { return String(u || ""); } };

  let taskEvidence = [];
  let taskSources = {};

  function setOpen(open) {
    $("#csPanel").hidden = !open;
    $("#csFab").setAttribute("aria-expanded", open ? "true" : "false");
    $("#csFab").setAttribute("aria-label", open ? "关闭智能助手" : "打开智能助手");
    $("#csFabHint").classList.toggle("is-hidden", open);
    if (open) { checkKg(); renderGuide(); }
  }
  function setTab(name) {
    root.querySelectorAll(".cs-assistant-tab").forEach((b) =>
      b.setAttribute("aria-selected", b.getAttribute("data-tab") === name ? "true" : "false"));
    root.querySelectorAll("[data-section]").forEach((s) => { s.hidden = s.getAttribute("data-section") !== name; });
    if (name === "evidence") loadEvidence();
    if (name === "guide") renderGuide();
  }
  async function getJSON(url, opts) {
    const res = await fetch(url, Object.assign({ headers: { "Accept": "application/json" } }, opts || {}));
    return await res.json().catch(() => ({}));
  }
  async function postJSON(url, body) {
    return await getJSON(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  async function checkKg() {
    try {
      const d = await getJSON("/api/kg/status?probe=true");
      const ok = Boolean(d && d.connected);
      $("#csKgDot").className = "cs-dot " + (ok ? "ok" : "warn");
      $("#csKgLabel").textContent = ok
        ? "图谱已连接 · " + (d.backend === "ich_obsidian" ? "非遗事实库" : "Neo4j")
        : "图谱暂不可用";
    } catch (_) {
      $("#csKgDot").className = "cs-dot warn";
      $("#csKgLabel").textContent = "图谱连接检查失败";
    }
  }

  function renderGuide() {
    const stage = (window.WB && window.WB.app && window.WB.app.ui && window.WB.app.ui.stage) || "DEFINE";
    const map = {
      DEFINE: ["先定一个中国故事主题", "输入主题后，系统会从知识库与图谱检索可核验证据；也可附上你手头的材料。"],
      GROUND: ["证据已整理，准备选方向", "确认证据摘要与来源后进入 Plan，系统会给出有依据的叙事方向。"],
      PLAN: ["选一个你认可的叙事方向", "确认内容形式、目标语言与传播平台（受众选填），再生成成稿。"],
      CREATE: ["成稿生成中 / 已生成", "成稿会保留来源与证据链，可继续做事实核查与修改。"],
      REVISE_AUDIT: ["核查事实并按需优化", "逐句对照证据，确认无误后进入最终审核。"],
      APPROVE: ["最后一步：人工批准", "确认内容与来源无误后批准，完成闭环。"],
    };
    const [title, desc] = map[stage] || map.DEFINE;
    $("#csStageKicker").textContent = "当前阶段 · " + stage;
    $("#csGuideTitle").textContent = title;
    $("#csGuideDesc").textContent = desc;
    const actions = [];
    if (stage === "DEFINE") actions.push('<button type="button" class="cs-btn" data-act="focus-topic">去填写主题</button>');
    if (stage === "PLAN") actions.push('<button type="button" class="cs-btn" data-nav="studio">去选方向</button>');
    actions.push('<button type="button" class="cs-btn cs-btn-ghost" data-nav="kg">看看知识图谱</button>');
    $("#csGuideActions").innerHTML = actions.join("");
  }

  async function askGraph(topic) {
    const q = String(topic || "").trim();
    if (!q) return;
    $("#csAskInput").value = q;
    const box = $("#csAskResult");
    box.innerHTML = '<div class="cs-loading">正在检索图谱证据…</div>';
    try {
      const d = await postJSON("/api/kg/preview", { topic: q });
      if (!d || !d.ok) { box.innerHTML = '<div class="cs-msg err">' + esc((d && d.reason) || "图谱检索失败") + "</div>"; return; }
      const recs = d.records || [];
      if (!recs.length) { box.innerHTML = '<div class="cs-empty">图谱中没有与「' + esc(q) + '」直接相关的事实，换个关键词试试。</div>'; return; }
      box.innerHTML =
        '<div class="cs-meta-line">命中 ' + recs.length + ' 条可溯源事实' +
        '<button type="button" class="cs-link-btn" data-nav="kg">打开全图 →</button></div>' +
        '<div class="cs-card-list">' + recs.slice(0, 30).map((r) => {
          const url = safeUrl(r.source_url);
          return '<article class="cs-fact-card">' +
            '<div class="cs-fact-title">' + esc(r.statement) + "</div>" +
            (r.excerpt ? '<div class="cs-fact-excerpt">' + esc(r.excerpt).slice(0, 180) + "</div>" : "") +
            '<div class="cs-fact-foot">' +
            (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(r.source_title || host(url)) + " ↗</a>" : esc(r.source_title || "图谱证据")) +
            "</div></article>";
        }).join("") + "</div>";
    } catch (_) {
      box.innerHTML = '<div class="cs-msg err">检索失败，请稍后重试。</div>';
    }
  }

  async function loadEvidence() {
    const box = $("#csEvResult");
    const tid = window.WB && typeof window.WB.getActiveTaskId === "function" ? window.WB.getActiveTaskId() : "";
    if (!tid) { taskEvidence = []; box.innerHTML = '<div class="cs-empty">还没有进行中的任务。先在创作台创建一个主题吧。</div>'; return; }
    box.innerHTML = '<div class="cs-loading">正在读取当前故事证据…</div>';
    try {
      const res = await getJSON("/api/story-tasks/" + encodeURIComponent(tid));
      const data = res && res.data !== undefined ? res.data : res;
      const ground = (data && data.ground) || {};
      taskEvidence = ground.evidence_items || (data && data.evidence_index) || [];
      taskSources = {};
      (ground.sources || []).forEach((s) => { if (s && s.source_id) taskSources[s.source_id] = s; });
      renderEvidence();
    } catch (_) {
      box.innerHTML = '<div class="cs-msg err">读取任务证据失败。</div>';
    }
  }
  function renderEvidence() {
    const box = $("#csEvResult");
    const q = ($("#csEvFilter").value || "").trim().toLowerCase();
    const rows = q ? taskEvidence.filter((x) => String(x.statement || "").toLowerCase().includes(q)) : taskEvidence;
    if (!rows.length) { box.innerHTML = '<div class="cs-empty">' + (q ? "没有匹配的证据。" : "当前任务暂无证据条目。") + "</div>"; return; }
    box.innerHTML = '<div class="cs-meta-line">共 ' + rows.length + ' 条证据' +
      '<button type="button" class="cs-link-btn" data-nav="evidence">在故事证据页查看 →</button></div>' +
      '<div class="cs-card-list">' + rows.map((r) => {
        const src = taskSources[r.source_id] || {};
        const url = safeUrl(src.uri);
        const label = url ? esc(src.title || host(url)) : (src.uri && /^https?:/i.test(src.uri) ? esc(src.uri) : "本地证据库");
        return '<article class="cs-fact-card"><div class="cs-fact-title">' + esc(r.statement) +
          '</div><div class="cs-fact-foot">' +
          (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + label + " ↗</a>" : label) +
          "</div></article>";
      }).join("") + "</div>";
  }

  async function generateReply() {
    const comment = ($("#csReplyComment").value || "").trim();
    const box = $("#csReplyResult");
    if (!comment) { box.innerHTML = '<div class="cs-msg err">请先粘贴评论原文。</div>'; return; }
    const btn = $("#csReplyBtn");
    btn.disabled = true; btn.textContent = "生成中…";
    box.innerHTML = '<div class="cs-loading">正在识别主题并检索外交部证据…</div>';
    try {
      const body = {
        comment,
        language: $("#csReplyLang").value || "English",
        tone: $("#csReplyTone").value || "serious",
        platform: $("#csReplyPlatform").value || "twitter",
      };
      const post = ($("#csReplyPost").value || "").trim();
      if (post) body.post = post;
      const r = await postJSON("/api/replies/generate", body);
      const data = (r && r.data) || r || {};
      const reply = String(data.reply || "").trim();
      if (r && r.ok === false || !reply) {
        box.innerHTML = '<div class="cs-msg err">' + esc(data.error || "生成失败，请稍后重试") + "</div>"; return;
      }
      box.innerHTML = '<div class="cs-reply-out">' + esc(reply) + "</div>" +
        '<div class="cs-actions"><button type="button" class="cs-btn cs-btn-ghost" id="csCopyReply">复制回复</button></div>';
      const copy = $("#csCopyReply");
      if (copy) copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(reply); copy.textContent = "已复制 ✓"; }
        catch (_) { copy.textContent = "复制失败，请手动选择"; }
      });
    } catch (_) {
      box.innerHTML = '<div class="cs-msg err">生成失败，请检查网络后重试。</div>';
    } finally {
      btn.disabled = false; btn.textContent = "生成回应";
    }
  }

  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#csPanel").hidden) setOpen(false); });
  root.querySelectorAll(".cs-assistant-tab").forEach((b) =>
    b.addEventListener("click", () => setTab(b.getAttribute("data-tab"))));
  root.addEventListener("click", (e) => {
    if (e.target.closest("#csFab")) { setOpen($("#csPanel").hidden); return; }
    if (e.target.closest("#csClose")) { setOpen(false); return; }
    const tabGo = e.target.closest("[data-tab-go]");
    if (tabGo) { setTab(tabGo.getAttribute("data-tab-go")); return; }
    const nav = e.target.closest("[data-nav]");
    if (nav) {
      const name = nav.getAttribute("data-nav");
      if (window.WB && typeof window.WB.showNav === "function") window.WB.showNav(name);
      setOpen(false);
      return;
    }
    const act = e.target.closest("[data-act]");
    if (act && act.getAttribute("data-act") === "focus-topic") {
      if (window.WB && typeof window.WB.showNav === "function") window.WB.showNav("studio");
      const inp = document.querySelector("#topicInput") || document.querySelector('input[placeholder*="苏绣"]');
      if (inp) setTimeout(() => inp.focus(), 120);
      setOpen(false);
      return;
    }
    const ask = e.target.closest("[data-ask]");
    if (ask) askGraph(ask.getAttribute("data-ask"));
  });
  $("#csAskBtn").addEventListener("click", () => askGraph($("#csAskInput").value));
  $("#csAskInput").addEventListener("keydown", (e) => { if (e.key === "Enter") askGraph($("#csAskInput").value); });
  $("#csReplyBtn").addEventListener("click", generateReply);
  $("#csEvRefresh").addEventListener("click", loadEvidence);
  $("#csEvFilter").addEventListener("input", renderEvidence);

  checkKg(); renderGuide();
})();
