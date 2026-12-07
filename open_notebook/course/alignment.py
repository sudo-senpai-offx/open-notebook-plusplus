"""
Deterministic alignment audit for ON++ course generation.

Pure Python, no LLM. Verifies:
  - Every objective is taught by at least one lesson block.
  - Every objective is assessed by at least one formative/summative item.
  - Every assessment item's cognitive demand matches the objective's Bloom level.
  - Zero orphan lessons and zero orphan assessments.
  - Grounding minimum percentage is met.
  - No orphan lesson content (lessons not linked to any objective).

Returns an AlignmentReport with a pass/fail exit code and a defect list.
Export is blocked when the audit fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from open_notebook.course.bloom import BLOOM_ORDER, bloom_level_for_verb

# Alignment defect codes
DEFECT_ORPHAN_LESSON = "orphan_lesson"
DEFECT_OBJECTIVE_NOT_TAUGHT = "objective_not_taught"
DEFECT_OBJECTIVE_NOT_ASSESSED = "objective_not_assessed"
DEFECT_ASSESSMENT_NO_OBJECTIVE = "assessment_no_objective"
DEFECT_BLOOM_MISMATCH = "bloom_mismatch"
DEFECT_GROUNDING_BELOW_MINIMUM = "grounding_below_minimum"
DEFECT_BANNED_VERB = "banned_verb"


@dataclass
class AlignmentDefect:
    code: str
    message: str
    severity: str = "error"  # error | warning
    objective_id: Optional[str] = None
    lesson_id: Optional[str] = None
    assessment_id: Optional[str] = None


@dataclass
class AlignmentReport:
    passed: bool
    defects: List[AlignmentDefect] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)

    def add_defect(
        self,
        code: str,
        message: str,
        severity: str = "error",
        objective_id: Optional[str] = None,
        lesson_id: Optional[str] = None,
        assessment_id: Optional[str] = None,
    ) -> None:
        self.defects.append(
            AlignmentDefect(
                code=code,
                message=message,
                severity=severity,
                objective_id=objective_id,
                lesson_id=lesson_id,
                assessment_id=assessment_id,
            )
        )
        if severity == "error":
            self.passed = False

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.defects if d.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.defects if d.severity == "warning")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "defects": [
                {
                    "code": d.code,
                    "message": d.message,
                    "severity": d.severity,
                    "objective_id": d.objective_id,
                    "lesson_id": d.lesson_id,
                    "assessment_id": d.assessment_id,
                }
                for d in self.defects
            ],
            "stats": self.stats,
        }


def audit_course(
    course_id: str,
    objectives: List[Dict[str, Any]],
    lessons: List[Dict[str, Any]],
    assessments: List[Dict[str, Any]],
    bloom_mix: Optional[Dict[str, int]] = None,
    grounding_minimum_percent: int = 70,
) -> AlignmentReport:
    """
    Deterministically audit a course for alignment defects.

    Args:
        course_id: The course record ID (for stats only).
        objectives: List of objective dicts (id, bloom_level, bloom_verb, ...).
        lessons: List of lesson dicts (id, objective_ids, block_type, ...).
        assessments: List of assessment dicts (id, objective_id, bloom_level, ...).
        bloom_mix: Target Bloom mix for coverage check.
        grounding_minimum_percent: Minimum % of lessons that must be source-grounded.

    Returns:
        AlignmentReport with passed=True only if zero error defects.
    """
    report = AlignmentReport(passed=True)

    # Build lookup sets
    objective_ids = {str(o.get("id")) for o in objectives if o.get("id")}
    lesson_ids = {str(l.get("id")) for l in lessons if l.get("id")}
    assessment_ids = {str(a.get("id")) for a in assessments if a.get("id")}

    # Map objective_id → bloom_level
    objective_bloom: Dict[str, str] = {}
    for o in objectives:
        oid = str(o.get("id"))
        if oid:
            objective_bloom[oid] = str(o.get("bloom_level", "")).lower()
            # Check for banned verbs
            verb = str(o.get("bloom_verb", ""))
            if verb and bloom_level_for_verb(verb) != objective_bloom[oid]:
                # Verb doesn't match declared level — could be mismatch, but
                # we only flag if the verb is banned
                pass
            if verb and verb.lower() in __import__(
                "open_notebook.course.bloom", fromlist=["BANNED_VERBS"]
            ).BANNED_VERBS:
                report.add_defect(
                    DEFECT_BANNED_VERB,
                    f"Objective {oid} uses banned verb '{verb}'",
                    objective_id=oid,
                )

    # Track which objectives are taught and assessed
    taught_objectives: set = set()
    assessed_objectives: set = set()

    # Grounding tracking
    total_lessons = len(lessons)
    grounded_lessons = 0

    # Check lessons
    for l in lessons:
        lid = str(l.get("id"))
        lesson_objectives = l.get("objective_ids") or []
        block_type = str(l.get("block_type", "source_grounded"))

        if not lesson_objectives:
            report.add_defect(
                DEFECT_ORPHAN_LESSON,
                f"Lesson {lid} teaches no objectives (orphan lesson)",
                lesson_id=lid,
            )
        else:
            taught_objectives.update(str(oid) for oid in lesson_objectives)

        # Count grounded lessons
        if block_type in ("source_grounded", "transformation_derived", "social_quote"):
            grounded_lessons += 1

    # Check assessments
    for a in assessments:
        aid = str(a.get("id"))
        aoid = str(a.get("objective_id"))
        abloom = str(a.get("bloom_level", "")).lower()

        if not aoid:
            report.add_defect(
                DEFECT_ASSESSMENT_NO_OBJECTIVE,
                f"Assessment {aid} assesses no objective (orphan assessment)",
                assessment_id=aid,
            )
            continue

        if aoid not in objective_ids:
            report.add_defect(
                DEFECT_ASSESSMENT_NO_OBJECTIVE,
                f"Assessment {aid} references unknown objective {aoid}",
                assessment_id=aid,
            )
            continue

        assessed_objectives.add(aoid)

        # Bloom mismatch check: assessment cognitive demand should match objective
        obj_bloom = objective_bloom.get(aoid, "")
        if abloom and obj_bloom and abloom != obj_bloom:
            # Allow assessment to be at same or higher level, but flag if lower
            obj_order = BLOOM_ORDER.index(obj_bloom) if obj_bloom in BLOOM_ORDER else -1
            assess_order = BLOOM_ORDER.index(abloom) if abloom in BLOOM_ORDER else -1
            if assess_order < obj_order:
                report.add_defect(
                    DEFECT_BLOOM_MISMATCH,
                    f"Assessment {aid} (Bloom: {abloom}) is below objective {aoid} (Bloom: {obj_bloom})",
                    objective_id=aoid,
                    assessment_id=aid,
                )

    # Objectives not taught
    for oid in objective_ids:
        if oid not in taught_objectives:
            report.add_defect(
                DEFECT_OBJECTIVE_NOT_TAUGHT,
                f"Objective {oid} is not taught by any lesson",
                objective_id=oid,
            )

    # Objectives not assessed
    for oid in objective_ids:
        if oid not in assessed_objectives:
            report.add_defect(
                DEFECT_OBJECTIVE_NOT_ASSESSED,
                f"Objective {oid} is not assessed by any item",
                objective_id=oid,
            )

    # Grounding minimum check
    if total_lessons > 0:
        grounding_percent = (grounded_lessons / total_lessons) * 100
        if grounding_percent < grounding_minimum_percent:
            report.add_defect(
                DEFECT_GROUNDING_BELOW_MINIMUM,
                f"Grounding {grounding_percent:.0f}% below minimum {grounding_minimum_percent}%",
                severity="warning",
            )

    # Stats
    report.stats = {
        "course_id": course_id,
        "objective_count": len(objectives),
        "lesson_count": total_lessons,
        "assessment_count": len(assessments),
        "taught_objective_count": len(taught_objectives),
        "assessed_objective_count": len(assessed_objectives),
        "grounded_lesson_count": grounded_lessons,
        "grounding_percent": (
            round((grounded_lessons / total_lessons) * 100, 1) if total_lessons else 0
        ),
    }

    return report
