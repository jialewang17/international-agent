"""Offline candidate review. Test doubles at planner and judge only, no network."""
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient
from api import gate_b_service as gate, plan_service as planner, story_router as router
from api.create_service import prepare_create_context, CreateContextError
from api.story_session import StorySessionStore
from api.workflow import WorkflowStateMachine
from api.evidence_store import EvidencePackStore, EvidenceStoreError
from tools import kb_local

SETTINGS = dict(audience="海外年轻读者", language="English", genre="post",
                platform="instagram", audience_knowledge="limited",
                user_requirements="从技艺入手", expected_plan_revision=0)
BASE = "/api/story-tasks"
FACT = "苏绣与粤绣、湘绣、蜀绣合称中国四大名绣"
ROWS = [{"source":"https://example.invalid/s", "statement":FACT, "quote_cn":FACT},
        {"source":"https://example.invalid/t", "statement":"Tea is served at weddings.",
         "quote_cn":"茶用于婚礼。", "tags":["tea"]}]


class CandidateTests(unittest.TestCase):
    def setUp(self):
        chroma = patch.dict(sys.modules, {"tools.chroma_kb":SimpleNamespace(
            chroma_ready=lambda: False, query_chroma=None)})
        chroma.start()
        self.addCleanup(chroma.stop)
        self.store = StorySessionStore(WorkflowStateMachine(), EvidencePackStore())
        for obj, name, value in [
            (router, 'story_session_store', self.store),
            (router, '_evidence_pack_store', self.store.evidence_pack_store),
            (kb_local, '_load_evidence', lambda: {"by_category":{"culture":ROWS}}),
            (planner, '_default_model', lambda: SimpleNamespace(invoke=self.plan)),
            (gate, '_live_judge', lambda: SimpleNamespace(invoke=self.assess)),
        ]:
            stub = patch.object(obj, name, value)
            stub.start()
            self.addCleanup(stub.stop)
        app = FastAPI()
        app.include_router(router.router)
        self.c = TestClient(app)
        self.addCleanup(self.c.close)
        self.tid = self.new_task()
        self.url = BASE + "/" + self.tid
        self.session = self.store.get(self.tid)
        self.pack = self.store.evidence_pack_store.get(self.session.ground.evidence_pack_id)
        self.eid = self.pack.items[0].evidence_id
        self.base = dict(title="四大名绣", angle="从苏绣说起", central_message=FACT,
                         sections=[dict(title="苏绣",purpose="介绍四大名绣", evidence_ids=[self.eid])])
        self.directions = [self.base]
        self.seen = []
        self.prompts = []
        self.missing = None
        self.hook = None

    def new_task(self, topic="苏绣"):
        return self.c.post(BASE, json={"topic":topic}).json()["data"]["task"]["task_id"]

    def plan(self, messages):
        self.prompts.append(messages[-1].content)
        return SimpleNamespace(content=json.dumps({"directions":self.directions},ensure_ascii=False))

    def assess(self, messages):
        d = json.loads(messages[-1].content.split("【待检查方案】\n")[-1])
        self.seen.append(d)
        if self.hook:
            self.hook()
        targets = {"central_message":d["central_message"],"title":d["title"],
                   "angles":" ".join(d["selected_angles"]),"section:0":str(d["sections"][0])}
        verdicts = []
        for name,text in targets.items():
            if name == self.missing:
                continue
            v = "UNSUPPORTED" if "镇湖" in text else "DIRECT_SUPPORT"
            if "冲突" in text:
                v = "CONTRADICTED"
            verdicts.append(dict(target=name, support_type=v, evidence_ids=[self.eid],
                                 excerpts=[FACT], critical_gap=False, reason="模拟裁判"))
        return SimpleNamespace(content=json.dumps({"verdicts":verdicts,"gaps":[]}))

    def post(self, path, **body):
        return self.c.post(self.url + "/" + path, json=body)

    def candidates(self, rev=0):
        r = self.post("plan/generate", **dict(SETTINGS,expected_plan_revision=rev))
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["data"]["candidates"]

    def choose(self):
        key = self.candidates()[0]["candidate_id"]
        r = self.post("plan",candidate_id=key)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["data"]["workflow"]["plan_revision"]

    def confirm(self, rev, **opts):
        return self.post("confirm", **{**SETTINGS,"expected_plan_revision":rev, **opts})

    def test_only_supported_choices(self):
        self.directions.extend([dict(self.base,angle="镇湖有很多绣娘"),
                                dict(self.base,title="镇湖绣娘众多",angle="从手艺人切入")])
        choices = self.candidates()
        self.assertEqual(len(choices),1)
        self.assertEqual(len(self.seen),3)
        self.assertNotIn("镇湖", json.dumps(choices,ensure_ascii=False))
        self.assertEqual(choices[0]["fact_verification_status"],"NOT_VERIFIED")
        self.assertFalse(self.store.machine.get(self.tid).gates)
        self.assertIn(SETTINGS["audience"],self.prompts[0])
        self.assertIn(SETTINGS["user_requirements"],self.prompts[0])
        self.assertFalse(self.session.joint_confirmed)

    def test_forward_only_once(self):
        rev=self.choose()
        self.assertEqual(set(self.store.machine.get(self.tid).gates),{"A"})
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,409)
        self.assertEqual(self.confirm(rev).status_code,200)
        wf = self.c.get(self.url).json()["data"]["workflow"]
        self.assertEqual(wf["gate_schema_version"], 2)
        self.assertEqual(set(wf["gates"]), {"A", "B"})
        self.assertEqual(wf["gates"]["A"]["decided_by"], "system")
        self.assertEqual(wf["gates"]["B"]["decided_by"], "user")
        self.assertEqual(self.post("gate-a/check").status_code,409)
        self.assertEqual(self.post("gate-b/check").status_code,409)
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,200)
        ctx=prepare_create_context(self.tid,session_store=self.store)
        self.assertEqual(ctx.narrative_plan.title,self.base["title"])
        self.assertEqual(len(self.seen),1)
        self.assertEqual(len(self.prompts),1)

    def test_saved_plan_preconditions_report_correct_role(self):
        from api.story_session import NarrativePlan
        self.store.save_plan(self.tid, NarrativePlan(title="兼容方案"))
        for path,code in (("gate-a/check","GATE_B_REQUIRED"), ("gate-b/check","GATE_A_REQUIRED")):
            result = self.post(path)
            self.assertEqual(result.status_code,409)
            detail = result.json()["detail"]
            self.assertEqual(detail["code"],code)
            self.assertEqual(detail["gate"],"B")
        self.assertEqual(self.seen,[])
        self.assertFalse(self.store.machine.get(self.tid).gates)

    def test_saved_plan_wire_versions_are_separate(self):
        from api.story_session import JointConfirmation, NarrativePlan
        for letter in ("a", "b"):
            tid = self.new_task()
            self.store.save_plan(tid, NarrativePlan(title="兼容方案", central_message=FACT,
                sections=[{"title":"工艺","purpose":"介绍","evidence_ids":[]}]))
            self.store.get(tid).review_required = False
            self.store.confirm(tid, JointConfirmation(audience="读者", genre="post", language="English"))
            url = BASE + "/" + tid
            r = self.c.post(url + "/gate-" + letter + "/check", json={})
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()["data"]
            self.assertEqual(data["evidence_status"], "MISSING_CRITICAL")
            self.assertIs(data["gate_" + letter + "_passed"], False)
            self.assertNotIn("gate_b_passed" if letter == "a" else "gate_a_passed", data)
            if letter == "a":
                self.assertEqual(data["gate_schema_version"], 2)
            wf = self.c.get(url).json()["data"]["workflow"]
            self.assertEqual(set(wf["gates"]), {"B"})
            self.assertEqual(wf["gates"]["B"]["decided_by"], "user")
        self.assertEqual(self.seen, [])

    def test_saved_plan_success_binds_evidence_once_across_aliases(self):
        from api.story_session import JointConfirmation, NarrativePlan
        for letter, other in (("a", "b"), ("b", "a")):
            tid = self.new_task()
            self.store.save_plan(tid, NarrativePlan(title="苏绣", central_message=FACT,
                sections=[{"title":"工艺","purpose":"介绍","evidence_ids":[self.eid]}]))
            self.store.get(tid).review_required = False
            self.store.confirm(tid, JointConfirmation(audience="读者", genre="post", language="English"))
            url = BASE + "/" + tid
            verdict = dict(support_type="DIRECT_SUPPORT", evidence_ids=[self.eid],
                           excerpts=[FACT], critical_gap=False, reason="离线证据")
            reply = SimpleNamespace(content=json.dumps(dict(gaps=[], verdicts=[
                dict(verdict, target="central_message"),dict(verdict, target="section:0")])))
            with patch.object(gate, "_live_judge") as judge:
                judge.return_value.invoke.return_value = reply
                r = self.c.post(url + "/gate-" + letter + "/check", json={})
                self.assertEqual(r.status_code, 200, r.text)
                data = r.json()["data"]
                self.assertIs(data["gate_" + letter + "_passed"], True)
                self.assertNotIn("gate_" + other + "_passed", data)
                self.assertEqual(data["fact_verification_status"], "NOT_VERIFIED")
                self.assertEqual(self.c.post(url + "/gate-" + other + "/check").status_code,409)
                self.assertEqual(judge.return_value.invoke.call_count,1)
            wf = self.c.get(url).json()["data"]["workflow"]
            self.assertEqual(wf["gates"]["A"]["decided_by"], "system")
            self.assertEqual(wf["gates"]["B"]["decided_by"], "user")

    def test_tea_retrieval(self):
        tid=self.new_task("茶文化")
        found=self.store.evidence_pack_store.get(self.store.get(tid).ground.evidence_pack_id)
        self.assertEqual([r.statement for r in found.items],[ROWS[1]["statement"]])
        self.assertEqual(len(self.pack.items),1)

    def test_no_padding(self):
        with patch.object(kb_local,'_load_evidence',lambda:{"by_category":{"culture":ROWS[:1]}}):
            tid=self.new_task("茶文化")
            self.assertEqual(self.store.machine.get(tid).stage,"GROUND")

    def test_zero_safe_candidates(self):
        self.base["central_message"]="镇湖聚集大量绣娘"
        self.assertEqual(self.candidates(),[])
        self.assertEqual(self.confirm(0).status_code,409)
        self.assertFalse(self.session.directions)

    def test_conflict(self):
        self.base["sections"][0]["purpose"]="冲突"
        self.assertEqual(self.candidates(),[])

    def test_no_citation(self):
        self.base["sections"][0]["evidence_ids"]=["foreign"]
        self.assertEqual(self.candidates(),[])
        self.assertFalse(self.seen)

    def test_omitted_angle_fails_closed(self):
        self.missing="angles"
        self.assertEqual(self.post("plan/generate",**SETTINGS).status_code,503)
        self.assertFalse(self.session.directions)
        self.assertFalse(self.store.machine.get(self.tid).gates)

    def test_forgery_or_unknown_choice(self):
        self.assertEqual(self.post("plan",candidate_id="nothing").status_code,409)
        self.assertEqual(self.post("plan",**self.base).status_code,422)
        key=self.candidates()[0]["candidate_id"]
        self.assertEqual(self.post("plan",candidate_id=key,status="SUFFICIENT").status_code,422)
        self.assertEqual(self.post("gate-a/check",status="SUFFICIENT").status_code,422)
        self.assertEqual(self.post("gate-b/check",status="SUFFICIENT").status_code,422)
        self.assertIsNone(self.session.plan)

    def test_cross_task_and_replay(self):
        key=self.candidates()[0]["candidate_id"]
        other=self.new_task()
        r=self.c.post(BASE+"/"+other+"/plan",json={"candidate_id":key})
        self.assertEqual(r.status_code,409)
        self.assertEqual(self.post("plan",candidate_id=key).status_code,200)
        self.assertEqual(self.post("plan",candidate_id=key).status_code,409)

    def test_old_batch(self):
        key=self.candidates()[0]["candidate_id"]
        self.candidates()
        self.assertEqual(self.post("plan",candidate_id=key).status_code,409)

    def test_changed_requirements(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev,user_requirements="新增镇湖从业人数").status_code,409)
        self.assertEqual(self.confirm(rev,audience="其他读者").status_code,409)
        self.assertFalse(self.session.joint_confirmed)
        self.assertEqual(len(self.seen),1)

    def test_changed_payload(self):
        rev=self.choose()
        self.session.plan.title="不同的标题"
        self.assertEqual(self.confirm(rev).status_code,409)

    def test_revised_and_old_confirmation(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev).status_code,200)
        r=self.post("feedback",instruction="写得口语一些",expected_plan_revision=rev)
        self.assertEqual(r.status_code,200,r.text)
        self.assertFalse(self.session.joint_confirmed)
        self.assertEqual(self.confirm(rev).status_code,409)
        self.assertEqual(self.confirm(self.session.plan.version).status_code,200)
        self.assertEqual(len(self.seen),2)

    def test_unsupported_revision(self):
        rev=self.choose()
        self.confirm(rev)
        self.base["title"]="镇湖有很多绣娘"
        r=self.post("feedback",instruction="补充从业者",expected_plan_revision=rev)
        self.assertEqual(r.json()["data"]["plan_revision"]["status"],"FAILED")
        self.assertNotIn("镇湖",r.text)
        self.assertFalse(self.store.machine.get(self.tid).gates)
        self.assertIsNone(self.session.plan)
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,409)

    def test_pack_collision_and_changed_quote(self):
        rev=self.choose()
        self.pack.items[0].spans[0].text="替换原文"
        with self.assertRaises(EvidenceStoreError):
            self.store.evidence_pack_store.put(self.pack)
        # Simulate an administrator replacing the store, not a supported put().
        replacement=EvidencePackStore()
        replacement.put(self.pack)
        self.store.bind_evidence_pack_store(replacement)
        self.assertEqual(self.confirm(rev).status_code,409)

    def test_create_guard(self):
        rev=self.choose()
        self.confirm(rev)
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,200)
        self.session.task.user_requirements="已变更"
        with self.assertRaises(CreateContextError) as e:
            prepare_create_context(self.tid,session_store=self.store)
        self.assertEqual(e.exception.code,"STALE_REVIEW")

    def test_race(self):
        self.hook=lambda: self.store.feedback_text(self.tid,"另一个线程修改")
        self.assertEqual(self.post("plan/generate",**SETTINGS).status_code,409)
        self.assertFalse(self.session.directions)
        self.assertFalse(self.session.planning)

    def test_concurrent(self):
        entered,release=Event(),Event()
        self.hook=lambda: (entered.set(),release.wait(3))
        with ThreadPoolExecutor(max_workers=1) as pool:
            job=pool.submit(self.post,"plan/generate",**SETTINGS)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.post("plan/generate",**SETTINGS).status_code,409)
            finally:
                release.set()
            self.assertEqual(job.result().status_code,200)
        self.assertEqual(len(self.seen),1)

    def test_judge_unavailable(self):
        with patch.object(gate,"_live_judge",side_effect=gate.GateBServiceError("MODEL_UNAVAILABLE","unavailable",503)):
            self.assertEqual(self.post("plan/generate",**SETTINGS).status_code,503)
        self.assertFalse(self.session.planning)
        self.assertFalse(self.session.directions)

    def test_changed_brief_invalidates_both(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev).status_code,200)
        response=self.post("plan/generate",**dict(SETTINGS,expected_plan_revision=rev,language="Chinese"))
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()["data"]["task"]["workflow"]["gates"])
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,409)
        self.assertEqual(self.confirm(rev).status_code,409)

    def test_stale_tab_cannot_enter_a_new_confirmed_plan(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev).status_code,200)
        self.base["title"]="另一个角度"
        revised=self.post("feedback",instruction="调整角度",expected_plan_revision=rev)
        current=revised.json()["data"]["task"]["workflow"]["plan_revision"]
        self.assertGreater(current,rev)
        self.assertEqual(self.confirm(current).status_code,200)
        before=self.c.get(self.url).json()["data"]
        self.assertEqual(self.post("enter-create",expected_plan_revision=rev).status_code,409)
        self.assertEqual(self.c.get(self.url).json()["data"],before)
        self.assertEqual(self.post("enter-create",expected_plan_revision=current).status_code,200)
        self.assertEqual(len(self.seen),2)

    def test_enter_requires_explicit_revision(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev).status_code,200)
        self.assertEqual(self.c.post(self.url+"/enter-create").status_code,409)
        for body in [{},{"expected_plan_revision":True},{"expected_plan_revision":str(rev)},
                     {"expected_plan_revision":rev,"decision":"passed"}]:
            self.assertEqual(self.post("enter-create",**body).status_code,422)
        self.assertEqual(self.store.machine.get(self.tid).stage,"PLAN")
        self.assertEqual(len(self.seen),1)

    def test_clear_optional_settings_rechecks_then_enters(self):
        rev=self.choose()
        self.assertEqual(self.confirm(rev).status_code,200)
        settings=dict(SETTINGS,expected_plan_revision=rev,platform=None,user_requirements="")
        result=self.post("plan/generate",**settings).json()["data"]
        key=result["candidates"][0]["candidate_id"]
        chosen=self.post("plan",candidate_id=key).json()["data"]
        current=chosen["workflow"]["plan_revision"]
        self.assertFalse(chosen["task"]["user_requirements"])
        self.assertIsNone(chosen["task"]["platform"])
        self.assertEqual(self.confirm(current).status_code,409)
        self.assertEqual(self.confirm(current,platform=None,user_requirements="").status_code,200)
        self.assertEqual(self.post("enter-create",expected_plan_revision=current).status_code,200)
        self.assertEqual(len(self.seen),2)

    def test_js_request_and_response_contract(self):
        import subprocess
        initial=self.c.get(self.url).json()["data"]
        g=self.post("plan/generate",**SETTINGS).json()
        choice=dict(candidate_id=g["data"]["candidates"][0]["candidate_id"])
        p=self.post("plan",**choice).json()
        confirmation=dict(SETTINGS,expected_plan_revision=p["data"]["workflow"]["plan_revision"])
        a=self.post("confirm",**confirmation).json()
        cases=[("plan/generate", SETTINGS),("plan",choice),("confirm",confirmation)]
        enter=dict(expected_plan_revision=confirmation["expected_plan_revision"])
        created=self.post("enter-create",**enter)
        self.assertEqual(created.status_code,200)
        data=dict(initial=initial,replies=[g,p,a],created=created.json(),requests=[
            dict(url=self.url+"/"+name,body=body) for name,body in cases])
        result=subprocess.run(["node","tests/s14c_workbench.cjs"],input=json.dumps(data),
                              text=True,capture_output=True,timeout=15,encoding="utf-8")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("PASS",result.stdout)

    def test_saved_history_is_private(self):
        rev=self.choose()
        r=self.post("feedback",instruction="调整表达",expected_plan_revision=rev)
        self.assertEqual(r.status_code,200)
        self.assertEqual(len(self.session.review_history),2)
        self.assertIn(rev,self.session.review_history)
        self.assertNotIn('review_history',r.text)

    def test_invalid_feedback_no_late_save(self):
        rev=self.choose()
        self.confirm(rev)
        self.hook=lambda: self.store.feedback_text(self.tid, '其他请求')
        r=self.post("feedback",instruction="调整表达",expected_plan_revision=rev)
        self.assertEqual(r.status_code,409)
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.session.joint_confirmed)

    def test_model_failure_does_not_echo(self):
        self.hook=lambda: (_ for _ in ()).throw(RuntimeError("PRIVATE_FIXTURE_42"))
        r=self.post("plan/generate",**SETTINGS)
        self.assertEqual(r.status_code,503)
        self.assertNotIn("PRIVATE_FIXTURE_42",r.text)
        self.assertFalse(self.session.directions)
