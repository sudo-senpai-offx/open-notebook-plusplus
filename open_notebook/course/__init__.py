"""
Course package for ON++ course-generation pipeline.

Submodules:
  - bloom:      Bloom's Taxonomy verb lists, level mapping, mix validation
  - alignment:  Deterministic alignment audit (blocks export on defects)
"""

from open_notebook.course.bloom import (
    BLOOM_VERBS,
    BLOOM_MIX_PRESETS,
    BLOOM_ORDER,
    BANNED_VERBS,
    bloom_level_for_verb,
    is_banned_verb,
    valid_bloom_level,
    validate_mix,
    preset_mix,
)

__all__ = [
    "BLOOM_VERBS",
    "BLOOM_MIX_PRESETS",
    "BLOOM_ORDER",
    "BANNED_VERBS",
    "bloom_level_for_verb",
    "is_banned_verb",
    "valid_bloom_level",
    "validate_mix",
    "preset_mix",
]
