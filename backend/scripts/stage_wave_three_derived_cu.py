"""Stage the verified Wave 3 practice batch locally, without an inbox connection.

Use --output /private/directory/wave3.json to create a new owner-only file.
Without --output the entire run is in memory. No grades or live settings change.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.inspect_staged_draft_diversity import INVALID, checked_batch, table


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        batch, report = checked_batch()
    except INVALID:
        parser.exit(2, '{"error":"invalid_practice_set"}\n')
    if args.output:
        try:
            if args.output.suffix.lower() != ".json":
                raise ValueError("expected_json")
            data = json.dumps(batch, allow_nan=False, ensure_ascii=False).encode()
            with open(args.output, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as dest:
                dest.write(data)
        except (OSError, ValueError):
            parser.exit(2, '{"error":"private_output_unavailable"}\n')
    print(table(report))


if __name__ == "__main__":
    main()
