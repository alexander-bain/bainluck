#!/usr/bin/env python3
"""Offline, secret-free verifier CLI for sealed research trial manifests (#16355 Slice 2).

Requires ZERO database access and ZERO local laptop secret keys.
Exits non-zero on any malformed JSON, tampered item/digest, missing forecast,
or post-offer timestamp violation:
  0 = PASS
  2 = malformed JSON / missing required field / invalid timestamp
  3 = SHA-256 digest mismatch
  4 = item coverage or key alignment error
  5 = pre-offer temporal ordering violation or disallowed historical backfill

Examples:
    python3 scripts/evals/verify_trial_manifest.py --input exported.json
    python3 scripts/evals/verify_trial_manifest.py --input exported.json --require-live
    python3 scripts/evals/verify_trial_manifest.py --input pre_offer.json --print-digest
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.utils.trial_manifest_contract import (  # noqa: E402
    ManifestValidationError,
    validate_sealed_items,
)
from app.utils.trial_manifest_verifier import (  # noqa: E402
    EXIT_COVERAGE_ERROR,
    EXIT_MALFORMED,
    compute_portable_bundle_sha256,
    verify_manifest_json_text,
)


def _read_text(path_arg: str) -> str:
    if path_arg == "-":
        return sys.stdin.read()
    return Path(path_arg).read_text(encoding="utf-8")


def _load_expected_keys(path_arg: str) -> list[str]:
    raw = Path(path_arg).read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if raw.startswith("["):
        data = json.loads(raw)
        if not isinstance(data, list) or any(
            not isinstance(x, str) or not x.strip() for x in data
        ):
            raise ValueError("--expected-keys JSON must be a list of non-empty strings")
        return [x.strip() for x in data]
    return [line.strip() for line in raw.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline read-only verifier for sealed research trial manifests (#16355)."
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to manifest JSON bundle, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--expected-keys",
        default=None,
        help="Optional path to JSON array or newline-delimited expected item keys.",
    )
    parser.add_argument(
        "--require-live",
        action="store_true",
        help="Fail with exit 5 if is_historical_backfill is true.",
    )
    parser.add_argument(
        "--print-digest",
        action="store_true",
        help="Compute canonical SHA-256 for a portable pre-offer bundle (trial_key, sealed_at, items) without printing items.",
    )
    args = parser.parse_args(argv)

    try:
        raw_text = _read_text(args.input)
    except OSError as exc:
        print(json.dumps({"ok": False, "exit_code": EXIT_MALFORMED, "errors": [str(exc)]}))
        return EXIT_MALFORMED

    if args.print_digest:
        try:
            doc = json.loads(raw_text)
            if not isinstance(doc, dict):
                raise ValueError("Bundle root must be a JSON object.")
            items = doc.get("items")
            if not isinstance(items, dict) or not items:
                raise ManifestValidationError("Portable bundle must contain a non-empty 'items' mapping.")
            count = doc.get("item_count", len(items))
            if type(count) is not int or count < 1:
                raise ManifestValidationError("item_count must be an integer >= 1.")
            validate_sealed_items(count, {"items": items})
            if "sealed_at" in doc and doc["sealed_at"] is not None:
                sealed_at = doc["sealed_at"]
            else:
                sealed_at = doc.get("frozen_at")
            trial_key = doc.get("trial_key")
            if not isinstance(trial_key, str) or not trial_key.strip():
                raise ValueError("Missing or invalid trial_key.")
            if not isinstance(sealed_at, str) or not sealed_at.strip():
                raise ValueError("Missing or invalid sealed_at timestamp.")
            digest = compute_portable_bundle_sha256(
                trial_key=trial_key,
                sealed_at=sealed_at,
                items=items,
            )
        except ManifestValidationError as exc:
            print(json.dumps({"ok": False, "exit_code": EXIT_COVERAGE_ERROR, "errors": [str(exc)]}))
            return EXIT_COVERAGE_ERROR
        except ValueError as err:
            print(json.dumps({"ok": False, "exit_code": EXIT_MALFORMED, "errors": [str(err)]}))
            return EXIT_MALFORMED
        print(json.dumps({"trial_key": trial_key, "manifest_sha256": digest, "item_count": count}, sort_keys=True))
        return 0

    expected_keys = None
    if args.expected_keys is not None:
        try:
            expected_keys = _load_expected_keys(args.expected_keys)
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "exit_code": EXIT_MALFORMED, "errors": [str(exc)]}))
            return EXIT_MALFORMED

    report = verify_manifest_json_text(
        raw_text,
        expected_item_keys=expected_keys,
        require_live_provenance=bool(args.require_live),
    )
    out = report.to_dict()
    if report.format == "joined_benchmark_audit" and report.ok:
        # Aggregate counts only on stdout — never emit per-item forecasts or grader IDs.
        parsed = json.loads(raw_text)
        out["provenance_mode"] = parsed.get("provenance_mode")
        out["blind_credit_eligible"] = parsed.get("blind_credit_eligible")
        out["complete"] = parsed.get("complete")
        out["counts"] = dict(parsed.get("counts") or {})
    print(json.dumps(out, sort_keys=True, indent=2))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
