"""Formal generation defaults. No model, network, persistence or graph required."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from api.schemas import EvidencePack, EvaluationResult
from tools import content_master_gen as master, transcreation_gen as target, revision_gen as rev
from tools.generation_support import (
    ALLOWED_CLAIM_TYPES, GenerationSupportError, formal_output_rules, require_untagged_draft,
)


class NoHashtags(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent / "fixtures"
        source = json.loads((root / "s1_3b_tea_live_replay.json").read_bytes())
        self.raw = json.loads((root / "s1_4b_r2_answer.json").read_bytes())
        self.clean = deepcopy(self.raw)
        # Separate synthetic control. Never alter the original answer or normalize it in production.
        tag = self.clean["evidence_map"].pop()
        self.assertEqual(tag["claim_type"], "tag")
        self.clean["post"] = self.clean["post"].removesuffix(tag["claim_text"]).rstrip()
        pack = EvidencePack.model_validate(source["pack"])
        self.skills = NS(genre="post", genre_format="social_post", skill_ids=(),
                         loaded=NS(text="Platform guide: tags optional", sha256="a"*64, chars=29, files=[]))
        self.ctx = NS(task_id="tea", plan_revision=1, evidence_pack=pack,
                      evidence_pack_id=pack.evidence_pack_id,
                      task_context=NS(language="English", model_dump=lambda **k: {"user_materials": "#SilkRoad"}),
                      narrative_plan=NS(model_dump=lambda **k: {}))
        self.inp = NS(task_id="tea", base_version_id="b", evaluation_id="e",
                      base_content=source["target_content"], master_content=source["master_content"],
                      evaluation=EvaluationResult.model_validate(source["evaluation_result"]),
                      protected_fact_claims=(), language="English", plan_revision=1, genre="post",
                      evidence_pack=pack, evidence_pack_id=pack.evidence_pack_id, base_content_sha256="h",
                      task_context={}, narrative_plan={})
        self.plan = NS(plan_id="p", execution_snapshot_sha256="b"*64, global_preserve=(), targets=(),
                       protected_fact_claims=[{"claim_text": r["claim_text"]} for r in source["target_evidence_map"]],
                       base_evidence_ids=[item.evidence_id for item in pack.items])

    def generate(self, payload):
        # No SDK request. The public revision route explicitly requests this check.
        gen = NS(is_test_double=True, invoke=lambda messages: json.dumps(payload, ensure_ascii=False))
        with patch.object(rev, "get_model_profile_metadata", return_value={}), \
             patch.object(rev, "_write_debug_sample"):
            return rev.generate_revision(self.inp, self.plan, generator=gen, skills=self.skills,
                                         require_untagged=True, diagnostic_store=rev.GenerationDiagnosticStore())

    def test_three_prompts(self):
        m = NS(title="茶", text="饮茶。", evidence_map=[], research_gaps=[], master_language="zh-CN")
        for text in (master.build_content_master_prompt(self.ctx, self.skills),
                     target.build_transcreation_prompt(self.ctx, m, self.skills),
                     rev.build_revision_prompt(self.inp, self.plan, self.skills)):
            self.assertIn(formal_output_rules(), text)
            self.assertIn(", ".join(sorted(ALLOWED_CLAIM_TYPES)), text)
            self.assertNotIn("标签须在正文内出现", text)
            self.assertNotIn("#SilkRoad", text)

    def test_original_r2_invalid_type_stays_invalid(self):
        with self.assertRaises(rev.RevisionGenerationError) as exc:
            self.generate(self.raw)
        self.assertEqual(exc.exception.code, "EVIDENCE_MAP_INVALID")
        self.assertIn("evidence_map[3].claim_type", exc.exception.reason)
        self.assertNotIn("tag", ALLOWED_CLAIM_TYPES)

    def test_no_tag_control_retains_gap(self):
        d = self.generate(self.clean)
        self.assertEqual(d.content, self.clean["post"])
        self.assertEqual(d.genre_output["hashtags"], [])
        self.assertEqual(d.research_gaps, self.raw["research_gaps"])
        self.assertNotIn("canonical evidence", d.content)
        self.assertEqual(len(d.evidence_map), 3)

    def test_mislabelled_tag_as_fact(self):
        self.raw["evidence_map"][-1]["claim_type"] = "fact"
        with self.assertRaisesRegex(rev.RevisionGenerationError, "social hashtags"):
            self.generate(self.raw)

    def test_unmapped_tag_line(self):
        self.clean["post"] += "\n\n#Tea"
        with self.assertRaisesRegex(rev.RevisionGenerationError, "social hashtags"):
            self.generate(self.clean)

    def test_source_tags_are_not_permission(self):
        self.ctx.evidence_pack.items[0].statement += " #SilkRoad"
        snap = self.ctx.evidence_pack.model_dump()
        d = target.parse_target_output(self.clean, ctx=self.ctx, skills=self.skills)
        self.assertEqual(d.genre_output["hashtags"], [])
        self.assertNotIn("#SilkRoad", d.content)
        for field in ("hashtags", "post", "five_w"):
            payload = deepcopy(self.clean)
            payload[field] = {"hashtags": ["#SilkRoad"], "post": d.content+" #SilkRoad",
                              "five_w": {"why": "#SilkRoad"}}[field]
            with self.assertRaisesRegex(GenerationSupportError, "social hashtags"):
                target.parse_target_output(payload, ctx=self.ctx, skills=self.skills)
        self.assertEqual(self.ctx.evidence_pack.model_dump(), snap)

    def test_chinese_master(self):
        payload = {"title":"茶", "text":"人们饮茶。", "evidence_map":[
            dict(claim_id="C1",claim_text="人们饮茶。",claim_type="fact",
                 evidence_ids=[self.ctx.evidence_pack.items[0].evidence_id])]}
        master.parse_content_master_output(payload, ctx=self.ctx)
        payload["text"] += "\n＃丝绸之路"
        with self.assertRaisesRegex(GenerationSupportError, "social hashtags"):
            master.parse_content_master_output(payload, ctx=self.ctx)

    def test_plain_hashes(self):
        require_untagged_draft("# Heading\nC# / issue #123 / https://example.org/news#intro", {"hashtags":[]})
        for s in ["#Tea", "Tea. #SilkRoad", "＃茶文化", "中国茶#茶文化", "#2026Tea"]:
            with self.assertRaises(GenerationSupportError):
                require_untagged_draft(s, {})


if __name__ == "__main__":
    unittest.main()
