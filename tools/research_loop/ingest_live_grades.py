"""Accept a completed E export only through the offline assignment verifier.

An unbound collection of answers cannot establish first offer, grading time,
exact presentation or grader identity. There is no network import here.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--batch", type=int, choices=range(1, 6), required=True)
    parser.add_argument("--grades", type=Path, required=True)
    args = parser.parse_args(argv)
    from .cli import main as evaluate

    return evaluate(
        [
            "evaluate",
            "--out-dir",
            str(args.out_dir),
            "--batch",
            str(args.batch),
            "--grades",
            str(args.grades),
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
