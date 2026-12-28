/* Generation Capability Adapter.
   Single seam the Create page talks to.
     - LIVE  -> POST /api/story-tasks/{task_id}/create (trigger-only FormalCreateRequest).
                The server reads the confirmed task, Plan, Gate A/B and
                EvidencePack from canonical Stores; no client-supplied
                generation parameters, drafts, version IDs or claims are sent.
     - DEMO  -> SUCCEEDED via the local demo adapter (clearly labelled). */
(function (global) {
  "use strict";
  const U = global.WB.util;

  const STATUS = {
    READY: "READY",
    NOT_CONNECTED: "NOT_CONNECTED",
    RUNNING: "RUNNING",
    SUCCEEDED: "SUCCEEDED",
    FAILED: "FAILED",
    BLOCKED: "BLOCKED",
  };

  const Adapter = {
    STATUS: STATUS,
    endpoint: "/api/story-tasks/{task_id}/create",
    skillId: "china-story-generation",
    skillVersion: "formal-create-v1",

    isConnected: function () { return Boolean(this.endpoint); },

    /* request carries task_id and mode only; all other context is ignored in
       LIVE so the trigger-only contract can never be violated. */
    generateContent: async function (request, mode) {
      const payload = U.normalizePlatformRequest(request);
      if (mode === "demo") {
        const s = await global.WB.demo.generate();
        return {
          status: STATUS.SUCCEEDED,
          content: s.content.text,
          content_version_id: "demo-content-v" + s.content.version,
          provider: "demo",
          skill_id: "demo-generation-stub",
          skill_version: "1.0-demo",
          warnings: ["DEMO 示例内容：不是真实模型输出，不可用于发布。"],
          error: null,
          request_echo: summarize(payload),
        };
      }

      if (!payload.task_id) {
        return {
          status: STATUS.FAILED, content: "", content_version_id: null,
          provider: "live", skill_id: this.skillId, skill_version: this.skillVersion,
          warnings: [], error: "TASK_NOT_FOUND: 尚无正式任务",
          code: "TASK_NOT_FOUND", request_echo: summarize(payload),
        };
      }
      const res = await global.WB.storyApi.createContent(payload.task_id);
      if (!res.ok) {
        const err = res.error || {};
        return {
          status: STATUS.FAILED, content: "", content_version_id: null,
          provider: "live", skill_id: this.skillId, skill_version: this.skillVersion,
          warnings: [],
          error: (err.code ? err.code + ": " : "") + (err.message || "正式生成失败"),
          code: err.code || "CREATE_FAILED",
          request_echo: summarize(payload),
        };
      }
      const data = res.data || {};
      const target = data.target || {};
      const master = data.master || {};
      return {
        status: STATUS.SUCCEEDED,
        content: target.content || "",
        content_version_id: data.content_version_id || target.content_version_id || null,
        master_content_version_id: data.master_content_version_id || master.content_version_id || null,
        master: master,
        target: target,
        claim_ids: data.claim_ids || [],
        evidence_pack_id: data.evidence_pack_id || null,
        task_id: data.task_id || payload.task_id,
        data: data,
        provider: "live",
        skill_id: this.skillId,
        skill_version: this.skillVersion,
        warnings: [],
        error: null,
        request_echo: summarize(payload),
      };
    },
  };

  function summarize(request) {
    const r = request || {};
    return {
      task_id: r.task_id || null,
      plan_version: r.plan_version || null,
      genre: r.genre || null,
      language: r.language || null,
      platform: r.platform || null,
      mode: r.mode || null,
    };
  }

  global.WB.generation = Adapter;
})(window);
