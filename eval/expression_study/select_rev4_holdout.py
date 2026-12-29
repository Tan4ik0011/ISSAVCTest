"""Frozen deterministic loop selection for the rev4 two-project hold-out.

This runner is executed only after the rev4 freeze commit. It never invokes the
certificate producer, native differential tests, or SIMD attribution. The first
four eligible loops per pinned project are ranked solely by SHA-256 of the frozen
seed and complete loop bytes. Shortfalls are reported without relaxing criteria.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from Backend.verification.certificate_verifier import _loops

ROOT = Path(__file__).resolve().parents[2]
SEED = "isac-rev4-unseen-two-project-holdout-v1"
PROTOCOL = "isac-rev4-miniAero-miniAMR-selection-v1"
PER_PROJECT = 4
PROJECTS = {
    "miniAero": {
        "repository": "https://github.com/Mantevo/miniAero",
        "commit": "66f204e8074703c6f791785dfede05368c0b943f",
    },
    "miniAMR": {
        "repository": "https://github.com/Mantevo/miniAMR",
        "commit": "635fef2f83558f09805725428daf366c32428d0c",
    },
}
SUFFIXES = {".c", ".cc", ".cpp", ".cxx"}
EXCLUDED_PARTS = {"test", "tests", "testing", "example", "examples", "driver", "drivers"}
HEADER = re.compile(
    r"for\((?:int|long|size_t|std::size_t)([A-Za-z_]\w*)=0;"
    r"\1<([A-Za-z_]\w*|[0-9]+);(?:\+\+\1|\1\+\+|\1\+=1)\)"
)
ASSIGNMENT = re.compile(r"(?:[A-Za-z_]\w*\[[^\[\]]+\]|[A-Za-z_]\w*)(?:=|\+=|-=|\*=|/=).+;")
ACCESS = re.compile(r"\b([A-Za-z_]\w*)\[([^\[\]]+)\]")
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
ALLOWED_CALLS = {
    "abs",
    "cos",
    "double",
    "exp",
    "fabs",
    "float",
    "fmax",
    "fmin",
    "int",
    "log",
    "pow",
    "sin",
    "sqrt",
    "std",
}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def eligible(loop) -> tuple[bool, str]:
    if not loop.unconditional:
        return False, "not_standalone_in_function_body"
    if not 2 <= len(loop.statements) <= 6:
        return False, "statement_count_outside_2_to_6"
    header = HEADER.fullmatch(loop.header)
    if header is None:
        return False, "unsupported_flat_loop_header"
    induction = header[1]
    normalized = []
    for statement in loop.statements:
        compact = re.sub(r"\s+", "", statement)
        if ASSIGNMENT.fullmatch(compact) is None:
            return False, "non_assignment_or_compound_statement"
        if "->" in compact or "++" in compact or "--" in compact:
            return False, "member_access_or_side_effect_increment"
        for _, index in ACCESS.findall(compact):
            if re.fullmatch(rf"(?:{re.escape(induction)}|[0-9]+|[()+*\-])+", index) is None:
                return False, "non_affine_or_nonlocal_index"
            names = re.findall(r"[A-Za-z_]\w*", re.sub(r"[0-9]+", "", index))
            if any(name != induction for name in names):
                return False, "non_induction_index_identifier"
        if any(name not in ALLOWED_CALLS for name in CALL.findall(compact)):
            return False, "non_whitelisted_call_or_cast"
        normalized.append(compact)
    if len(normalized) != len(set(normalized)):
        return False, "duplicate_statements"
    return True, "eligible"


def function_name(text: str, position: int) -> str:
    prefix = text[:position]
    candidates = list(
        re.finditer(
            r"(?:^|\n)([A-Za-z_][^\n;{}]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\))\s*\{",
            prefix,
        )
    )
    if not candidates:
        return "unresolved"
    name = candidates[-1][2]
    return name if name not in {"if", "for", "while", "switch"} else "unresolved"


def select_project(project: str, snapshot: Path) -> tuple[list[dict], list[dict]]:
    eligible_records = []
    files = sorted(
        path
        for path in snapshot.rglob("*")
        if path.is_file()
        and path.suffix.lower() in SUFFIXES
        and not any(
            part.lower() in EXCLUDED_PARTS for part in path.relative_to(snapshot).parts
        )
    )
    for path in files:
        relative = path.relative_to(snapshot).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for loop in _loops(text):
            accepted, reason = eligible(loop)
            if not accepted:
                continue
            source = text[loop.start : loop.end]
            loop_sha = digest(source)
            rank = digest(SEED + "\0" + source)
            eligible_records.append(
                {
                    "project": project,
                    "path": relative,
                    "function": function_name(text, loop.start),
                    "start_byte": len(text[: loop.start].encode("utf-8")),
                    "end_byte": len(text[: loop.end].encode("utf-8")),
                    "start_line": text.count("\n", 0, loop.start) + 1,
                    "end_line": text.count("\n", 0, loop.end) + 1,
                    "loop_sha256": loop_sha,
                    "selection_rank_sha256": rank,
                    "selection_reason": reason,
                    "loop": source,
                    "header": loop.header,
                    "statements": list(loop.statements),
                    "mechanical_groups": [
                        list(range(0, len(loop.statements), 2)),
                        list(range(1, len(loop.statements), 2)),
                    ],
                }
            )
    # Identical loop bytes are one selection unit even if duplicated in a snapshot.
    unique = {}
    for record in eligible_records:
        unique.setdefault(record["loop_sha256"], record)
    ranked = sorted(
        unique.values(),
        key=lambda item: (item["selection_rank_sha256"], item["path"], item["start_byte"]),
    )
    return ranked[:PER_PROJECT], ranked


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources", type=Path, default=ROOT / "eval/hpc_corpus/sources_rev4"
    )
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    selected = []
    inventory = {}
    for project, metadata in PROJECTS.items():
        snapshot = arguments.sources / project / metadata["commit"]
        if not snapshot.is_dir():
            raise FileNotFoundError(f"Pinned snapshot is absent: {snapshot}")
        chosen, ranked = select_project(project, snapshot)
        selected.extend(chosen)
        inventory[project] = {
            **metadata,
            "eligible_unique_loops": len(ranked),
            "selected_loops": len(chosen),
            "requested_loops": PER_PROJECT,
            "shortfall": PER_PROJECT - len(chosen),
            "all_eligible": ranked,
        }
    report = {
        "protocol": PROTOCOL,
        "selection_seed": SEED,
        "selection_frozen_before_source_review": True,
        "certificate_or_native_executed_by_this_runner": False,
        "projects": inventory,
        "selected": selected,
        "runner_sha256": digest(Path(__file__).read_text(encoding="utf-8")),
    }
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    report["selection_payload_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    (output / "selection.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                project: {
                    key: value for key, value in item.items() if key != "all_eligible"
                }
                for project, item in inventory.items()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
