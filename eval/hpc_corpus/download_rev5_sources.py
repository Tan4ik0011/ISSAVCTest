"""Download and unpack the commit-pinned rev5 snapshots without reviewing loops."""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

from eval.expression_study.select_rev5_transfer import PROJECTS

ROOT = Path(__file__).resolve().parents[2]


def _safe_members(archive: tarfile.TarFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.getmembers():
        relative = PurePosixPath(member.name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Unsafe archive member: {member.name}")
        target = (destination / Path(*relative.parts)).resolve()
        if target != root and root not in target.parents:
            raise ValueError(f"Archive member escapes destination: {member.name}")
        if member.issym() or member.islnk():
            link = PurePosixPath(member.linkname)
            if link.is_absolute() or ".." in link.parts:
                raise ValueError(f"Unsafe archive link: {member.linkname}")


def fetch(project: str, metadata: dict, sources: Path, archives: Path) -> dict:
    commit = metadata["commit"]
    destination = sources / project / commit
    archive_path = archives / f"{project}-{commit}.tar.gz"
    url = f"{metadata['repository']}/archive/{commit}.tar.gz"
    if not archive_path.is_file():
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "ISAC-rev5-freeze"})
        with urllib.request.urlopen(request, timeout=180) as response:
            payload = response.read()
        archive_path.write_bytes(payload)
    archive_sha256 = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if not destination.is_dir():
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.parent / f".{commit}.unpacking"
        temporary.mkdir()
        with tarfile.open(archive_path, "r:gz") as archive:
            _safe_members(archive, temporary)
            archive.extractall(temporary)
        roots = [path for path in temporary.iterdir() if path.is_dir()]
        if len(roots) != 1:
            raise RuntimeError(f"Unexpected archive layout for {project}: {roots}")
        roots[0].rename(destination)
        temporary.rmdir()
    return {
        "project": project,
        **metadata,
        "archive_url": url,
        "archive_sha256": archive_sha256,
        "archive_bytes": archive_path.stat().st_size,
        "snapshot": destination.relative_to(ROOT).as_posix(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources", type=Path, default=ROOT / "eval/hpc_corpus/sources_rev5"
    )
    arguments = parser.parse_args()
    sources = arguments.sources.resolve()
    archives = ROOT / "work/rev5/downloads"
    records = []
    errors = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {
            project: executor.submit(fetch, project, metadata, sources, archives)
            for project, metadata in PROJECTS.items()
        }
        for project, future in futures.items():
            try:
                records.append(future.result())
            except Exception as error:  # Keep all successful pinned snapshots auditable.
                metadata = PROJECTS[project]
                unavailable = sources / project / metadata["commit"]
                unavailable.mkdir(parents=True, exist_ok=True)
                failure = {
                    "project": project,
                    **metadata,
                    "archive_url": (
                        f"{metadata['repository']}/archive/{metadata['commit']}.tar.gz"
                    ),
                    "error": repr(error),
                    "source_substituted": False,
                }
                errors.append(failure)
                serialized = json.dumps(
                    failure, ensure_ascii=False, indent=2, sort_keys=True
                )
                (unavailable / "SOURCE_UNAVAILABLE.json").write_text(
                    serialized + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
    manifest = {
        "protocol": "isac-rev5-fresh-source-transfer-v1",
        "source_review_performed": False,
        "download_errors": errors,
        "snapshots": records,
    }
    sources.mkdir(parents=True, exist_ok=True)
    (sources / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"snapshots": records, "download_errors": errors}, indent=2))


if __name__ == "__main__":
    main()
