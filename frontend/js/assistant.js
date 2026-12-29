/* ChinaStory 小助手：流程帮助 / 评论回复 / 图谱查询（全走正式 API） */
(() => {
  "use strict";

  const root = document.createElement("div");
  root.className = "cs-assistant-root";
  root.innerHTML = `
    <button type="button" class="cs-assistant-fab" id="csFab" aria-label="打开小助手" aria-expanded="false">
      <svg viewBox="0 0 64 64" aria-hidden="true">
        <defs>
          <linearGradient id="csVisor" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stop-color="#25f0e6"/>
            <stop offset="1" stop-color="#0e7c86"/>
          </linearGradient>
        </defs>
        <path d="M14 22 L10 8 L24 15 Z" fill="#dfe9e8"/>
        <path d="M50 22 L54 8 L40 15 Z" fill="#dfe9e8"/>
        <rect x="10" y="14" width="44" height="36" rx="14" fill="#f2f7f6" stroke="#c5d6d4"/>
        <rect x="16" y="24" width="32" height="13" rx="6.5" fill="url(#csVisor)"/>
        <rect x="20" y="28" width="10" height="5" rx="2.5" fill="#eafffd" opacity="0.85"/>
        <circle cx="32" cy="55" r="7" fill="#e7efee"/>
        <rect x="26" y="53" width="12" height="4" rx="2" fill="#0e7c86"/>
      </svg>
    </button>
    <div class="cs-assistant-panel" id="csPanel" role="dialog" aria-label="小助手" hidden>
      <div class="cs-assistant-head">
        <svg viewBox="0 0 64 64" aria-hidden="true">
          <path d="M14 22 L10 8 L24 15 Z" fill="#9fc6c3"/>
          <path d="M50 22 L54 8 L40 15 Z" fill="#9fc6c3"/>
          <rect x="10" y="14" width="44" height="36" rx="14" fill="#1d4a4e"/>
          <rect x="16" y="24" width="32" height="13" rx="6.5" fill="#2fd1c5"/>
        </svg>
        <div>
          <div class="cs-assistant-title">小助手</div>
          <div class="cs-assistant-sub">流程引导 · 评论回复 · 图谱查询</div>
        </div>
        <button type="button" class="cs-assistant-close" id="csClose" aria-label="关闭小助手">✕</button>
      </div>
      <div class="cs-assistant-tabs" role="tablist">
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="help" aria-selected="true">怎么用</button>
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="reply" aria-selected="false">评论回复</button>
        <button type="button" class="cs-assistant-tab" role="tab" data-tab="kg" aria-selected="false">知识图谱</button>
      </div>
      <div class="cs-assistant-body">
        <section data-pane="help">
          <ul class="cs-help-stage">
            <li><span class="idx">1</span><span><b>定义任务</b>：写下主题和你手里的材料。</span></li>
            <li><span class="idx">2</span><span><b>检索证据</b>：本地知识库 + 苏绣知识图谱（自动）。</span></li>
            <li><span class="idx">3</span><span><b>审查方向</b>：证据不足的方向会被直接排除。</span></li>
            <li><span class="idx">4</span><span><b>确认方案</b>：你确认后才正式生成。</span></li>
            <li><span class="idx">5</span><span><b>事实核验</b>：逐句核对，通过才建事实锁。</span></li>
            <li><span class="idx">6</span><span><b>修订与终审</b>：Gate C 人工批准，模型不能自批。</span></li>
          </ul>
          <div class="cs-help-facts">三条事实安全线：生成前限制方向（Gate A）→ 生成后核验陈述（Part 1）→ 修改中保护已核验事实（Fact Lock）。被阻断说明证据不足，不是故障。</div>
          <div class="cs-kg-line">
            <span class="cs-dot" id="csKgDot"></span>
            <span id="csKgText">正在检查知识图谱连接…</span>
            <button type="button" class="cs-btn cs-btn-ghost" id="csKgRetry" style="margin-left:auto;padding:4px 10px;font-size:12px;">重检</button>
          </div>
        </section>
        <section data-pane="reply" hidden>
          <div class="cs-field">
            <label for="csReplyComment">网友评论（必填）</label>
            <textarea id="csReplyComment" rows="3" placeholder="粘贴要回复的评论，例如：中国刺绣不就是机器绣的花纹吗？"></textarea>
          </div>
          <div class="cs-field">
            <label for="csReplyPost">原贴文内容（选填，提供上下文更准）</label>
            <textarea id="csReplyPost" rows="2" placeholder="贴文正文或链接摘录"></textarea>
          </div>
          <div class="cs-field">
            <label for="csReplyLang">回复语言</label>
            <input id="csReplyLang" type="text" value="English" />
          </div>
          <button type="button" class="cs-btn" id="csReplyBtn">生成回复</button>
          <div id="csReplyMsg"></div>
          <div class="cs-reply-out" id="csReplyOut" hidden></div>
        </section>
        <section data-pane="kg" hidden>
          <div class="cs-field">
            <label for="csKgTopic">查询主题（当前图谱覆盖苏绣）</label>
            <input id="csKgTopic" type="text" value="苏绣" placeholder="例如：苏绣"/>
          </div>
          <button type="button" class="cs-btn" id="csKgBtn">查询图谱</button>
          <div id="csKgMsg"></div>
          <div id="csKgResults"></div>
        </section>
      </div>
    </div>
  `;
  document.body.appendChild(root);

  const $ = (id) => document.getElementById(id);
  const panel = $("csPanel");
  const fab = $("csFab");

  function setOpen(open) {
    panel.hidden = !open;
    fab.setAttribute("aria-expanded", String(open));
    fab.setAttribute("aria-label", open ? "关闭小助手" : "打开小助手");
  }
  fab.addEventListener("click", () => setOpen(panel.hidden));
  $("csClose").addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !panel.hidden) setOpen(false);
  });

  // 页签
  for (const tab of root.querySelectorAll(".cs-assistant-tab")) {
    tab.addEventListener("click", () => {
      for (const t of root.querySelectorAll(".cs-assistant-tab")) {
        t.setAttribute("aria-selected", String(t === tab));
      }
      for (const pane of root.querySelectorAll("[data-pane]")) {
        pane.hidden = pane.dataset.pane !== tab.dataset.tab;
      }
    });
  }

  function msg(id, text, kind) {
    const box = $(id);
    box.innerHTML = "";
    if (!text) return;
    const div = document.createElement("div");
    div.className = "cs-msg " + (kind || "info");
    div.textContent = text;
    box.appendChild(div);
  }

  async function post(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const d = data.detail;
      throw new Error(typeof d === "string" ? d : d?.reason || d?.message || `请求失败（${res.status}）`);
    }
    return data;
  }

  // --- 图谱连接状态 ---
  async function checkKg() {
    const dot = $("csKgDot");
    const text = $("csKgText");
    dot.className = "cs-dot";
    text.textContent = "正在检查知识图谱连接…";
    try {
      const res = await fetch("/api/kg/status?probe=true");
      const s = await res.json();
      if (s.configured && s.connected) {
        dot.className = "cs-dot ok";
        text.textContent = `知识图谱已连接（${s.uri_host}）`;
      } else if (s.configured) {
        dot.className = "cs-dot warn";
        text.textContent = "知识图谱已配置但连接失败：" + (s.reason || "未知原因");
      } else {
        dot.className = "cs-dot off";
        text.textContent = "知识图谱未配置（缺 NEO4J_URI / NEO4J_PASSWORD）";
      }
    } catch {
      dot.className = "cs-dot off";
      text.textContent = "API 不可达";
    }
  }
  $("csKgRetry").addEventListener("click", checkKg);
  fab.addEventListener("click", () => { if (!panel.hidden) checkKg(); }, { once: false });

  // --- 评论回复 ---
  $("csReplyBtn").addEventListener("click", async () => {
    const btn = $("csReplyBtn");
    const comment = $("csReplyComment").value.trim();
    if (!comment) { msg("csReplyMsg", "先粘贴要回复的评论。", "err"); return; }
    btn.disabled = true;
    msg("csReplyMsg", "正在生成回复…", "info");
    try {
      const body = {
        comment,
        language: $("csReplyLang").value.trim() || "English",
      };
      const postText = $("csReplyPost").value.trim();
      if (postText) body.post = postText;
      const r = await post("/api/replies/generate", body);
      const reply = String(r.data?.reply || "").trim();
      if (!r.ok || !reply) {
        throw new Error(r.data?.error || "回复生成被阻断，请补充评论上下文后再试。");
      }
      msg("csReplyMsg", "");
      const out = $("csReplyOut");
      out.hidden = false;
      out.textContent = reply;
    } catch (e) {
      msg("csReplyMsg", e.message || "回复生成失败。", "err");
      $("csReplyOut").hidden = true;
    } finally {
      btn.disabled = false;
    }
  });

  // --- 图谱查询 ---
  $("csKgBtn").addEventListener("click", async () => {
    const btn = $("csKgBtn");
    const topic = $("csKgTopic").value.trim();
    if (!topic) { msg("csKgMsg", "输入查询主题，例如：苏绣。", "err"); return; }
    btn.disabled = true;
    msg("csKgMsg", "正在查询图谱…", "info");
    const box = $("csKgResults");
    box.innerHTML = "";
    try {
      const r = await post("/api/kg/preview", { topic });
      if (!r.ok) throw new Error(r.reason || "查询未返回结果。");
      msg("csKgMsg", `命中 ${r.count} 条 Claim 证据链（Claim → 原文摘录 → 来源）。`, "info");
      for (const rec of r.records.slice(0, 12)) {
        const item = document.createElement("div");
        item.className = "cs-kg-item";
        const p = document.createElement("div");
        p.textContent = rec.statement;
        item.appendChild(p);
        const meta = document.createElement("div");
        meta.className = "cs-kg-meta";
        meta.textContent = `${rec.source_title} · 关联距离 ${rec.hop_count}`;
        item.appendChild(meta);
        try {
          const u = new URL(rec.source_url);
          if (u.protocol === "https:" || u.protocol === "http:") {
            const a = document.createElement("a");
            a.href = u.href;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            a.textContent = "查看来源";
            item.appendChild(document.createTextNode(" "));
            item.appendChild(a);
          }
        } catch { /* 非法 URL 由后端校验拦截，这里跳过 */ }
        box.appendChild(item);
      }
    } catch (e) {
      msg("csKgMsg", e.message || "图谱查询失败。", "err");
    } finally {
      btn.disabled = false;
    }
  });
})();
