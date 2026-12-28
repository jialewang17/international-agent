// Node harness. Exercise real workbench code with recorded FastAPI TestClient responses.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const payload = JSON.parse(fs.readFileSync(0,"utf8"));
const nodes = new Map();
function $ (key) {
  if (!nodes.has(key)) nodes.set(key, {
    dataset: {}, value: "", classList:{toggle(){}},setAttribute(){},
    querySelector:$,querySelectorAll(){return [];}
  });
  return nodes.get(key);
}
const env={window:{},document:{querySelector:$,querySelectorAll:()=>[],body:$("body"),addEventListener(){}}};
const read = n=>fs.readFileSync("frontend/js/workbench/"+n+".js","utf8");
vm.runInNewContext(read("utils"),env);
const WB=env.window.WB;
WB.util.toast=()=>{};
const sent=[];
WB.util.getJSON=async function(url,opts) {
  sent.push({url,body:opts.body});
  return {ok:true,data:payload.replies[sent.length-1]};
};
vm.runInNewContext(read("story-api"),env);
vm.runInNewContext(read("workbench").replace("global.WB.app = APP;",
  "global.WB.app = APP; global.WB.test={generatePlan,chooseCandidate,toggleConfirm,submitConfirm,renderPlan,showBlockReason,enterReviewedCreate,refreshGround,refreshEvidenceStatus};"),env);
(async()=>{
  const snap=payload.initial;
  Object.assign(WB.app.live,{taskId:snap.task.task_id,snapshot:snap});
  WB.test.renderPlan();
  for(const [key,value] of Object.entries({Audience:"海外年轻读者",Genre:"post",Language:"English",Knowledge:"limited",Platform:"instagram",Requirements:"从技艺入手"}))
    $("#conf"+key).value=value;
  await WB.test.generatePlan();
  const key = $("#planDirections").innerHTML.match(/data-choose="([^"]+)"/)[1];
  assert.equal(key,payload.replies[0].data.candidates[0].candidate_id);
  const offered=WB.app.live.candidates;
  $("#confAudience").value="新的受众";
  await WB.test.chooseCandidate(key);
  assert.equal(sent.length,1);
  assert.equal(WB.app.live.candidates.length,0);
  $("#confAudience").value="海外年轻读者";
  WB.app.live.candidates=offered;
  await WB.test.chooseCandidate(key);
  assert.equal($("#btnOpenConfirm").disabled,false);
  assert.equal($("#btnGateBEnterCreate").disabled,true);
  WB.test.toggleConfirm(true);
  await WB.test.submitConfirm();
  assert.equal($("#btnGateBEnterCreate").disabled,false);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),payload.requests);
  $("#confRequirements").value="";
  $("#confPlatform").value="";
  WB.test.renderPlan();
  assert.equal($("#confRequirements").value,"");
  assert.equal($("#confPlatform").value,"");
  await WB.test.enterReviewedCreate();
  assert.equal(sent.length,3);
  $("#confRequirements").value="从技艺入手";
  $("#confPlatform").value="instagram";
  let requests=0;
  WB.util.getJSON=async (url,opts)=>{
    requests++;
    assert.equal(opts.method,"GET");
    assert.equal(url,"/api/story-tasks/"+snap.task.task_id);
    return {ok:true,data:payload.replies[2]};
  };
  await WB.test.showBlockReason();
  assert.equal(requests,1);
  assert.equal(WB.app.live.snapshot.workflow.stage,"PLAN");
  // A Ground GET may complete after switching back to Plan. The selection
  // response is the same plan revision as the later confirmation response.
  const confirmed=payload.replies[2].data;
  WB.app.live.snapshot=snap;
  WB.test.renderPlan();
  let releaseRead;
  WB.util.getJSON=(url,opts)=>{
    assert.equal(opts.method,"GET");
    return new Promise(done=>{releaseRead=done;});
  };
  const pendingGround=WB.test.refreshGround();
  WB.test.renderPlan();
  releaseRead({ok:true,data:payload.replies[2]});
  await pendingGround;
  assert.equal($("#planVersionBadge").textContent,"v"+confirmed.workflow.plan_revision);
  assert.equal($("#btnGateBEnterCreate").disabled,false);
  const original=WB.app.live.snapshot;
  let resolve;
  WB.util.getJSON=(url,opts)=>new Promise(done=>{resolve=done;});
  const late=WB.test.enterReviewedCreate();
  WB.app.live.taskId="other";
  resolve({ok:true,data:payload.created});
  await late;
  assert.equal(WB.app.live.snapshot,original);
  WB.app.live.taskId=snap.task.task_id;
  const lateRead=WB.test.refreshEvidenceStatus();
  const releaseStatus=resolve;
  WB.util.getJSON=async (url,opts)=>{
    assert.equal(opts.method,"POST");
    assert.equal(url,"/api/story-tasks/"+snap.task.task_id+"/enter-create");
    assert.deepEqual(JSON.parse(JSON.stringify(opts.body)),{expected_plan_revision:original.workflow.plan_revision});
    return {ok:true,data:payload.created};
  };
  await WB.test.enterReviewedCreate();
  assert.equal(WB.app.live.snapshot.workflow.stage,"CREATE");
  assert.equal(WB.app.ui.stage,"CREATE");
  releaseStatus({ok:true,data:payload.replies[2]});
  await lateRead;
  assert.equal(WB.app.live.snapshot.workflow.stage,"CREATE");
  assert.equal(WB.app.ui.stage,"CREATE");
  console.log("PASS");
})().catch(e=>{console.error(e); process.exitCode=1;});
