from __future__ import annotations

import difflib
from collections import defaultdict

from .models import AnalysisIssue


class OptimizerEngine:
    """Produces semantic-preserving review annotations or controlled rewrites.

    `restrict`, aligned allocation and SIMD pragmas are promises about the program.
    The ``annotate`` mode inserts comments that a developer can review and apply
    deliberately.  The ``rewrite`` mode applies **auto-safe** fixes (Level 1) and
    optionally **unsafe** fixes (Level 2) while still annotating issues that have
    no automatic fix.
    """

    def annotate(
        self, code: str, issues: list[AnalysisIssue], *, enabled: bool = True
    ) -> tuple[str, str]:
        if not enabled or not issues:
            return code, ""

        comments: dict[int, list[str]] = defaultdict(list)
        for issue in issues:
            if not issue.recommendation or issue.line < 1:
                continue
            message = " ".join(issue.recommendation.split())
            comment = (
                f"// HPC Analyzer [{issue.severity}/{issue.category_id}]: {message}"
            )
            if comment not in comments[issue.line]:
                comments[issue.line].append(comment)

        source_lines = code.splitlines(keepends=True)
        annotated: list[str] = []
        for line_number, line in enumerate(source_lines, start=1):
            indentation = line[: len(line) - len(line.lstrip())]
            for comment in comments.get(line_number, []):
                if annotated and annotated[-1].strip() == comment:
                    continue
                annotated.append(f"{indentation}{comment}\n")
            annotated.append(line)

        annotated_code = "".join(annotated)
        if code and not source_lines:
            annotated_code = code

        diff = "".join(
            difflib.unified_diff(
                code.splitlines(keepends=True),
                annotated_code.splitlines(keepends=True),
                fromfile="original.cpp",
                tofile="annotated.cpp",
            )
        )
        return annotated_code, diff

    def rewrite(
        self,
        code: str,
        issues: list[AnalysisIssue],
        *,
        apply_unsafe: bool = False,
    ) -> tuple[str, str]:
        """Apply automatic rewrites and annotate remaining issues.

        *auto_safe* issues (Level 1) are always applied.
        *unsafe* issues (Level 2) are applied only when *apply_unsafe* is True;
        otherwise they receive annotation comments like ``annotate`` mode.
        Issues without a ``suggested_rewrite`` always receive annotation comments.
        """
        if not issues:
            return code, ""

        # -- Phase 1: apply concrete rewrites -----------------------------------
        # Sort by fragment length (longest first) so that a more-inclusive rewrite
        # (e.g. full loop body → tiling) runs before a shorter substring rewrite
        # (e.g. single for-line → pragma).  After the longer rewrite replaces a
        # larger region, the shorter fragment will no longer be found in the code
        # and is skipped, avoiding semantically conflicting combined rewrites.
        #
        # Additionally, track modified source-line ranges.  If a subsequent issue
        # targets a line range that overlaps with an already-modified range, skip
        # it — this prevents pragma stacking on the same line and prevents inner-
        # loop pragma strategies from inserting intervening code when the outer
        # loop has a `collapse(N)` rewrite that requires perfect nesting.
        result = code
        applied_lines: set[int] = set()
        modified_ranges: list[tuple[int, int]] = []  # (start_line, end_line) inclusive
        sorted_issues = sorted(
            issues,
            key=lambda i: len(i.original_fragment or ""),
            reverse=True,
        )
        for issue in sorted_issues:
            if not issue.original_fragment or not issue.suggested_rewrite:
                continue
            if not issue.auto_safe and not apply_unsafe:
                continue
            if issue.original_fragment not in result:
                continue

            # Calculate line range of this issue's original_fragment
            fr_start = issue.line
            fr_end = issue.line + issue.original_fragment.count("\n")

            # Skip if this range overlaps any already-modified range
            overlaps = False
            for mr_start, mr_end in modified_ranges:
                if not (fr_end < mr_start or fr_start > mr_end):
                    overlaps = True
                    break
            if overlaps:
                continue

            result = result.replace(issue.original_fragment, issue.suggested_rewrite, 1)
            applied_lines.add(issue.line)
            modified_ranges.append((fr_start, fr_end))

        # -- Phase 2: add annotation comments for everything else ---------------
        comments: dict[int, list[str]] = defaultdict(list)
        for issue in issues:
            # Skip issues that were already handled by a rewrite
            if issue.line in applied_lines and (
                issue.auto_safe or apply_unsafe
            ):
                continue
            if not issue.recommendation or issue.line < 1:
                continue
            message = " ".join(issue.recommendation.split())
            comment = (
                f"// HPC Analyzer [{issue.severity}/{issue.category_id}]: {message}"
            )
            if comment not in comments[issue.line]:
                comments[issue.line].append(comment)

        source_lines = result.splitlines(keepends=True)
        annotated: list[str] = []
        for line_number, line in enumerate(source_lines, start=1):
            indentation = line[: len(line) - len(line.lstrip())]
            for comment in comments.get(line_number, []):
                if annotated and annotated[-1].strip() == comment:
                    continue
                annotated.append(f"{indentation}{comment}\n")
            annotated.append(line)

        final = "".join(annotated)
        if code and not source_lines:
            final = result

        diff = "".join(
            difflib.unified_diff(
                code.splitlines(keepends=True),
                final.splitlines(keepends=True),
                fromfile="original.cpp",
                tofile="rewritten.cpp",
            )
        )
        return final, diff
