from __future__ import annotations

import os

import pytest

from Backend.llm_eval import run_llm_eval


@pytest.mark.live_eval
@pytest.mark.skipif(
    os.getenv("RUN_LLM_LIVE_EVAL") != "1",
    reason="live llama-server/vLLM eval is opt-in and excluded from ordinary CI",
)
def test_live_llm_eval(tmp_path) -> None:
    result = run_llm_eval(tmp_path / "live-eval.db", provider="live")
    assert result["provider"] == "live"
    assert result["metrics"]["eligible_loops"] > 0
