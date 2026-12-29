import subprocess
from types import SimpleNamespace

import pytest

from eval.tsvc151 import cpp_probe_native, cpp_probe_tools
from eval.tsvc151.cpp_probe_tools import validate_request


def request(**extra):
    return {
        "claim": "conditional update preserves inactive a",
        "original": "for(int i=0;i<n;++i) if(b[i]>0) a[i]+=b[i]*c[i];",
        "proposed": "for(int i=0;i<n;++i) if(b[i]>0) a[i]+=b[i]*c[i];",
        **extra,
    }


def test_real_cpp_loops_and_original_names_are_accepted_without_literal_excerpt():
    assert validate_request(request())["original"].startswith("for(")


def test_comments_do_not_trigger_forbidden_keyword_checks():
    result = validate_request(
        request(original="// new mask, no static promise\nfor(int i=0;i<n;++i) a[i]=b[i];")
    )
    assert result["original"].startswith("// new mask")


def test_literal_comment_markers_cannot_hide_actual_forbidden_code():
    with pytest.raises(ValueError):
        validate_request(
            request(proposed='const char* p="/*"; new float[4]; const char*q="*/";')
        )


def test_explicit_bits_are_normalized_but_never_evaluated_as_python_fp():
    result = validate_request(
        request(inputs=[{"n": 40, "a": "0x80000000", "b": ["0"] * 40}])
    )
    assert result["inputs"][0]["a"] == ["80000000"] * 40
    assert result["inputs"][0]["b"] == ["00000000"] * 40
    assert "c" not in result["inputs"][0]


def test_format_only_identity_does_not_dispatch_cpp(tmp_path, monkeypatch):
    monkeypatch.setattr(cpp_probe_tools, "ROOT", tmp_path)
    result = cpp_probe_tools.CppProbeTools(tmp_path / "probe").hypothesis(request())
    assert result["status"] == "non_distinguishing_hypothesis"
    assert result["executed"] is False
    assert not (tmp_path / "probe").exists()


def test_incomplete_recovery_ast_is_not_treated_as_non_observable(monkeypatch):
    monkeypatch.setattr(
        cpp_probe_native, "validate_candidate", lambda *_args: ["unknown declaration"]
    )
    monkeypatch.setattr(
        cpp_probe_native,
        "observable_writes",
        lambda *_args: pytest.fail("Recovery AST was used as a write witness"),
    )
    with pytest.raises(cpp_probe_native.PatchRejected, match="AST validation failed"):
        cpp_probe_native.validate_bodies(request())


@pytest.mark.parametrize("mixed", [False, True])
def test_recovering_ubsan_exit_zero_cannot_pass(monkeypatch, mixed):
    monkeypatch.setattr(cpp_probe_native, "validate_bodies", lambda _request: True)
    monkeypatch.setattr(
        cpp_probe_native, "_compiler", lambda executable: (executable, "test")
    )
    monkeypatch.setattr(cpp_probe_native.os, "chown", lambda *_args: None, raising=False)
    compilations = []

    class Engine:
        def __init__(self, **_kwargs):
            self.runs = 0

        def _run_process(self, command, **_kwargs):
            if "-o" in command:
                compilations.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")
            self.runs += 1
            # A compiler may recover from undefined behaviour and still exit zero.
            diagnostic = (
                ""
                if mixed and self.runs == 1
                else "probe.cpp:1: runtime error: signed integer overflow"
            )
            differences = 1 if mixed and self.runs == 1 else 0
            return subprocess.CompletedProcess(
                command, 0, f"tested 1 differences {differences}\n", diagnostic
            )

    monkeypatch.setattr(cpp_probe_native, "BenchmarkEngine", Engine)
    result = cpp_probe_native.run_probe(
        request(original="a[0]=0.0f;", proposed="a[0]=1.0f;")
    )
    assert result["status"] == "memory_error"
    assert not all("differences" in row for row in result["reports"])
    assert all("-fno-sanitize-recover=all" in command for command in compilations)


@pytest.mark.parametrize(
    "text,expected", [("*a++;", False), ("(*a)++;", True), ("a[0]++;", True)]
)
def test_only_direct_unary_update_of_array_memory_is_observable(
    monkeypatch, text, expected
):
    # Pure AST-shaped regression: no native parsing/execution occurs on the host.
    class Node:
        def __init__(self, kind, start, end, tokens, children=()):
            self.kind = SimpleNamespace(name=kind)
            self.spelling = ""
            self.extent = SimpleNamespace(
                start=SimpleNamespace(offset=start), end=SimpleNamespace(offset=end)
            )
            self.tokens = tokens
            self.children = children

        def get_tokens(self):
            return iter(
                SimpleNamespace(
                    spelling=word,
                    extent=SimpleNamespace(
                        start=SimpleNamespace(offset=offset),
                        end=SimpleNamespace(offset=offset + len(word)),
                    ),
                )
                for word, offset in self.tokens
            )

        def get_children(self):
            return iter(self.children)

        def walk_preorder(self):
            yield self
            for child in self.children:
                yield from child.walk_preorder()

    if text == "*a++;":
        reference = Node("DECL_REF_EXPR", 1, 2, [("a", 1)])
        update = Node("UNARY_OPERATOR", 1, 4, [("a", 1), ("++", 2)], [reference])
        root = Node("UNARY_OPERATOR", 0, 4, [("*", 0), ("a", 1), ("++", 2)], [update])
    elif text == "(*a)++;":
        child = Node("PAREN_EXPR", 0, 4, [("(", 0), ("*", 1), ("a", 2), (")", 3)])
        root = Node(
            "UNARY_OPERATOR",
            0,
            6,
            [("(", 0), ("*", 1), ("a", 2), (")", 3), ("++", 4)],
            [child],
        )
    else:
        child = Node("ARRAY_SUBSCRIPT_EXPR", 0, 4, [("a", 0), ("[", 1), ("0", 2), ("]", 3)])
        root = Node(
            "UNARY_OPERATOR",
            0,
            6,
            [("a", 0), ("[", 1), ("0", 2), ("]", 3), ("++", 4)],
            [child],
        )
    monkeypatch.setattr(
        cpp_probe_native, "function_contract", lambda _source: (None, root, None)
    )
    assert cpp_probe_native.observable_writes(text) is expected


@pytest.mark.parametrize(
    "extra",
    [
        {"claim": ""},
        {"original": "#include <cstdio>\n"},
        {"proposed": 'asm("int3");'},
        {"inputs": [{"n": 80, "a": ["0"] * 40}]},
        {"inputs": [{"n": 40, "a": "-0.0"}]},
        {"inputs": [{"n": 3, "a": "0"}]},
        {"inputs": [{"n": 40, "other": "0"}]},
    ],
)
def test_invalid_or_unsafe_requests_rejected(extra):
    with pytest.raises(ValueError):
        validate_request(request(**extra))
