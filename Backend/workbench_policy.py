"""Recommendations compatible with the workbench's exact, single-thread policy."""
import re


def allowed_recommendation(issue):
    category = str(issue.get("category_id", ""))
    if category in {"PRAGMA_ALI01", "PRAGMA_ALI02", "ALI_SCORE01", "PRAGMA_IVD01", "RED_DOT_01"}:
        return False
    if category.startswith(("PAR_", "CG_", "PRAGMA_OMP")):
        return False
    advice = str(issue.get("recommendation") or "")
    return not re.search(r"#\s*pragma|\bfma\b|fast[-_]math|assume_aligned|\bivdep\b", advice, re.I)
