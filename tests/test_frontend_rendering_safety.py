"""S0-4 — safe rendering, URL validation and error-text contracts.

Executed against the real ``frontend/js/app.js`` in a Node VM with a minimal
DOM stub, so the assertions test behaviour rather than source text.

Covers:

* ``esc`` neutralises synthetic HTML;
* ``safeHttpUrl`` rejects ``javascript:`` / ``data:`` / ``file:`` and accepts
  http(s);
* structured ``detail`` objects never become ``[object Object]``;
* the evidence panel says "生成参考资料", not "已用于成稿";
* the legacy edit state and submit lock exist in the real bundle;
* the workbench Ground source link goes through ``U.safeHttpUrl``;
* no remote font requests remain.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from api import main as api_main

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NODE = shutil.which("node")

HARNESS = r'''
"use strict";
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");

function fakeEl() {
  return {
    classList: { add() {}, remove() {}, toggle() {} },
    style: {}, dataset: {}, textContent: "", value: "", hidden: false,
    addEventListener() {}, querySelector() { return null; },
    querySelectorAll() { return []; }, appendChild() {}, append() {},
    setAttribute() {}, focus() {}, replaceChildren() {},
  };
}
const document = {
  querySelector() { return fakeEl(); },
  querySelectorAll() { return []; },
  createElement() { return fakeEl(); },
  createTextNode(t) { return { text: t }; },
  addEventListener() {},
  body: fakeEl(),
};
const window = { location: { origin: "http://127.0.0.1:8000" } };
let fetchImpl = async () => ({ ok: false, status: 500, json: async () => ({}) });
const ctx = {
  document, window,
  localStorage: { getItem() { return null; }, setItem() {} },
  fetch: (...a) => fetchImpl(...a),
  console, navigator: { clipboard: {} }, URL, setTimeout, clearTimeout,
};
vm.createContext(ctx);
vm.runInContext(src, ctx);

(async () => {
  const out = {};
  out.escaped = ctx.esc('<img src=x onerror=alert(1)>');
  out.badJs = ctx.safeHttpUrl("javascript:alert(1)");
  out.badData = ctx.safeHttpUrl("data:text/html,<script>alert(1)</script>");
  out.badFile = ctx.safeHttpUrl("file:///C:/secret.txt");
  out.badOpaque = ctx.safeHttpUrl("ev_12345");
  out.good = ctx.safeHttpUrl("https://example.com/a?b=1");

  fetchImpl = async () => ({
    ok: false, status: 409,
    json: async () => ({ detail: { code: "GATE_NOT_READY", reason: "当前门禁不满足" } }),
  });
  try { await ctx.api("/x"); out.err = "NO_THROW"; }
  catch (e) { out.err = e.message; out.errStatus = e.status; out.errCode = e.code; }

  fetchImpl = async () => ({
    ok: false, status: 500,
    json: async () => ({ detail: { unexpected: "shape" } }),
  });
  try { await ctx.api("/y"); }
  catch (e) { out.errFallback = e.message; }

  // --- scene switch during an in-flight request ---
  const btn = { disabled: false, classList: { add() {}, remove() {} }, focus() {} };
  ctx.$ = () => btn;
  ctx.formToObject = () => ({ theme: "x" });
  ctx.renderPipeline = () => {};
  ctx.toast = () => {};
  const shown = [];
  ctx.showResult = (d) => shown.push(d);

  let resolveFirst;
  ctx.api = () => new Promise((r) => { resolveFirst = r; });
  const running = vm.runInContext("runPrimaryAction()", ctx);
  vm.runInContext("currentScene = \"topics\"", ctx);
  resolveFirst({ ok: true, status: 200, data: { post: "stale" } });
  await running;
  out.switchDisabled = btn.disabled;
  out.switchShown = shown.length;

  // same scene: the fresh result is rendered
  vm.runInContext("currentScene = \"post\"", ctx);
  let resolveSecond;
  ctx.api = () => new Promise((r) => { resolveSecond = r; });
  const running2 = vm.runInContext("runPrimaryAction()", ctx);
  resolveSecond({ ok: true, status: 200, data: { post: "fresh" } });
  await running2;
  out.sameShown = shown.length;
  out.samePost = shown[0] && shown[0].post;

  // immutable baseline survives polish-style mutation
  out.baseline = ctx.generatedBaseline({ post: "polished", generated_text: "original" });
  out.baselineFallback = ctx.generatedBaseline({ post: "only" });

  process.stdout.write(JSON.stringify(out));
})();
'''


def _run_harness() -> dict:
    assert NODE, "node is required to execute the frontend rendering harness"
    harness = ROOT / "tests" / "_tmp_s0_4_harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    try:
        proc = subprocess.run(
            [NODE, str(harness), str(FRONTEND / "js" / "app.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, cwd=ROOT,
        )
    finally:
        harness.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def harness() -> dict:
    return _run_harness()


def test_esc_neutralises_synthetic_html(harness):
    escaped = harness["escaped"]
    assert "<" not in escaped and ">" not in escaped
    assert "onerror" in escaped  # text is preserved, just not executable
    assert "&lt;img" in escaped


def test_safe_http_url_only_allows_http_and_https(harness):
    for key in ("badJs", "badData", "badFile", "badOpaque"):
        assert harness[key] == "", key
    assert harness["good"].startswith("https://example.com/")


def test_scene_switch_releases_button_and_discards_stale_result(harness):
    assert harness["switchDisabled"] is False
    assert harness["switchShown"] == 0
    assert harness["sameShown"] == 1
    assert harness["samePost"] == "fresh"


def test_polish_does_not_move_the_generated_baseline(harness):
    assert harness["baseline"] == "original"
    assert harness["baselineFallback"] == "only"


def test_structured_error_detail_is_not_object_object(harness):
    assert harness["err"] == "GATE_NOT_READY · 当前门禁不满足"
    assert harness["errStatus"] == 409
    assert harness["errCode"] == "GATE_NOT_READY"
    assert "[object Object]" not in harness["err"]
    assert "[object Object]" not in harness["errFallback"]


def test_evidence_panel_uses_reference_wording():
    js = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    assert "已用于成稿" not in js
    assert "生成参考资料" in js
    assert "不代表逐 Claim 证据支持" in js
    assert "localEdited" in js
    assert "原证据覆盖、评价与审核状态不适用于本文" in js
    assert "actionInFlight" in js


def test_ground_source_links_validate_protocol():
    js = (FRONTEND / "js" / "workbench/workbench.js").read_text(encoding="utf-8")
    utils = (FRONTEND / "js" / "workbench/utils.js").read_text(encoding="utf-8")
    assert "function safeHttpUrl" in utils
    assert "U.safeHttpUrl(rawRef)" in js
    assert 'href="\' + U.esc(href)' in js
    # The old direct href-to-raw-URL interpolation is gone.
    assert 'href="\' + U.esc(src.url' not in js


def test_no_remote_font_requests():
    for rel in ("workbench.html", "index.html"):
        html = (FRONTEND / rel).read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in html
        assert "fonts.gstatic.com" not in html
    css = (FRONTEND / "css" / "workbench.css").read_text(encoding="utf-8")
    assert "PingFang SC" in css and "Microsoft YaHei" in css


def test_swagger_title_and_attribution():
    assert api_main.app.title == "ChinaStory Agent"
    assert "AnyClaw" in api_main.app.description
    assert "LICENSE.txt" in api_main.app.description
