"""Tests for compile_commands.json parser and CLI CI utilities."""

from __future__ import annotations

import json
from pathlib import Path

from Backend.compile_commands import (
    CompileEntry,
    _split_command,
    find_includes,
    find_source_files,
    load_compile_commands,
)
from Backend.main import _filter_by_ext


# ── _split_command ───────────────────────────────────────────────────────


def test_split_command_simple() -> None:
    tokens = _split_command("g++ -O2 -c file.cpp")
    assert tokens == ["g++", "-O2", "-c", "file.cpp"]


def test_split_command_quoted() -> None:
    tokens = _split_command('g++ -I"path with spaces" -c file.cpp')
    assert tokens == ["g++", "-Ipath with spaces", "-c", "file.cpp"]


def test_split_command_single_quoted() -> None:
    tokens = _split_command("g++ '-I/opt/include' -c main.cpp")
    assert tokens == ["g++", "-I/opt/include", "-c", "main.cpp"]


def test_split_command_empty() -> None:
    assert _split_command("") == []
    assert _split_command("   ") == []


# ── load_compile_commands ────────────────────────────────────────────────


def test_load_compile_commands_missing(tmp_path: Path) -> None:
    assert load_compile_commands(tmp_path / "does_not_exist.json") == []


def test_load_compile_commands_not_json(tmp_path: Path) -> None:
    f = tmp_path / "compile_commands.json"
    f.write_text("not json", encoding="utf-8")
    assert load_compile_commands(f) == []


def test_load_compile_commands_directory(tmp_path: Path) -> None:
    """Loading a directory should look for compile_commands.json inside."""
    assert load_compile_commands(tmp_path) == []


def test_load_compile_commands_valid(tmp_path: Path) -> None:
    cc = tmp_path / "compile_commands.json"
    cc.write_text(
        json.dumps([
            {
                "file": "src/main.cpp",
                "directory": str(tmp_path),
                "command": "g++ -O2 -c src/main.cpp",
            },
            {
                "file": "src/helper.c",
                "directory": str(tmp_path),
                "arguments": ["g++", "-O2", "-I/opt/include", "-c", "src/helper.c"],
            },
        ]),
        encoding="utf-8",
    )
    entries = load_compile_commands(cc)
    assert len(entries) == 2
    assert entries[0].file == "src/main.cpp"
    assert entries[0].command == "g++ -O2 -c src/main.cpp"
    assert entries[1].file == "src/helper.c"
    assert entries[1].arguments == ["g++", "-O2", "-I/opt/include", "-c", "src/helper.c"]


# ── find_includes ────────────────────────────────────────────────────────


def test_find_includes_from_arguments(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    entries = [
        _make_entry(tmp_path, args=["-I", str(sub)]),
    ]
    includes = find_includes(entries)
    assert str(sub.resolve()) in includes


def test_find_includes_with_isystem(tmp_path: Path) -> None:
    sub = tmp_path / "sys_inc"
    sub.mkdir()
    entries = [
        _make_entry(tmp_path, args=["-isystem", str(sub)]),
    ]
    includes = find_includes(entries)
    assert str(sub.resolve()) in includes


def test_find_includes_deduplicates(tmp_path: Path) -> None:
    sub = tmp_path / "inc"
    sub.mkdir()
    entries = [
        _make_entry(tmp_path, args=["-I", str(sub)]),
        _make_entry(tmp_path, args=["-I", str(sub)]),
    ]
    includes = find_includes(entries)
    assert len(includes) == 1


def test_find_includes_skips_nonexistent(tmp_path: Path) -> None:
    entries = [
        _make_entry(tmp_path, args=["-I", str(tmp_path / "nope")]),
    ]
    includes = find_includes(entries)
    assert includes == []


# ── find_source_files ────────────────────────────────────────────────────


def test_find_source_files(tmp_path: Path) -> None:
    src = tmp_path / "main.cpp"
    src.write_text("int main() {}", encoding="utf-8")
    hdr = tmp_path / "header.h"
    hdr.write_text("", encoding="utf-8")
    entries = [
        _make_entry(tmp_path, file=str(src)),
        _make_entry(tmp_path, file=str(hdr)),  # .h should be excluded
    ]
    files = find_source_files(entries)
    assert len(files) == 1
    assert str(files[0]).endswith("main.cpp")


# ── _filter_by_ext ───────────────────────────────────────────────────────


def test_filter_by_ext() -> None:
    files = [
        Path("a.cpp"),
        Path("b.h"),
        Path("c.cc"),
        Path("d.cxx"),
        Path("e.c"),
    ]
    filtered = _filter_by_ext(files, [".cpp", ".cc", ".cxx"])
    assert filtered == [Path("a.cpp"), Path("c.cc"), Path("d.cxx")]


def test_filter_by_ext_empty() -> None:
    assert _filter_by_ext([], [".cpp"]) == []


# ── helpers ──────────────────────────────────────────────────────────────


def _make_entry(
    tmp_path: Path,
    *,
    file: str | None = None,
    args: list[str] | None = None,
) -> CompileEntry:
    return CompileEntry(
        file=file or str(tmp_path / "dummy.cpp"),
        directory=str(tmp_path),
        arguments=args or [],
    )
