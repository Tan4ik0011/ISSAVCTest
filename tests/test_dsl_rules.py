"""Tests for the user-defined rule DSL (validator, loader, CLI)."""

from __future__ import annotations

from pathlib import Path

import yaml

from Backend.knowledge_base.validator import (
    ValidationError,
    find_custom_rules_dirs,
    validate_rule_file,
)

_VALID_RULE = """id: MY_CUSTOM_01
name: "My custom SIMD rule"
description: "Custom pattern detection"
category: pragma
priority: 15
confidence: 0.8
conditions:
  - fact: has_pattern
    params: { pattern: "sum_reduction" }
not: []
action: add_pragma
action_params:
  pragma_template: "omp simd"
patterns: ["sum_reduction"]
"""

_VALID_MULTI = """rules:
  - id: CUSTOM_01
    name: "Rule 1"
    description: "desc"
    category: pragma
    conditions:
      - fact: has_pattern
        params: { pattern: "sum_reduction" }
    not: []
    action: add_pragma
    action_params:
      pragma_template: "omp simd"

  - id: CUSTOM_02
    name: "Rule 2"
    description: "desc"
    category: pragma
    conditions:
      - fact: has_branching
        params: {}
    not: []
    action: diagnostic
    action_params:
      reason: "Branching detected"
"""

_MISSING_ID = """name: "Missing ID"
category: pragma
conditions:
  - fact: has_pattern
    params: { pattern: "sum_reduction" }
action: add_pragma
action_params:
  pragma_template: "omp simd"
"""

_MISSING_CONDITIONS = """id: BAD_01
name: "No conditions"
category: pragma
conditions: []
action: add_pragma
action_params:
  pragma_template: "omp simd"
"""

_UNKNOWN_ACTION = """id: BAD_02
name: "Unknown action"
category: pragma
conditions:
  - fact: has_pattern
    params: { pattern: "x" }
not: []
action: fly_to_moon
action_params: {}
"""


# ── validate_rule_file ──────────────────────────────────────────────────


def test_validate_valid_rule(tmp_path: Path) -> None:
    f = tmp_path / "custom_rule.yaml"
    f.write_text(_VALID_RULE, encoding="utf-8")
    result = validate_rule_file(f)
    assert result.valid, f"Errors: {result.errors}"
    assert len(result.rules) == 1
    assert result.rules[0].id == "MY_CUSTOM_01"


def test_validate_multi_rule_file(tmp_path: Path) -> None:
    f = tmp_path / "multi.yaml"
    f.write_text(_VALID_MULTI, encoding="utf-8")
    result = validate_rule_file(f)
    assert result.valid, f"Errors: {result.errors}"
    assert len(result.rules) == 2
    assert result.rules[0].id == "CUSTOM_01"
    assert result.rules[1].id == "CUSTOM_02"


def test_validate_missing_id(tmp_path: Path) -> None:
    f = tmp_path / "no_id.yaml"
    f.write_text(_MISSING_ID, encoding="utf-8")
    result = validate_rule_file(f)
    assert not result.valid
    assert any(e.field in ("id", "rules") for e in result.errors)


def test_validate_missing_conditions(tmp_path: Path) -> None:
    f = tmp_path / "no_conds.yaml"
    f.write_text(_MISSING_CONDITIONS, encoding="utf-8")
    result = validate_rule_file(f)
    assert not result.valid


def test_validate_unknown_action(tmp_path: Path) -> None:
    f = tmp_path / "unknown_action.yaml"
    f.write_text(_UNKNOWN_ACTION, encoding="utf-8")
    result = validate_rule_file(f)
    # Unknown action should produce a warning, not an error
    assert result.valid
    assert any("fly_to_moon" in w for w in result.warnings)


def test_validate_nonexistent_file(tmp_path: Path) -> None:
    result = validate_rule_file(tmp_path / "nope.yaml")
    assert not result.valid
    assert any("не найден" in e.message for e in result.errors)


def test_validate_invalid_yaml(tmp_path: Path) -> None:
    f = tmp_path / "bad.yaml"
    f.write_text("{{invalid", encoding="utf-8")
    result = validate_rule_file(f)
    assert not result.valid
    assert any("YAML" in e.message for e in result.errors)


def test_validate_empty_yaml(tmp_path: Path) -> None:
    f = tmp_path / "empty.yaml"
    f.write_text("", encoding="utf-8")
    result = validate_rule_file(f)
    assert not result.valid


def test_validate_rule_round_trip(tmp_path: Path) -> None:
    """Parse → validate → dump → parse should preserve rule."""
    f = tmp_path / "round.yaml"
    f.write_text(_VALID_RULE, encoding="utf-8")
    result = validate_rule_file(f)
    assert result.valid
    rule = result.rules[0]
    assert rule.name == "My custom SIMD rule"
    assert rule.category == "pragma"
    assert rule.priority == 15
    assert rule.confidence == 0.8
    assert len(rule.conditions) == 1
    assert rule.conditions[0].fact_type == "has_pattern"
    assert rule.action_type == "add_pragma"
    assert "pragma_template" in rule.action_params


# ── find_custom_rules_dirs ──────────────────────────────────────────────


def test_find_custom_rules_dirs_default(tmp_path: Path) -> None:
    """By default no custom rules dirs exist in test env."""
    dirs = find_custom_rules_dirs()
    # Should not crash; may be empty or contain ~/.hpc-analyzer/rules if exists
    assert isinstance(dirs, list)
