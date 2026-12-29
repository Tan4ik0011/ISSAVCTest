"""compile_commands.json parser.

Parses the JSON compilation database format used by CMake, Clang, and
other build systems.  Provides helpers to extract source files and
include paths for analysis.

Format reference: https://clang.llvm.org/docs/JSONCompilationDatabase.html
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class CompileEntry:
    """One entry in a compilation database."""

    file: str
    directory: str
    command: str = ""
    arguments: list[str] = field(default_factory=list)
    output: str = ""


def load_compile_commands(path: str | Path) -> list[CompileEntry]:
    """Load a compile_commands.json file and return structured entries.

    Args:
        path: path to compile_commands.json or a directory containing it.

    Returns:
        List of CompileEntry objects.  Empty if the file cannot be read.

    The parser handles both ``command`` (string) and ``arguments`` (list)
    formats.
    """
    p = Path(path)
    if p.is_dir():
        p = p / "compile_commands.json"
    if not p.exists():
        return []

    try:
        raw: list[dict[str, Any]] = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    entries: list[CompileEntry] = []
    for item in raw:
        if not isinstance(item, dict) or "file" not in item:
            continue
        cmd = item.get("command", "")
        args_raw = item.get("arguments", [])
        directory = item.get("directory", str(p.parent))
        output = item.get("output", "")

        # arguments may be a list
        args: list[str] = []
        if isinstance(args_raw, list):
            args = [str(a) for a in args_raw]
        elif isinstance(cmd, str):
            args = _split_command(cmd)

        entries.append(CompileEntry(
            file=str(item["file"]),
            directory=directory,
            command=str(cmd),
            arguments=args,
            output=str(output),
        ))

    return entries


def find_includes(entries: list[CompileEntry]) -> list[str]:
    """Collect unique ``-I`` include paths from compile entries.

    Returns absolute, deduplicated, existing paths sorted alphabetically.
    """
    includes: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        args = entry.arguments or _split_command(entry.command)
        it = iter(args)
        for arg in it:
            if arg in ("-I", "-isystem"):
                try:
                    val = next(it)
                except StopIteration:
                    continue
                resolved = _resolve_include(val, entry.directory)
                if resolved and resolved not in seen:
                    seen.add(resolved)
                    includes.append(resolved)
            elif arg.startswith("-I") and len(arg) > 2:
                resolved = _resolve_include(arg[2:], entry.directory)
                if resolved and resolved not in seen:
                    seen.add(resolved)
                    includes.append(resolved)
    return sorted(includes)


def find_source_files(entries: list[CompileEntry]) -> list[Path]:
    """Collect unique source file paths from compile entries.

    Returns sorted, deduplicated paths that exist on disk.
    """
    seen: set[str] = set()
    files: list[Path] = []
    for entry in entries:
        p = Path(entry.file)
        if not p.is_absolute():
            p = Path(entry.directory) / p
        resolved = p.resolve()
        if resolved.exists() and resolved.suffix in _CXX_EXTENSIONS:
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                files.append(resolved)
    return sorted(files)


def _resolve_include(val: str, cwd: str) -> str | None:
    """Resolve an include path relative to *cwd* and check existence."""
    p = Path(val)
    if not p.is_absolute():
        p = Path(cwd) / p
    resolved = p.resolve()
    return str(resolved) if resolved.is_dir() else None


def _split_command(cmd: str) -> list[str]:
    """Split a shell command string into argument tokens.

    Handles double-quoted and single-quoted strings.
    """
    tokens: list[str] = []
    current: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if quote is not None:
            if ch == quote:
                quote = None
            elif ch == "\\" and i + 1 < len(cmd):
                current.append(cmd[i + 1])
                i += 1
            else:
                current.append(ch)
        elif ch in ('"', "'"):
            quote = ch
        elif ch in (" ", "\t"):
            if current:
                tokens.append("".join(current))
                current = []
        else:
            current.append(ch)
        i += 1
    if current:
        tokens.append("".join(current))
    return tokens


_CXX_EXTENSIONS = {".cpp", ".cc", ".cxx", ".c++", ".C", ".c"}
