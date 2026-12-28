"""Strict loader for the ChinaStory Evaluation Skill and its references.

The Judge prompt must contain the *actual* Evaluation Skill text, the formal
rubric v2.1 and the corresponding reference methods. Missing, empty, disabled,
truncated or over-budget files fail closed; this module never summarises or
rewrites the skill prose.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Dict, Optional, Tuple

from api.rubric_loader import Rubric, RubricError, load_rubric
from utils.skill_registry import SkillLoadError, load_required_skills

ROOT = Path(__file__).resolve().parents[1]
EVALUATION_SKILL_ID = "china_story_evaluation"
SKILL_MD_REL = "skills/china-story-evaluation/SKILL.md"
RUBRIC_REL = "eval/CHINASTORY_CONTENT_QUALITY_RUBRIC_v2.1.md"

#: Reference methods that participate in each evaluation run. All are loaded
#: in full; no truncation is allowed.
REFERENCE_FILES: Tuple[Tuple[str, str], ...] = (
    ("rubric-usage", "skills/china-story-evaluation/references/rubric-usage.md"),
    ("cross-cultural-review", "skills/china-story-evaluation/references/cross-cultural-review.md"),
    ("genre-checks", "skills/china-story-evaluation/references/genre-checks.md"),
    ("input-contracts", "skills/china-story-evaluation/references/input-contracts.md"),
    ("output-contracts", "skills/china-story-evaluation/references/output-contracts.md"),
    ("revision-feedback", "skills/china-story-evaluation/references/revision-feedback.md"),
    ("step-contracts", "skills/china-story-evaluation/references/step-contracts.md"),
)

#: Total character budget for the complete evaluation method bundle (all files
#: above + rubric). Current real size is ~63k; exceeding this fails closed.
MAX_EVALUATION_SKILL_CHARS = 90000


class EvaluationSkillError(ValueError):
    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


@dataclass(frozen=True)
class EvaluationSkillBundle:
    skill_ids: Tuple[str, ...]
    loaded_files: Tuple[str, ...]
    chars: int
    sha256: str
    text: str
    rubric: Rubric
    rubric_sha256: str


def load_evaluation_skill(
    *,
    reference_dir: Optional[Path] = None,
    rubric_path: Optional[str] = None,
    max_chars: int = MAX_EVALUATION_SKILL_CHARS,
) -> EvaluationSkillBundle:
    """Load the registered Skill + rubric + references with strict checks."""
    try:
        loaded = load_required_skills(EVALUATION_SKILL_ID)
    except SkillLoadError as exc:
        raise EvaluationSkillError(
            "EVALUATION_SKILL_LOAD_FAILED", str(exc)
        ) from exc
    if loaded.skill_ids != (EVALUATION_SKILL_ID,):
        raise EvaluationSkillError(
            "EVALUATION_SKILL_ID_MISMATCH",
            f"expected only {EVALUATION_SKILL_ID}, got {loaded.skill_ids}",
        )
    if not loaded.text.strip():
        raise EvaluationSkillError("EVALUATION_SKILL_EMPTY", "skill text is empty")

    try:
        rubric = load_rubric(rubric_path)
    except RubricError as exc:
        raise EvaluationSkillError("EVALUATION_RUBRIC_INVALID", str(exc)) from exc
    rubric_file = Path(rubric.source_path)
    try:
        rubric_text = rubric_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvaluationSkillError(
            "EVALUATION_RUBRIC_UNREADABLE", str(exc)
        ) from exc
    if not rubric_text.strip():
        raise EvaluationSkillError("EVALUATION_RUBRIC_EMPTY", "rubric text is empty")

    parts = [loaded.text.strip()]
    files = list(loaded.files)
    files.append(RUBRIC_REL)
    parts.append(f"### File: {RUBRIC_REL}\n{rubric_text.strip()}")

    base_dir = reference_dir or ROOT
    for name, rel in REFERENCE_FILES:
        path = (
            base_dir / rel
            if reference_dir is None
            else base_dir / Path(rel).name
        )
        if not path.is_file():
            raise EvaluationSkillError(
                "EVALUATION_REFERENCE_MISSING", f"missing reference: {rel}"
            )
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise EvaluationSkillError(
                "EVALUATION_REFERENCE_UNREADABLE", f"{rel}: {exc}"
            ) from exc
        if not content.strip():
            raise EvaluationSkillError(
                "EVALUATION_REFERENCE_EMPTY", f"empty reference: {rel}"
            )
        files.append(rel)
        parts.append(f"### File: {rel}\n{content.strip()}")

    text = "\n\n".join(parts)
    if len(text) > max_chars:
        raise EvaluationSkillError(
            "EVALUATION_SKILL_BUDGET_EXCEEDED",
            f"evaluation method bundle is {len(text)} chars, budget {max_chars}",
        )
    return EvaluationSkillBundle(
        skill_ids=loaded.skill_ids,
        loaded_files=tuple(files),
        chars=len(text),
        sha256=sha256(text.encode("utf-8")).hexdigest(),
        text=text,
        rubric=rubric,
        rubric_sha256=sha256(rubric_text.encode("utf-8")).hexdigest(),
    )
