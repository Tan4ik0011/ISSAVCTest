import sqlite3

import pytest

from eval.tsvc151.candidate_novelty import CandidateRegistry, lexical_fingerprint

SOURCE = "void f(float* a,int n){for(int i=0;i<n;++i){a[i]=a[i]+1.0f;}}"


def registry(tmp_path, **kwargs):
    return CandidateRegistry(
        tmp_path / "novelty.sqlite3",
        case_id="s231",
        source=SOURCE,
        numerical_contract=kwargs.get("contract", {"mode": "strict"}),
    )


def test_comments_and_whitespace_deduplicate_but_preserve_token_boundaries():
    assert lexical_fingerprint(SOURCE) == lexical_fingerprint(
        SOURCE.replace("a[i]=", "a [ i ] /* hello */ = ").replace(";", ";\n")
    )
    assert lexical_fingerprint("void f(){int a=0; a++;}") != lexical_fingerprint(
        "void f(){int a=0; a + +1;}"
    )


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ('void f(){auto x="a b";}', 'void f(){auto x="ab";}'),
        ('void f(){auto x="/* hi */";}', 'void f(){auto x="";}'),
        ("void f(){char x=' ';}", "void f(){char x='x';}"),
        ('void f(){auto x=R"(// a b)";}', 'void f(){auto x=R"(// ab)";}'),
        ("void f(){float x=0.0f;}", "void f(){float x=-0.0f;}"),
        ("void f(){float x=(a+b)+c;}", "void f(){float x=a+(b+c);}"),
        ("void f(){float x=a+b;}", "void f(){float x=b+a;}"),
        ("#define F(x) (x)\nvoid f(){}", "#define F (x) (x)\nvoid f(){}"),
        ("#pragma omp simd\nvoid f(){}", "void f(){}"),
        ("#define X a\\\n+b\nvoid f(){}", "#define X a\n+b\nvoid f(){}"),
    ],
)
def test_never_normalizes_literals_arithmetic_or_preprocessor_semantics(left, right):
    assert lexical_fingerprint(left) != lexical_fingerprint(right)


def test_directive_location_does_not_depend_on_blank_lines_or_comments_outside():
    left = "#include <cstddef>\nvoid f(){int a=0;}"
    right = "\n\n#include <cstddef>\nvoid f() { /*x*/ int a = 0; }"
    assert lexical_fingerprint(left) == lexical_fingerprint(right)


@pytest.mark.parametrize("macro", ["__LINE__", "__FILE__", "__builtin_LINE()"])
def test_location_sensitive_macros_keep_exact_source_identity(macro):
    source = f"int f(){{return {macro};}}"
    assert lexical_fingerprint(source) != lexical_fingerprint("\n" + source)
    assert lexical_fingerprint(source) == lexical_fingerprint(source)


def test_macro_alias_and_token_pasting_keep_source_locations():
    for source in (
        "#define LOCATION __LINE__\nint f(){return LOCATION;}",
        "#define JOIN(a,b) a##b\nint f(){return JOIN(__LI,NE__);}",
    ):
        assert lexical_fingerprint(source) != lexical_fingerprint("\n" + source)


def test_original_and_repeated_failed_candidate_are_persistently_rejected(tmp_path):
    book = registry(tmp_path)
    assert book.reserve(SOURCE, attempt_id="a", origin="model/a")["status"] == "unchanged"
    changed = SOURCE.replace("1.0f", "2.0f")
    first = book.reserve(changed, attempt_id="b", origin="model/b")
    assert first["status"] == "new"
    book.record_outcome(first["record_id"], {"compiled": False, "error": "bad example"})
    reopened = registry(tmp_path)
    duplicate = reopened.reserve(
        changed.replace("=", " = "), attempt_id="c", origin="model/c"
    )
    assert duplicate["status"] == "duplicate"
    assert duplicate["duplicate_of"] == "model/b"
    assert duplicate["record_id"] == first["record_id"]
    assert duplicate["previous_outcome"] == {"compiled": False, "error": "bad example"}
    with pytest.raises(ValueError, match="already reserved"):
        reopened.reserve(changed, attempt_id="c", origin="model/c")
    with pytest.raises(ValueError, match="Existing outcome"):
        reopened.record_outcome(first["record_id"], {"compiled": True})


def test_unchanged_candidate_returns_reference_outcome_when_available(tmp_path):
    book = registry(tmp_path)
    reference = book.reserve(SOURCE, attempt_id="first", origin="model/first")
    assert reference["previous_outcome"] is None
    book.record_outcome(reference["record_id"], {"compiled": True})
    again = book.reserve(SOURCE, attempt_id="again", origin="model/again")
    assert again["status"] == "unchanged"
    assert again["previous_outcome"] == {"compiled": True}


def test_imported_history_prevents_rechecking_without_fabricating_attempts(tmp_path):
    book = registry(tmp_path)
    changed = SOURCE.replace("1.0f", "3.0f")
    book.import_history(changed, origin="verified/old-candidate.cpp")
    result = book.reserve(changed, attempt_id="newcall", origin="model/new")
    assert result["status"] == "duplicate"
    assert result["duplicate_of"] == "verified/old-candidate.cpp"
    with sqlite3.connect(book.path) as db:
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1


def test_case_source_and_contract_binding_cannot_be_reset(tmp_path):
    book = registry(tmp_path)
    for case, source, contract in (
        ("s999", SOURCE, {"mode": "strict"}),
        ("s231", SOURCE + "\n", {"mode": "strict"}),
        ("s231", SOURCE, {"mode": "tolerance"}),
    ):
        with pytest.raises(ValueError, match="differs"):
            CandidateRegistry(
                book.path, case_id=case, source=source, numerical_contract=contract
            )


def test_scope_and_renaming_are_not_claimed_equivalent(tmp_path):
    book = registry(tmp_path)
    braces = SOURCE.replace("a[i]=a[i]+1.0f;", "{ a[i]=a[i]+1.0f; }")
    assert book.reserve(braces, attempt_id="scope", origin="model/scope")["status"] == "new"
    renamed = (
        SOURCE.replace("int i=", "int j=")
        .replace("i<n", "j<n")
        .replace("++i", "++j")
        .replace("[i]", "[j]")
    )
    assert (
        book.reserve(renamed, attempt_id="rename", origin="model/rename")["status"] == "new"
    )


def test_malformed_lexical_fragments_are_not_dropped():
    assert lexical_fingerprint('void f(){"unterminated') != lexical_fingerprint(
        "void f(){}"
    )


def test_lexer_failure_persists_indeterminate_reservation(tmp_path, monkeypatch):
    book = registry(tmp_path)

    def fail(_source):
        raise RuntimeError("lexer unavailable")

    monkeypatch.setattr("eval.tsvc151.candidate_novelty.lexical_fingerprint", fail)
    result = book.reserve(SOURCE, attempt_id="one", origin="model/one")
    assert result["status"] == "indeterminate"
    with pytest.raises(ValueError, match="already reserved"):
        book.reserve(SOURCE, attempt_id="one", origin="model/one")
