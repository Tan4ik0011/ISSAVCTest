"""Run the existing structural auditor in the Linux runner's AST environment."""

import argparse
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.structural_audit import audit
from Backend.tsvc_context import contract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    original = args.source.read_text(encoding="utf-8")
    candidate = args.candidate.read_text(encoding="utf-8")
    write_json(args.output, audit(original, candidate, contract(original)))


if __name__ == "__main__":
    main()
