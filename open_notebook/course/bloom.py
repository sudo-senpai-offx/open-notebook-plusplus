"""
Bloom's Taxonomy verb lists and level mapping for ON++ course generation.

Provides deterministic verb lists per Bloom level, target mix presets,
and validation helpers used by the alignment auditor and the LLM
prompting layer.

Bloom levels (ascending cognitive demand):
  remember    → recall facts and basic concepts
  understand  → explain ideas or concepts
  apply       → use information in new situations
  analyze     → draw connections among ideas
  evaluate    → justify a stand or decision
  create      → produce new or original work
"""

from __future__ import annotations

from typing import ClassVar, Dict, List, Set

# Measurable verbs per Bloom level. These are the only verbs the LLM should
# use in objectives; banned verbs (understand, know, learn, grasp) are
# rejected by the linter.
BLOOM_VERBS: Dict[str, List[str]] = {
    "remember": [
        "list", "name", "identify", "recall", "state", "define", "label",
        "match", "select", "reproduce", "memorize", "enumerate", "quote",
    ],
    "understand": [
        "explain", "describe", "paraphrase", "summarize", "interpret",
        "classify", "compare", "contrast", "discuss", "distinguish",
        "restate", "clarify", "illustrate",
    ],
    "apply": [
        "apply", "demonstrate", "solve", "use", "execute", "implement",
        "operate", "calculate", "show", "practice", "schedule", "sketch",
    ],
    "analyze": [
        "analyze", "differentiate", "organize", "attribute", "infer",
        "compare", "contrast", "examine", "test", "question", "diagram",
        "deconstruct", "correlate",
    ],
    "evaluate": [
        "evaluate", "judge", "critique", "justify", "defend", "appraise",
        "argue", "assess", "decide", "prioritize", "recommend", "validate",
    ],
    "create": [
        "create", "design", "construct", "develop", "formulate", "author",
        "build", "compose", "produce", "plan", "invent", "derive",
    ],
}

# Reverse lookup: verb → bloom level
_VERB_TO_LEVEL: Dict[str, str] = {}
for _level, _verbs in BLOOM_VERBS.items():
    for _verb in _verbs:
        _VERB_TO_LEVEL[_verb] = _level

# Non-measurable banned verbs that must not appear in objectives
BANNED_VERBS: Set[str] = {
    "understand", "know", "learn", "grasp", "comprehend", "appreciate",
    "believe", "feel", "think", "realize", "awareness", "familiarity",
}

# Bloom level ordering (ascending cognitive demand)
BLOOM_ORDER: List[str] = [
    "remember", "understand", "apply", "analyze", "evaluate", "create",
]

# Target mix presets (must sum to 100)
BLOOM_MIX_PRESETS: Dict[str, Dict[str, int]] = {
    "foundational": {
        "remember": 30,
        "understand": 30,
        "apply": 20,
        "analyze": 10,
        "evaluate": 5,
        "create": 5,
    },
    "applied": {
        "remember": 10,
        "understand": 15,
        "apply": 30,
        "analyze": 25,
        "evaluate": 15,
        "create": 5,
    },
    "advanced": {
        "remember": 5,
        "understand": 10,
        "apply": 20,
        "analyze": 25,
        "evaluate": 20,
        "create": 20,
    },
}


def bloom_level_for_verb(verb: str) -> str:
    """Return the Bloom level for a given verb, or 'understand' if unknown."""
    return _VERB_TO_LEVEL.get(verb.lower(), "understand")


def is_banned_verb(verb: str) -> bool:
    """Return True if the verb is on the non-measurable banned list."""
    return verb.lower() in BANNED_VERBS


def valid_bloom_level(level: str) -> bool:
    """Return True if the level is a valid Bloom level."""
    return level.lower() in {l.lower() for l in BLOOM_ORDER}


def validate_mix(mix: Dict[str, int]) -> List[str]:
    """
    Validate a Bloom mix dict. Returns a list of error messages (empty if valid).
    Checks: valid levels, values are ints 0-100, sum equals 100.
    """
    errors: List[str] = []
    valid_levels = {l.lower() for l in BLOOM_ORDER}
    total = 0
    for level, value in mix.items():
        if level.lower() not in valid_levels:
            errors.append(f"Invalid Bloom level: {level}")
            continue
        if not isinstance(value, int) or value < 0 or value > 100:
            errors.append(f"Invalid value for {level}: {value} (must be 0-100)")
            continue
        total += value
    if total != 100:
        errors.append(f"Bloom mix must sum to 100, got {total}")
    return errors


def preset_mix(name: str) -> Dict[str, int]:
    """Return a preset Bloom mix by name, or foundational if unknown."""
    return BLOOM_MIX_PRESETS.get(name, BLOOM_MIX_PRESETS["foundational"])
