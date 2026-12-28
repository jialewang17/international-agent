/* Evaluation Capability Adapter.
   LIVE  -> canonical formal evaluation endpoints (trigger-only run + read).
            An already evaluated version is read back, never re-judged.
   DEMO  -> explicitly labelled local sample evaluation.

   Rubric v2.1 dimension identifiers are the authoritative six codes; the old
   D1-D6 labels only exist in the local DEMO fixture and are never fabricated
   for LIVE content. */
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

  const DIMENSIONS = [
    { code: "cross_cultural_comprehensibility", name: "跨文化可理解性" },
    { code: "cultural_expression_quality", name: "文化表达质量" },
    { code: "audience_fit", name: "受众适配" },
    { code: "narrative_engagement_potential", name: "叙事吸引力" },
    { code: "genre_platform_fit", name: "体裁与平台适配" },
    { code: "naturalness_non_sloganeering", name: "自然度与非口号化" },
  ];
  const DIMENSION_NAME = DIMENSIONS.reduce(function (acc, d) {
    acc[d.code] = d.name; return acc;
  }, {});

  const Adapter = {
    STATUS: STATUS,
    DIMENSIONS: DIMENSIONS,
    DIMENSION_NAME: DIMENSION_NAME,
    endpoint: "/api/evaluations/run",
    readEndpoint: "/api/evaluations",
    factLockEndpoint: "/api/fact-locks/{version_id}/{evaluation_id}",
    evaluatorName: "ChinaStory Evaluation Part 3 v2.1",
    evaluatorVersion: "rubric-v2.1",

    isConnected: function () { return Boolean(this.endpoint); },

    /* request: {task_id, content_version_id, expected_content_sha256, mode} */
    evaluateContent: async function (request, mode) {
      const payload = U.normalizePlatformRequest(request);
      if (mode === "demo") {
        const s = await global.WB.demo.evaluate();
        return {
          status: STATUS.SUCCEEDED,
          dimensions: s.evaluation.dimensions,
          issues: s.evaluation.issues,
          evaluator: { name: "demo-evaluation-stub", version: "1.0-demo" },
          sample: true,
          note: "示例评价：仅用于展示交互，不代表真实 Evaluation Skill 结论。",
          error: null,
          request_echo: summarize(payload),
        };
      }
      if (!payload.content_version_id) {
        return {
          status: STATUS.FAILED, dimensions: [], issues: [],
          evaluator: { name: this.evaluatorName, version: this.evaluatorVersion },
          error: "CONTENT_VERSION_MISSING: 没有正式内容版本，无法评价",
          request_echo: summarize(payload),
        };
      }
      return this.loadFormalBundle(
        payload.content_version_id,
        payload.task_id || "",
        payload.expected_content_sha256 || "",
        false
      );
    },

    /* Read-only: prefer an existing evaluation for the exact version. */
    loadFormalBundle: async function (versionId, taskId, expectedSha256, readOnly) {
      const api = global.WB.storyApi;
      const errors = [];
      let row = null;
      let reused = false;

      const existing = await api.listEvaluations(versionId, taskId);
      if (existing.ok && Array.isArray(existing.data) && existing.data.length) {
        row = existing.data[existing.data.length - 1];
        reused = true;
      } else if (!readOnly) {
        const body = {
          content_version_id: versionId,
          task_id: taskId || "",
          expected_content_sha256: expectedSha256 || "",
        };
        const run = await api.runEvaluation(body);
        if (!run.ok) {
          const err = run.error || {};
          return {
            status: STATUS.FAILED,
            dimensions: [], issues: [], claim_traces: [],
            evaluator: { name: this.evaluatorName, version: this.evaluatorVersion },
            error: (err.code ? err.code + ": " : "") + (err.message || "评价失败"),
            code: err.code || "EVALUATION_FAILED",
            reused: false,
          };
        }
        row = { data: run.data, part1: run.raw && run.raw.part1, fact_lock: run.raw && run.raw.fact_lock };
      }

      const bundle = {
        status: STATUS.SUCCEEDED,
        evaluator: { name: this.evaluatorName, version: this.evaluatorVersion },
        reused: reused,
        error: null,
      };
      if (!row) {
        bundle.status = STATUS.NOT_CONNECTED;
        bundle.note = "该版本尚未评价；不生成任何分数。";
        return bundle;
      }

      const evaluationId = row.data.evaluation_id;
      const fresh = await api.getEvaluation(evaluationId, taskId);
      bundle.evaluation = fresh.ok ? fresh.data : row.data;
      bundle.part1 = (fresh.ok && fresh.raw && fresh.raw.part1) || row.part1 || null;
      bundle.step_audit = (fresh.ok && fresh.raw && fresh.raw.step_audit) || row.step_audit || null;
      bundle.judge_execution = (fresh.ok && fresh.raw && fresh.raw.judge_execution) || row.judge_execution || null;
      bundle.evaluation_id = evaluationId;
      bundle.content_version_id = row.data.content_version_id;
      bundle.rubric_version = row.data.rubric_version || "";
      bundle.result_status = row.data.status || "";
      bundle.part2_status = row.data.part2_status || "NOT_CONNECTED";
      bundle.human_review = row.data.human_review || "PENDING";
      bundle.dimensions = row.data.dimensions || [];
      bundle.issues = row.data.issues || [];
      bundle.priority_issues = row.data.priority_issues || [];
      bundle.revision_suggestions = row.data.revision_suggestions || [];
      bundle.claim_traces = row.data.claim_traces || [];
      bundle.scores = row.data.scores || {};

      const lockRes = await api.getFactLock(row.data.content_version_id, evaluationId, taskId);
      if (lockRes.ok) {
        bundle.fact_lock = lockRes.data;
      } else if (row.fact_lock && row.fact_lock.fact_count !== undefined) {
        bundle.fact_lock = row.fact_lock;
      } else {
        bundle.fact_lock = null;
      }

      const versionRes = await api.getContentVersion(row.data.content_version_id);
      if (versionRes.ok) {
        bundle.content_version = versionRes.data;
        if (versionRes.data.evidence_pack_id) {
          const packRes = await api.getEvidencePack(versionRes.data.evidence_pack_id);
          if (packRes.ok) {
            bundle.evidence_pack = packRes.data;
            bundle.claims = packRes.raw && packRes.raw.claims ? packRes.raw.claims : [];
          }
        }
      }
      if (errors.length) bundle.warnings = errors;
      return bundle;
    },
  };

  function summarize(request) {
    const r = request || {};
    return {
      task_id: r.task_id || null,
      content_version_id: r.content_version_id || null,
      mode: r.mode || null,
    };
  }

  global.WB.evaluation = Adapter;
})(window);
