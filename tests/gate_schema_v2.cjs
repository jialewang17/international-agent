// Run from repository root. No network, storage or browser profile is accessed.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");
function fixture() {
  const cache = new Map(), sent = [];
  const localStorage = {
    getItem: key => cache.get(key) ?? null,
    setItem: (key,value) => cache.set(key,value),
    removeItem: key => cache.delete(key)
  };
  const WB = {util: {sleep:async()=>{}, platformToBackend:x=>x,
    getJSON:async(url,opts) => {sent.push({url,opts}); return {ok:true,data:{data:WB.reply}};}}};
  const ctx = vm.createContext({window:{WB},localStorage,document:{addEventListener(){}},
    clearTimeout(){},setTimeout(){return 1;}});
  for (const file of ["story-api", "demo-adapter", "workbench"]) {
    const source = fs.readFileSync("frontend/js/workbench/"+file+".js","utf8");
    vm.runInContext(source.replace("global.WB.app = APP;",
      "global.WB.app = APP; global.WB.rules={isCurrentJointPass,isCurrentTrustedEvidencePass,gateView};"),ctx);
  }
  return {WB,sent,cache};
}
function sample(){
  return {joint_confirmed:true, workflow:{gate_schema_version:2,plan_revision:4,
    confirmed_plan_revision:4,evidence_checked_revision:4,evidence_status:"SUFFICIENT",
    gates:{A:{gate:"A",decision:"passed",decided_by:"system"},
           B:{gate:"B",decision:"approved",decided_by:"user"}}}};
}
test("v2 preserves live A evidence and B confirmation independently",async()=>{
  const {WB}=fixture();
  WB.reply=sample();
  assert.equal((await WB.storyApi.getTask("id")).ok,true);
  WB.app.live.snapshot=WB.reply;
  const view=WB.rules.gateView();
  assert.equal(view.A.text,"SUFFICIENT");
  assert.equal(view.B.text,"已确认");
  WB.reply.workflow.confirmed_plan_revision--;
  assert.equal(WB.rules.gateView().B.state,"fail");
  assert.equal(WB.rules.gateView().A.state,"pass");
});
test("reject old, missing, string and future schemas, including nested feedback",async()=>{
  const {WB}=fixture();
  for (const version of [undefined,1,"2",3]){
    const s=sample();
    s.workflow.gate_schema_version=version;
    WB.reply=s;
    assert.equal((await WB.storyApi.getTask("id")).error.code,"GATE_SCHEMA_MISMATCH");
    assert.equal(WB.rules.isCurrentJointPass(s),false);
    assert.equal(WB.rules.isCurrentTrustedEvidencePass(s.workflow),false);
    WB.reply={task:s};
    assert.equal((await WB.storyApi.sendFeedback("id","change",4)).ok,false);
    assert.equal((await WB.storyApi.generatePlanCandidates("id",{},4)).ok,false);
  }
});
test("wrong actor and record ID cannot be relabelled as v2",async()=>{
  const {WB}=fixture();
  for(const [letter,field,value] of [["A","decided_by","user"],["B","decided_by","system"],
      ["A","gate","B"],["B","gate","A"]]){
    WB.reply=sample();
    WB.reply.workflow.gates[letter][field]=value;
    assert.equal((await WB.storyApi.getTask("id")).ok,false);
  }
});
test("v2 direct and nested responses use the same guard",async()=>{
  const {WB}=fixture();
  WB.reply={task:sample()};
  assert.equal((await WB.storyApi.sendFeedback("id","revise",4)).ok,true);
  assert.equal((await WB.storyApi.generatePlanCandidates("id",{},4)).ok,true);
  WB.reply={};
  assert.equal((await WB.storyApi.enterCreate("id",4)).ok,false);
});
test("explicit compatibility trigger uses the evidence URL and no verdict fields",async()=>{
  const {WB,sent}=fixture();
  WB.reply = {gate_schema_version:2,gate_a_passed:true};
  assert.equal((await WB.storyApi.checkPlanEvidence("id")).ok,true);
  assert.equal(sent.length,1);
  assert.equal(sent[0].url,"/api/story-tasks/id/gate-a/check");
  assert.equal(JSON.stringify(sent[0].opts.body),"{}");
});
test("v1 demo survives a v2 reset and cannot be restored as evidence",async()=>{
  const {WB,cache,sent}=fixture();
  const old=JSON.stringify({schema:1,mode:"demo",state:{taskId:"demo-old",gates:{A:{status:"pass"}}}});
  cache.set("wb.demo.state",old);
  assert.equal(WB.demo.restore(),false);
  WB.demo.persistNow();
  assert.equal(cache.get("wb.demo.state"),old);
  cache.set("wb.demo.state.v2",old);
  assert.equal(WB.demo.restore(),false);
  WB.demo.clear();
  assert.equal(cache.get("wb.demo.state"),old);
  assert.equal(sent.length,0);
});
test("demo never yields a trusted A, even after confirmation and reload",async()=>{
  const {WB,sent}=fixture();
  const demo=WB.demo;
  await demo.start("苏绣","");
  demo.goPlan();
  demo.selectDirection("B");
  await demo.confirm({});
  demo.persistNow();
  demo.reset();
  assert.equal(demo.restore(),true);
  const s=demo.toSnapshot();
  assert.equal(s.workflow.gate_schema_version,2);
  assert.equal(s.workflow.gates.B.status,"pass");
  assert.equal(s.workflow.gates.A.status,"demo-simulated");
  assert.equal(WB.rules.isCurrentTrustedEvidencePass(s.workflow),false);
  demo.selectDirection("A");
  await assert.rejects(demo.enterCreate());
  assert.equal(sent.length,0);
});
test("a cached v1 verdict cannot satisfy the new evidence trigger",async()=>{
  const {WB,sent}=fixture();
  WB.reply={gate_b_passed:true};
  assert.equal((await WB.storyApi.checkPlanEvidence("id")).error.code,"GATE_SCHEMA_MISMATCH");
  assert.equal(sent.length,1);
});
