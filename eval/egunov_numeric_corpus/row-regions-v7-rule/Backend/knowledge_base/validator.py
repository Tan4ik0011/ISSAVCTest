"""User-defined rule DSL — validation and management.

Users can write YAML rules in the same format as built-in rules.
This module validates custom rule files and handles loading them
alongside the built-in rules.

Custom rules directory convention:
  <project>/.hpc-analyzer/rules/*.yaml
  or any path passed via --rule-dir.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .loader import KnowledgeRule, _parse_rule

# Allowed top-level keys in a rule file
_ALLOWED_TOP_KEYS = {"rules", "id", "name", "description", "category",
                     "conditions", "not", "action", "action_params",
                     "priority", "confidence", "architectures", "patterns",
                     "level"}

# Allowed fact types (must exist in the system)
_KNOWN_FACTS = {
    "has_pattern", "loop_exists", "no_loop_carried_dependence",
    "has_branching", "has_early_exit", "has_volatile_access",
    "has_existing_pragma", "has_func_call", "has_indirect_index",
    "has_non_affine_index", "has_recurrence", "has_pointer_swap",
    "has_unrollable_dep", "has_independent_access",
    "has_aligned_access", "has_misaligned_access",
    "has_aos_access", "has_reduction",
    "has_first_element_alignment",
    "has_inner_step", "has_first_block_offset",
    "aligned_pointers_per_function",
    "no_alignment", "has_assume_aligned",
    "tile_footprint_warning", "has_leading_dim_misalignment",
    "has_unknown_leading_dim", "has_stride_access",
    "architecture_supports",
    # User-defined facts:
    "user_pattern", "has_user_pattern",
}

# Allowed action types
_KNOWN_ACTIONS = {
    "add_pragma", "skip_simd", "add_annotation",
    "rewrite_intrinsics", "rewrite_templates", "diagnostic",
}


@dataclass(slots=True)
class ValidationError:
    """One validation error in a rule definition."""
    rule_id: str
    field: str
    message: str


@dataclass(slots=True)
class ValidationResult:
    """Result of validating a rule file."""
    valid: bool = True
    errors: list[ValidationError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rules: list[KnowledgeRule] = field(default_factory=list)

    def merge(self, other: ValidationResult) -> None:
        self.valid = self.valid and other.valid
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)
        self.rules.extend(other.rules)


def validate_rule_file(path: str | Path) -> ValidationResult:
    """Validate a single YAML rule file and return parsed rules.

    Checks:
      - Valid YAML syntax
      - Required fields present
      - Known fact types, valid comparator values
      - Known action types
      - Non-empty conditions list
    """
    result = ValidationResult()
    p = Path(path)

    if not p.exists():
        result.valid = False
        result.errors.append(ValidationError(
            rule_id="(file)", field="path",
            message=f"Файл не найден: {p}",
        ))
        return result

    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        result.valid = False
        result.errors.append(ValidationError(
            rule_id="(file)", field="yaml",
            message=f"Ошибка YAML: {exc}",
        ))
        return result

    if not isinstance(raw, dict):
        result.valid = False
        result.errors.append(ValidationError(
            rule_id="(file)", field="root",
            message="Корневой элемент должен быть словарем (YAML mapping)",
        ))
        return result

    # Check for unknown top-level keys
    for key in raw:
        if key not in _ALLOWED_TOP_KEYS:
            result.warnings.append(
                f"Неизвестный ключ на верхнем уровне: {key}"
            )

    # Extract rules — either `rules: [...]` or a single rule dict
    rules_data: list[dict[str, Any]] = []
    if "rules" in raw and isinstance(raw["rules"], list):
        rules_data = raw["rules"]
    elif "id" in raw:
        rules_data = [raw]
    else:
        result.valid = False
        result.errors.append(ValidationError(
            rule_id="(file)", field="rules",
            message="Нет поля 'rules' (список правил) или 'id' (одно правило)",
        ))
        return result

    for item in rules_data:
        item_result = _validate_single_rule(item)
        result.merge(item_result)

    return result


def _validate_single_rule(item: dict[str, Any]) -> ValidationResult:
    """Validate one rule dict and return parsed rule + errors."""
    result = ValidationResult()
    rid = str(item.get("id", "(unknown)"))

    # ── Required fields ──────────────────────────────────────────────
    required = ["id", "name", "category"]
    for field_name in required:
        if field_name not in item:
            result.valid = False
            result.errors.append(ValidationError(
                rule_id=rid, field=field_name,
                message=f"Обязательное поле '{field_name}' отсутствует",
            ))

    if "conditions" not in item or not isinstance(item["conditions"], list):
        result.valid = False
        result.errors.append(ValidationError(
            rule_id=rid, field="conditions",
            message="Поле 'conditions' обязательно и должно быть списком",
        ))
        return result
    if not item["conditions"]:
        result.valid = False
        result.errors.append(ValidationError(
            rule_id=rid, field="conditions",
            message="Список 'conditions' не может быть пустым",
        ))
        return result

    # ── Validate conditions ──────────────────────────────────────────
    for ci, cond in enumerate(item["conditions"]):
        if not isinstance(cond, dict):
            result.valid = False
            result.errors.append(ValidationError(
                rule_id=rid, field=f"conditions[{ci}]",
                message="Каждое условие должно быть словарем",
            ))
            continue

        fact_type = cond.get("fact", "")
        if not fact_type:
            result.valid = False
            result.errors.append(ValidationError(
                rule_id=rid, field=f"conditions[{ci}].fact",
                message="Поле 'fact' обязательно",
            ))
        elif fact_type not in _KNOWN_FACTS and not fact_type.startswith("has_"):
            # Allow unknown facts but warn
            result.warnings.append(
                f"Правило {rid}: неизвестный fact_type '{fact_type}' "
                f"(возможно, пользовательский)"
            )

        comparator = cond.get("comparator", "eq")
        valid_comparators = {"eq", "neq", "in", "not_in", "exists", "gt", "lt"}
        if comparator not in valid_comparators:
            result.warnings.append(
                f"Правило {rid}: неизвестный comparator '{comparator}' "
                f"(допустимые: {', '.join(sorted(valid_comparators))})"
            )

    # ── Validate negative conditions ─────────────────────────────────
    neg_conds = item.get("not", [])
    if not isinstance(neg_conds, list):
        result.warnings.append(
            f"Правило {rid}: поле 'not' должно быть списком"
        )

    # ── Validate action ──────────────────────────────────────────────
    action = item.get("action", "")
    if action and action not in _KNOWN_ACTIONS:
        result.warnings.append(
            f"Правило {rid}: неизвестное действие '{action}'"
        )

    # ── Validate action_params ───────────────────────────────────────
    action_params = item.get("action_params", {})
    if action == "add_pragma" and isinstance(action_params, dict):
        if "pragma_template" not in action_params and "pragma" not in action_params:
            result.warnings.append(
                f"Правило {rid}: add_pragma требует "
                f"'pragma_template' или 'pragma' в action_params"
            )

    # ── Parse if no errors ───────────────────────────────────────────
    if result.valid:
        parsed = _parse_rule(item)
        if parsed:
            result.rules.append(parsed)
        else:
            result.valid = False
            result.errors.append(ValidationError(
                rule_id=rid, field="(parse)",
                message="Не удалось распарсить правило (ошибка формата)",
            ))

    return result


def find_custom_rules_dirs() -> list[Path]:
    """Find directories with custom rules.

    Checks:
      1. $PWD/.hpc-analyzer/rules/
      2. $HOME/.hpc-analyzer/rules/
      3. HPC_RULES_DIR environment variable
    """
    dirs: list[Path] = []

    # Project-local
    local = Path.cwd() / ".hpc-analyzer" / "rules"
    if local.is_dir():
        dirs.append(local)

    # User-global
    home = Path.home() / ".hpc-analyzer" / "rules"
    if home.is_dir():
        dirs.append(home)

    # Env var
    env = os.environ.get("HPC_RULES_DIR", "")
    if env:
        env_path = Path(env)
        if env_path.is_dir():
            dirs.append(env_path)

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[Path] = []
    for d in dirs:
        s = str(d.resolve())
        if s not in seen:
            seen.add(s)
            unique.append(d)
    return unique


def load_custom_rules() -> list[KnowledgeRule]:
    """Load all custom rules from standard directories."""
    from .loader import load_knowledge_base

    rules: list[KnowledgeRule] = []
    for rules_dir in find_custom_rules_dirs():
        kb = load_knowledge_base(str(rules_dir))
        rules.extend(kb.rules)
    return rules
