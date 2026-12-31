/* ChinaStory 小助手 v2：流程引导 / 评论回复 / 知识图谱全量浏览
   全部走正式只读 API；KG 面板加载图谱全部 Claim 证据链（/api/kg/all）。 */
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
          <div class="cs-assistant-title">ChinaStory 小助手</div>
          <div class="cs-assistant-sub">流程引导 · 评论回复 · 知识图谱</div>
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
          <div class="cs-help-block">
            <div class="cs-help-title">六阶段怎么走？</div>
            <ul class="cs-help-stage">
              <li><span class="idx">1</span><span><b>Define 定义任务</b>：写下主题和你手里的材料，点「开始检索」。</span></li>
              <li><span class="idx">2</span><span><b>Ground 知识准备</b>：系统自动检索最新版非遗知识库 + Neo4j 非遗知识图谱，产出证据包。</span></li>
              <li><span class="idx">3</span><span><b>Plan 故事方案</b>：模型给候选方向，证据不足的方向直接被 Gate A 排除；你选定并确认。</span></li>
              <li><span class="idx">4</span><span><b>Create 正式生成</b>：按确认的方案生成 master（中文）+ target（外文）双版本。</span></li>
              <li><span class="idx">5</span><span><b>Revise & Audit 事实核验</b>：逐句 Claim 对照证据，通过才建事实锁。</span></li>
              <li><span class="idx">6</span><span><b>Approve 最终审核</b>：Gate C 人工批准，模型不能自批。</span></li>
            </ul>
          </div>
          <div class="cs-help-block">
            <div class="cs-help-title">为什么会被「阻断」？</div>
            <div class="cs-help-facts">三道事实安全线：<b>Gate A</b> 生成前限制方向 → <b>Part 1</b> 生成后逐句核验 → <b>Fact Lock</b> 修订中保护已核验事实。被阻断 = 证据不足，系统宁可不出稿也不编造——这是保护，不是故障。</div>
          </div>
          <div class="cs-help-block">
            <div class="cs-help-title">常见问题</div>
            <div class="cs-faq-item"><b>生成失败 / 超时？</b>点左侧「刷新」重建会话；模型输出质量波动会偶发 JSON 解析失败，重试即可。</div>
            <div class="cs-faq-item"><b>修订被拒绝？</b>Part 1 未通过（BLOCKED）的内容不能作为修订输入——先回上一步补证据。</div>
            <div class="cs-faq-item"><b>评论怎么回复？</b>切到「评论回复」页签，贴上评论一键生成多语种回复。</div>
          </div>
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
          <div class="cs-field-row">
            <div class="cs-field">
              <label for="csReplyLang">回复语言</label>
              <select id="csReplyLang">
                <option value="English" selected>English</option>
                <option value="Japanese">日本語</option>
                <option value="Korean">한국어</option>
                <option value="French">Français</option>
                <option value="German">Deutsch</option>
                <option value="中文">中文</option>
              </select>
            </div>
            <div class="cs-field">
              <label for="csReplyTone">语气</label>
              <select id="csReplyTone">
                <option value="serious" selected>认真专业</option>
                <option value="friendly">亲切友好</option>
                <option value="humorous">轻松幽默</option>
              </select>
            </div>
            <div class="cs-field">
              <label for="csReplyPlatform">平台</label>
              <select id="csReplyPlatform">
                <option value="twitter" selected>X / Twitter</option>
                <option value="instagram">Instagram</option>
                <option value="youtube">YouTube</option>
                <option value="tiktok">TikTok</option>
              </select>
            </div>
          </div>
          <div class="cs-field">
            <label for="csReplyPost">原贴文内容（选填，提供上下文更准）</label>
            <textarea id="csReplyPost" rows="2" placeholder="贴文正文或链接摘录"></textarea>
          </div>
          <button type="button" class="cs-btn" id="csReplyBtn">生成回复</button>
          <div id="csReplyMsg"></div>
          <div class="cs-reply-out" id="csReplyOut" hidden></div>
        </section>
        <section data-pane="kg" hidden>
          <div class="cs-field">
            <label for="csKgFilter">在结果中搜索（可选）</label>
            <input id="csKgFilter" type="text" placeholder="例如：双面绣 / 针法 / 2006" />
          </div>
          <div class="cs-kg-actions">
            <button type="button" class="cs-btn" id="csKgBtn">加载全部图谱</button>
            <span id="csKgMeta" class="cs-kg-meta"></span>
          </div>
          <div id="csKgMsg"></div>
          <div class="cs-kg-stats" id="csKgStats" hidden></div>
          <div id="csKgResults" class="cs-kg-list"></div>
        </section>
      </div>
    </div>
  `;
  document.body.appendChild(root);

  const $ = (id) => document.getElementById(id);
  const panel = $("csPanel");
  const fab = $("csFab");
  let kgLoaded = false;

  function setOpen(open) {
    panel.hidden = !open;
    fab.setAttribute("aria-expanded", String(open));
    fab.setAttribute("aria-label", open ? "关闭小助手" : "打开小助手");
    if (open) {
      checkKg();
      if (!kgLoaded) loadKgAll();
    }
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
      if (tab.dataset.tab === "kg" && !kgLoaded) loadKgAll();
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
        language: $("csReplyLang").value || "English",
        tone: $("csReplyTone").value || "serious",
        platform: $("csReplyPlatform").value || "twitter",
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

  // --- 知识图谱：全量加载 + 本地搜索过滤 ---
  const STAT_LABELS = [
    ["Claim", "事实声明"],
    ["CulturalElement", "文化要素节点"],
    ["EvidenceSpan", "证据原文段"],
    ["Source", "来源"],
  ];

  function renderStats(stats) {
    const box = $("csKgStats");
    box.innerHTML = "";
    const entries = STAT_LABELS.filter(([k]) => stats && stats[k] != null);
    if (!entries.length) { box.hidden = true; return; }
    box.hidden = false;
    for (const [key, label] of entries) {
      const card = document.createElement("div");
      card.className = "cs-kg-stat";
      const num = document.createElement("b");
      num.textContent = String(stats[key]);
      const cap = document.createElement("span");
      cap.textContent = label;
      card.appendChild(num);
      card.appendChild(cap);
      box.appendChild(card);
    }
  }

  function claimCard(rec) {
    const item = document.createElement("div");
    item.className = "cs-kg-item";
    const p = document.createElement("div");
    p.className = "cs-kg-statement";
    p.textContent = rec.statement;
    item.appendChild(p);
    if (rec.excerpt) {
      const ex = document.createElement("div");
      ex.className = "cs-kg-excerpt";
      ex.textContent = "证据原文：" + rec.excerpt;
      item.appendChild(ex);
    }
    const meta = document.createElement("div");
    meta.className = "cs-kg-meta";
    meta.textContent = rec.source_title || "";
    item.appendChild(meta);
    try {
      const u = new URL(rec.source_url);
      if (u.protocol === "https:" || u.protocol === "http:") {
        const a = document.createElement("a");
        a.href = u.href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = "查看来源 ↗";
        item.appendChild(a);
      }
    } catch { /* 非法 URL 由后端校验拦截 */ }
    return item;
  }

  function filterRecords(records, kw) {
    if (!kw) return records;
    const k = kw.toLowerCase();
    return records.filter((r) =>
      [r.statement, r.excerpt, r.source_title].some((s) => String(s || "").toLowerCase().includes(k))
    );
  }

  let kgRecords = [];

  function renderKgList() {
    const kw = $("csKgFilter").value.trim();
    const list = filterRecords(kgRecords, kw);
    const box = $("csKgResults");
    box.innerHTML = "";
    $("csKgMeta").textContent = kw
      ? `匹配 ${list.length} / ${kgRecords.length} 条`
      : `共 ${kgRecords.length} 条声明`;
    for (const rec of list) box.appendChild(claimCard(rec));
    if (!list.length) {
      const empty = document.createElement("div");
      empty.className = "cs-kg-empty";
      empty.textContent = kgRecords.length
        ? "没有匹配的声明，换个关键词试试。"
        : "图谱暂无可展示的声明。";
      box.appendChild(empty);
    }
  }

  async function loadKgAll() {
    const btn = $("csKgBtn");
    btn.disabled = true;
    msg("csKgMsg", "正在加载图谱…", "info");
    try {
      const res = await fetch("/api/kg/all?limit=1000");
      const r = await res.json();
      if (!r.ok) throw new Error(r.reason || "图谱加载失败。");
      kgRecords = r.records || [];
      kgLoaded = true;
      msg("csKgMsg", "");
      renderStats(r.stats);
      renderKgList();
    } catch (e) {
      msg("csKgMsg", e.message || "图谱加载失败。", "err");
    } finally {
      btn.disabled = false;
    }
  }

  $("csKgBtn").addEventListener("click", loadKgAll);
  $("csKgFilter").addEventListener("input", () => { if (kgLoaded) renderKgList(); });
})();
