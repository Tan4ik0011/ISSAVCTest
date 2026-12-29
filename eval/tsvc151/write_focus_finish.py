"""Use the unspent third request of the already allocated write-focus trial."""

import argparse
from pathlib import Path

from Backend.tsvc_context import ROOT
from eval.tsvc151 import node_repair_pilot_v2 as feedback
from eval.tsvc151 import write_focus_pilot as focus

PARENT = ROOT / "work/write-focus-s124-20261113/model-run"
_HASHES = feedback.hashes


def hashes():
    paths = [Path(__file__).resolve(), PARENT / "protocol.json", PARENT / "terminal.json"]
    return {
        **_HASHES(),
        **{p.relative_to(ROOT).as_posix(): feedback.pilot.base.file_sha(p) for p in paths},
    }


def configure():
    state = feedback.pilot.base.read(PARENT / "state.json")
    feedback.pilot.base.old.terminal_receipt(PARENT, verify=True)
    assert state["status"] == "finished" and state["model_calls"] == 2
    assert state["tokens"] == 13874
    original = feedback.pilot.base.read(PARENT / "protocol.json")
    feedback.CAPS = dict(focus.CAPS)
    feedback.ALLOWANCE = {
        **focus.ALLOWANCE,
        "calls": original["calls"] - state["model_calls"],
        "tokens": original["tokens"] - state["tokens"],
        "seconds": original["seconds"] - state["seconds"],
        **{
            k: original[k] - state["counters"][k]
            for k in ("compilation_requests", "experiments", "candidates", "lookups")
        },
    }
    feedback.PARENT, feedback.hashes = PARENT, hashes
    feedback.SYSTEM += (
        "\nContinuation uses only the unspent third call and remaining tokens "
        "of the same trial. SOURCE remains the immutable oracle, "
        "including its loop semantics.\n"
    )
    feedback.configure()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    configure()
    if args.prepare:
        feedback.prepare(args.output)
    if args.run:
        print(feedback.pilot.run(args.output))
