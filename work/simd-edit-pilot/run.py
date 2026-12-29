"""Build two source variants in a private directory of the ISAC runner."""

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "simd-pilot"
DOCKER = ["docker", "compose", "exec", "-T", "--user", "10002:10002", "benchmark-runner"]


def command(args, **options):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, **options).stdout


def main():
    remote = command([*DOCKER, "mktemp", "-d", "/tmp/isac-edit.XXXXXX"]).decode().strip()
    command(
        [*DOCKER, "tar", "-xzf", "-", "-C", remote],
        input=(PREVIOUS / "input.tar.gz").read_bytes(),
    )
    command(
        [*DOCKER, "sh", "-c", 'cat > "$1/check.cpp"', "_", remote],
        input=(HERE / "check.cpp").read_bytes(),
    )
    log = command([*DOCKER, "sh", "-s", remote], input=(HERE / "build.sh").read_bytes())
    (HERE / "log.txt").write_bytes(log)
    files = [
        "baseline.ll",
        "edited.ll",
        "baseline.asm",
        "edited.asm",
        "diff.txt",
        "baseline.remarks",
        "edited.remarks",
    ]
    archive = command([*DOCKER, "tar", "-czf", "-", "-C", remote, *files])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for name in files:
            (HERE / name).write_bytes(tar.extractfile(name).read())
    for variant in ("baseline", "edited"):
        observations = json.loads(
            command([sys.executable, str(PREVIOUS / "map.py"), str(HERE / f"{variant}.ll")])
        )
        result = next(
            value for name, value in observations.items() if "16AbsDifferenceSumE" in name
        )
        (HERE / f"{variant}.json").write_text(json.dumps(result, indent=2))
        print(variant, result["counts"])
    print(log.decode())


if __name__ == "__main__":
    main()
