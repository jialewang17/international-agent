/* LIVE adapter: the only module allowed to call story-task HTTP endpoints.
   Shapes follow api/story_router.py exactly (schemas use extra="forbid"). */
(function (global) {
  "use strict";
  const U = global.WB.util;

  const BASE = "/api/story-tasks";

  async function call(method, path, body, timeout) {
    const res = await U.getJSON(BASE + path, { method: method, body: body, timeout: timeout });
    if (!res.ok) return { ok: false, error: U.parseError(res) };
    const data = res.data && res.data.data !== undefined ? res.data.data : res.data;
    const nested = path.endsWith("/plan/generate") || path.endsWith("/feedback");
    const snap = nested ? data && data.task : data;
    const wf = snap && snap.workflow;
    if (!wf || wf.gate_schema_version !== 2 || !wf.gates || Array.isArray(wf.gates) ||
        typeof wf.gates !== "object" ||
        Object.keys(wf.gates).some(key => !["A", "B", "C"].includes(key) ||
          !wf.gates[key] || wf.gates[key].gate !== key) ||
        (wf.gates.A && wf.gates.A.decided_by !== "system") ||
        (wf.gates.B && !["human", "user"].includes(wf.gates.B.decided_by))) {
      return { ok: false, error: { code: "GATE_SCHEMA_MISMATCH",
        message: "门禁记录与当前工作台版本不一致，请刷新页面并重新读取任务。" } };
    }
    return { ok: true, data: data };
  }

  function planSettings(settings, version) {
    return Object.assign({}, settings, {
      platform: U.platformToBackend(settings.platform),
      expected_plan_revision: version,
    });
  }

  const StoryApi = {
    /* POST /api/story-tasks — body is restricted to {topic, user_materials}. */
    createTask: function (topic, userMaterials) {
      return call("POST", "", { topic: topic, user_materials: userMaterials || "" });
    },

    /* GET /api/story-tasks/{id} — returns {task, ground, plan, workflow, ...} */
    getTask: function (taskId) {
      return call("GET", "/" + encodeURIComponent(taskId));
    },

    submitPlan: function (taskId, candidateId) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/plan", { candidate_id: candidateId });
    },

    generatePlanCandidates: function (taskId, settings, version) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/plan/generate",
        planSettings(settings, version), 900000);
    },

    sendFeedback: function (taskId, instruction, version) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/feedback",
        { instruction: instruction, expected_plan_revision: version }, 240000);
    },

    confirm: function (taskId, settings, version) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/confirm",
        planSettings(settings, version));
    },

    /* P0-2: POST /{id}/gate-a/check — trigger the trusted Gate A evaluation
       of the CURRENT Plan. Trigger only: the client cannot supply a status.
       A real evaluation can take ~1min, so this call uses a long timeout; if
       it still fails/times out the caller must fall back to GET (the backend
       may have finished anyway) instead of re-POSTing. */
    checkPlanEvidence: function (taskId) {
      return U.getJSON(BASE + "/" + encodeURIComponent(taskId) + "/gate-a/check", {
        method: "POST",
        body: {},
        timeout: 130000,
      }).then(function (res) {
        if (!res.ok) return { ok: false, error: U.parseError(res) };
        const result = res.data && res.data.data !== undefined ? res.data.data : res.data;
        if (!result || result.gate_schema_version !== 2 ||
            typeof result.gate_a_passed !== "boolean" || "gate_b_passed" in result) {
          return { ok: false, error: { code: "GATE_SCHEMA_MISMATCH",
            message: "证据审查结果的门禁版本不匹配，请重新读取任务。" } };
        }
        return { ok: true, data: result };
      });
    },

    /* POST /enter-create — server enforces trusted Gate A + Gate B. */
    enterCreate: function (taskId, version) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/enter-create",
        { expected_plan_revision: version });
    },

    /* POST /{id}/create — trigger-only FormalCreateRequest. The backend reads
       the confirmed task, Plan, Gate A/B and EvidencePack from canonical
       Stores. No generation parameters, drafts, version IDs or claims are
       accepted from the client. */
    createContent: function (taskId) {
      return call("POST", "/" + encodeURIComponent(taskId) + "/create", {}, 900000);
    },

    /* Formal evaluation, revision and canonical read-only views. All bodies
       follow the backend Pydantic models with extra="forbid". */
    runEvaluation: function (payload) {
      return U.getJSON("/api/evaluations/run", {
        method: "POST", body: payload, timeout: 900000,
      }).then(unwrap);
    },

    listEvaluations: function (contentVersionId, taskId) {
      const q = new URLSearchParams();
      if (contentVersionId) q.set("content_version_id", contentVersionId);
      if (taskId) q.set("task_id", taskId);
      return U.getJSON("/api/evaluations?" + q.toString(), { timeout: 60000 }).then(unwrap);
    },

    getEvaluation: function (evaluationId, taskId) {
      const q = taskId ? "?task_id=" + encodeURIComponent(taskId) : "";
      return U.getJSON("/api/evaluations/" + encodeURIComponent(evaluationId) + q,
        { timeout: 60000 }).then(unwrap);
    },

    getFactLock: function (versionId, evaluationId, taskId) {
      const q = taskId ? "?task_id=" + encodeURIComponent(taskId) : "";
      return U.getJSON("/api/fact-locks/" + encodeURIComponent(versionId) + "/" +
        encodeURIComponent(evaluationId) + q, { timeout: 60000 }).then(unwrap);
    },

    runRevision: function (payload) {
      return U.getJSON("/api/revisions/run", {
        method: "POST", body: payload, timeout: 900000,
      }).then(unwrap);
    },

    getRevision: function (revisionId) {
      return U.getJSON("/api/revisions/" + encodeURIComponent(revisionId),
        { timeout: 60000 }).then(unwrap);
    },

    listContentVersions: function (taskId) {
      return U.getJSON("/api/content-versions?task_id=" + encodeURIComponent(taskId),
        { timeout: 60000 }).then(unwrap);
    },

    getContentVersion: function (versionId) {
      return U.getJSON("/api/content-versions/" + encodeURIComponent(versionId),
        { timeout: 60000 }).then(unwrap);
    },

    getEvidencePack: function (packId) {
      return U.getJSON("/api/evidence-packs/" + encodeURIComponent(packId),
        { timeout: 60000 }).then(unwrap);
    },

    getHumanReview: function (taskId, versionId, evaluationId) {
      return U.getJSON("/api/human-reviews/" + encodeURIComponent(taskId) + "/" +
        encodeURIComponent(versionId) + "/" + encodeURIComponent(evaluationId),
        { timeout: 60000 }).then(unwrap);
    },

    /* Existing canonical Gate C endpoint is not part of story tasks; exposed for
       audit panels that already hold a real content_version_id + evaluation_id. */
    approveExisting: function (payload) {
      return U.getJSON("/api/posts/approve", { method: "POST", body: payload }).then(function (res) {
        if (!res.ok) return { ok: false, error: U.parseError(res) };
        return { ok: true, data: res.data && res.data.data };
      });
    },
  };

  function unwrap(res) {
    if (!res.ok) return { ok: false, error: U.parseError(res) };
    const data = res.data && res.data.data !== undefined ? res.data.data : res.data;
    return { ok: true, data: data, raw: res.data };
  }

  global.WB.storyApi = StoryApi;
})(window);
