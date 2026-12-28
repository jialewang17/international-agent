"""Offline role/version checks for the public API and canonical state machine."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

from api import main
from api.schemas import GateDecision
from api.workflow import WorkflowStateMachine, WorkflowError


class GateSchemaTests(unittest.TestCase):
    def setUp(self):
        self.machine = WorkflowStateMachine()
        self.state = self.machine.start("gate-v2-demo")
        self.url = "/api/workflow/gate-v2-demo/gate"
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        for target, attr, value in [(main, "workflow_state_machine", self.machine),
                                    (main.story_session_store, "exists", lambda _: False)]:
            stub = patch.object(target, attr, value)
            stub.start()
            self.addCleanup(stub.stop)
        self.machine.advance(self.state.task_id, "GROUND")
        self.machine.advance(self.state.task_id, "PLAN")
        self.machine.mark_plan_updated(self.state.task_id)

    def write(self, letter, who="user", suffix="?gate_schema_version=2"):
        return self.client.post(self.url + suffix, json={
            "gate": letter, "decision": "approved", "decided_by": who,
        })

    def ready(self):
        task = self.state.task_id
        self.machine.set_evidence_status(task, "SUFFICIENT")
        self.machine.allow_joint_confirmation(task)
        self.assertEqual(self.write("B").status_code, 200)

    def test_meta_and_state_agree(self):
        data = self.client.get("/api/meta").json()
        self.assertEqual(data["gate_schema_version"], 2)
        self.assertEqual([(x["id"], x["role"]) for x in data["gates"]], [
            ("A", "evidence_sufficiency"), ("B", "joint_confirmation"), ("C", "final_approval")])
        self.assertEqual(self.state.gate_schema_version, 2)

    def test_no_unversioned_or_v1_letter_write(self):
        self.machine.allow_joint_confirmation(self.state.task_id)
        for version in ("", "?gate_schema_version=1", "?gate_schema_version=3"):
            for gate in ("A", "B", " b "):
                result = self.write(gate, suffix=version)
                self.assertEqual(result.status_code, 409)
                self.assertEqual(result.json()["detail"]["gate"], "schema")
        self.assertEqual(self.state.gates, {})

    def test_evidence_cannot_be_supplied_by_a_client(self):
        self.machine.allow_joint_confirmation(self.state.task_id)
        for actor in ("user", "system"):
            self.assertEqual(self.write(" a ", actor).status_code, 409)
        self.assertFalse(self.state.gates)

    def test_joint_requires_human_and_validated_settings(self):
        self.assertEqual(self.write("B").status_code, 409)
        self.machine.allow_joint_confirmation(self.state.task_id)
        self.assertEqual(self.write("B", "system").status_code, 409)
        self.assertFalse(self.state.gates)
        self.assertEqual(self.write(" b ").json()["data"]["gates"]["B"]["gate"], "B")

    def test_story_cannot_use_generic_approval_surface(self):
        self.machine.allow_joint_confirmation(self.state.task_id)
        with patch.object(main.story_session_store, "exists", lambda _: True):
            for letter in ("A", " b ", "C"):
                r = self.write(letter)
                self.assertEqual(r.status_code, 409)
                self.assertIn("story task", r.json()["detail"]["reason"])
        self.assertFalse(self.state.gates)

    def test_stale_snapshot_or_wrong_actors_never_open_create(self):
        self.ready()
        state = self.state
        for version in (1, 3, None):
            state.gate_schema_version = version
            with self.assertRaises(WorkflowError):
                self.machine.advance(state.task_id, "CREATE")
        state.gate_schema_version = 2
        for letter, actor in (("A", "user"), ("B", "system")):
            original = state.gates[letter]
            for updates in ({"decided_by": actor}, {"gate": "B" if letter == "A" else "A"}):
                state.gates[letter] = original.model_copy(update=updates)
                with self.assertRaises(WorkflowError):
                    self.machine.advance(state.task_id, "CREATE")
            state.gates[letter] = original
        self.assertEqual(state.stage, "PLAN")

    def test_plan_update_invalidates_both_roles(self):
        self.ready()
        self.machine.mark_plan_updated(self.state.task_id)
        self.assertEqual(self.state.gates, {})
        self.assertEqual(self.state.confirmed_plan_revision, -1)
        self.assertEqual(self.state.evidence_checked_revision, -1)
        with self.assertRaises(WorkflowError):
            self.machine.advance(self.state.task_id, "CREATE")

    def test_c_still_requires_human_and_review_stage(self):
        self.ready()
        self.machine.advance(self.state.task_id, "CREATE")
        self.assertEqual(self.write("C", suffix="").status_code, 409)
        self.machine.advance(self.state.task_id, "REVISE_AUDIT")
        self.assertEqual(self.write("C", "system", "").status_code, 409)
        self.assertEqual(self.write("C", "human", "").status_code, 200)
        self.assertEqual(self.machine.advance(self.state.task_id, "APPROVE").stage, "APPROVE")
