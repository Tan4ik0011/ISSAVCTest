"""Deterministic branch inputs and observed path coverage for the runner."""
from __future__ import annotations

import re
import math
from dataclasses import dataclass


PROFILES = {1: "below", 2: "above", 3: "equal", 4: "alternating", 5: "special"}


@dataclass(frozen=True)
class BranchProbe:
    condition: str
    array: str
    threshold: str
    operator: str
    dtype: str
    scalar_value: str = "1.5"

    def instrument(self, source: str) -> str:
        return re.sub(
            r"if\s*\(\s*" + re.escape(self.condition) + r"\s*\)",
            "if (__issavct_probe(" + self.condition + "))", source, count=1,
        )

    def inputs(self) -> str:
        # Use the same distinct scalar values as the generic wrapper. Accept
        # one scalar parameter or a finite literal as the threshold.
        threshold = self.threshold
        if re.fullmatch(r"[A-Za-z_]\w*", threshold):
            threshold = self.scalar_value
        t = self.dtype
        return f"""
    const {t} branch_threshold = static_cast<{t}>({threshold});
    const {t} branch_low = std::nextafter(branch_threshold, -std::numeric_limits<{t}>::infinity());
    const {t} branch_high = std::nextafter(branch_threshold, std::numeric_limits<{t}>::infinity());
    for (std::size_t k = 0; branch_profile && k < storage_size; ++k) {{
        {t} value = branch_threshold;
        if (branch_profile == 1) value = branch_low;
        if (branch_profile == 2) value = branch_high;
        if (branch_profile == 4) value = k % 2 ? {'branch_low' if self.operator == '>=' else 'branch_high'} : branch_threshold;
        if (branch_profile == 4 && {str(self.operator in ('<', '>')).lower()})
            value = k % 2 ? branch_high : branch_low;
        if (branch_profile == 5) {{
            const {t} special[] = {{-0.0, 0.0, branch_threshold, branch_low, branch_high,
                std::numeric_limits<{t}>::quiet_NaN(),
                std::numeric_limits<{t}>::infinity(), -std::numeric_limits<{t}>::infinity()}};
            value = special[k % 8];
        }}
        {self.array}_ref[k] = value;
        {self.array}_opt[k] = value;
    }}
"""


def branch_probe(source: str, sig: dict) -> BranchProbe | None:
    if sig.get('return_type', 'void') != 'void':
        return None
    if {name for _, name in sig.get('ints', [])} & {'width', 'height', 'depth'}:
        return None
    matches = list(re.finditer(r"\bif\s*\(([^()]*)\)", source))
    if len(matches) != 1:
        return None
    condition = matches[0].group(1).strip()
    m = re.fullmatch(
        r"(\w+)\s*\[\s*(\w+)\s*\]\s*(<=|>=|==|!=|<|>)\s*"
        r"([A-Za-z_]\w*|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?)", condition,
    )
    if not m:
        return None
    pointers = dict((name, dtype) for dtype, name in sig['pointers'])
    dtype = pointers.get(m[1])
    if dtype not in {'float', 'double'}:
        return None
    if re.search(r'\bfor\s*\(\s*(?:int|size_t|std::size_t)\s+' + re.escape(m[2]) + r'\s*=', source) is None:
        return None
    if re.fullmatch(r"[A-Za-z_]\w*", m[4]) and m[4] not in {n for _, n in sig['doubles']}:
        return None
    if not re.fullmatch(r"[A-Za-z_]\w*", m[4]) and not math.isfinite(float(m[4].rstrip('fF'))):
        return None
    values = scalar_values(sig)
    return BranchProbe(condition, m[1], m[4], m[3], dtype, values.get(m[4], "1.5"))


def scalar_values(sig: dict) -> dict[str, str]:
    # Equal threshold/bias used to make an incorrect <= to < mutation invisible.
    return {name: str(1.5 + index * 0.5) for index, (_, name) in enumerate(sig['doubles'])}


def coverage_summary(cases: list[dict]) -> dict:
    relevant = [c for c in cases if len(c['arguments']) == 3 and c['arguments'][1] == '0']
    profiles = {int(c['arguments'][2]): c for c in relevant}
    observed = [c for c in profiles.values() if c.get('valid')]
    all_true = any(c.get('branch_true', 0) > 0 and c.get('branch_false') == 0 for c in observed)
    all_false = any(c.get('branch_false', 0) > 0 and c.get('branch_true') == 0 for c in observed)
    mixed = profiles.get(4, {})
    complete = (set(PROFILES) <= profiles.keys() and all(c.get('valid') for c in relevant)
                and all_true and all_false and mixed.get('branch_true', 0) > 0
                and mixed.get('branch_false', 0) > 0)
    return {'required': True, 'profiles': [PROFILES[k] for k in sorted(profiles) if k in PROFILES],
            'all_true': all_true, 'all_false': all_false, 'both_outcomes': bool(complete),
            'verified': bool(complete)}
