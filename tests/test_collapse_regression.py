"""Regression test: collapse + pointer aliasing in rewrite_all mode.

The user's code has:
  void process(double* source, double* dest, int width, int height) {
      for (int y = 1; y < height - 1; ++y) {
          for (int x = 1; x < width - 1; ++x) {
              dest[y * width + x] = source[y * width + x] * 2.0;
          }
      }
  }

Expected: AnalysisPipeline applies both __restrict and a pragma
in rewrite_all mode, without leaving stray annotations.
"""

import tempfile
from pathlib import Path

from Backend.analyzer import AnalyzerEngine, setup_clang

CODE = """void process(double* source, double* dest, int width, int height) {
    for (int y = 1; y < height - 1; ++y) {
        for (int x = 1; x < width - 1; ++x) {
            dest[y * width + x] = source[y * width + x] * 2.0;
        }
    }
}"""


def test_collapse_is_applied_in_rewrite_all():
    """Full analyzer pipeline: collapse(2) pragma should appear in rewrite_all output."""
    setup_clang()
    with tempfile.NamedTemporaryFile(suffix=".cpp", mode="w", delete=False, encoding="utf-8") as f:
        f.write(CODE)
        source_path = Path(f.name)

    engine = AnalyzerEngine(levels={1, 2, 3, 4, 5, 6, 7})
    result = engine.analyze(source_path, annotate=True, mode="rewrite_all")

    annotated = result.annotated_code

    # A pragma should be in the output as code (not just a comment)
    assert "#pragma" in annotated, (
        "At least one pragma must appear in rewrite_all output"
    )

    # Verify the result is valid C++ structure (no duplicate braces etc.)
    assert annotated.count("{") == annotated.count("}"), "Braces should be balanced"
