"""Compatibility entry point. All enrichment shares the gated CLI and ledger.

Use extract-semantics, then verify-combos. The legacy combined command cannot
establish the repeatability, split or shortlist boundaries and is unsupported.
"""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
