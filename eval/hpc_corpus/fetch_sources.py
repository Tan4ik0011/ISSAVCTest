"""Fetch the commit-pinned upstream snapshots used by the v3 HPC corpus.

The experiment itself is offline: build_hpc_corpus.py consumes only the files
and SHA-256 manifest produced by this explicitly network-dependent command.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESTINATION = ROOT / "eval/hpc_corpus/sources"
PROJECTS = {
    "LULESH": {
        "repository": "https://github.com/LLNL/LULESH",
        "commit": "3e01c40b3281aadb7f996525cdd4a3354f6d3801",
        "license": "BSD-3-Clause with additional LLNL/DOE notices in lulesh.cc",
        "files": ["lulesh.cc"],
    },
    "miniFE": {
        "repository": "https://github.com/Mantevo/miniFE",
        "commit": "c79e0f7f7afdd6c8191936efce7a668316159cc3",
        "license": (
            "LGPL-2.1-or-later notice in Vector_functions.hpp; LICENSE is LGPL-3.0 text"
        ),
        "files": ["ref/src/Vector_functions.hpp", "LICENSE"],
    },
    "NPB-CPP": {
        "repository": "https://github.com/GMAP/NPB-CPP",
        "commit": "5bc1e2c4aca09f4ebae370b80f8f335a76e162ef",
        "license": "MIT; see LICENSE.md and source notices",
        "files": [
            "NPB-SER/CG/cg.cpp",
            "NPB-SER/MG/mg.cpp",
            "NPB-SER/BT/bt.cpp",
            "LICENSE.md",
        ],
    },
    "TSVC_2": {
        "repository": "https://github.com/UoB-HPC/TSVC_2",
        "commit": "badf9adb2974867ac0937718d85a44dec6dec95a",
        "license": "BSD-3-Clause-like Polaris/UIUC license in license.txt",
        "files": ["src/tsvc.c", "license.txt"],
    },
    "HeCBench": {
        "repository": "https://github.com/zjin-lcf/HeCBench",
        "commit": "15fdcde284b70fa965eec1eb587a34e881267a8c",
        "license": "BSD-3-Clause; pointwise/resize sources retain their own notices",
        "files": [
            "src/cross-omp/main.cpp",
            "src/resize-omp/main.cpp",
            "src/resize-omp/LICENSE",
            "LICENSE",
        ],
    },
}


LICENSE_OVERRIDES = {
    ("HeCBench", "src/resize-omp/main.cpp"): "Apache-2.0 (resize-omp directory LICENSE)",
    ("HeCBench", "src/resize-omp/LICENSE"): "Apache-2.0",
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "ISAC-HPC-corpus/3"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Rehash existing snapshots and rebuild the manifest without network access.",
    )
    arguments = parser.parse_args()
    records = []
    for project, metadata in PROJECTS.items():
        commit = metadata["commit"]
        repository = metadata["repository"]
        for upstream_path in metadata["files"]:
            url = f"{repository}/raw/{commit}/{upstream_path}"
            relative = Path(project) / commit / upstream_path
            destination = DESTINATION / relative
            if arguments.offline:
                payload = destination.read_bytes()
            else:
                payload = fetch(url)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)
            records.append(
                {
                    "project": project,
                    "repository": repository,
                    "commit": commit,
                    "upstream_path": upstream_path,
                    "raw_url": url,
                    "path": relative.as_posix(),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "bytes": len(payload),
                    "license": LICENSE_OVERRIDES.get(
                        (project, upstream_path), metadata["license"]
                    ),
                }
            )
    manifest = {
        "version": "isac-hpc-source-snapshots-v5",
        "files": records,
    }
    (DESTINATION / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"snapshots": len(records), "destination": str(DESTINATION)}))


if __name__ == "__main__":
    main()
