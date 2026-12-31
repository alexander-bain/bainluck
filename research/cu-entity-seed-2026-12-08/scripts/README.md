Run from a work directory with `raw/`, `out/` and `logs/` beside `scripts/` (the scripts use
`~/.bainluck/cu-entity-seed-2026-12-08`). Order: `api_fetch.py browse` → `extract.py` →
`resolve.py` (loops; `--choose-only` re-decides from cache) → `finalize.sh ROUND SEED` (facts,
outputs, the check's draw and fresh page reads) → graders fill `verdicts_{1,2,3}.csv` from the
blind sheets with `grader_prompt.md` → `grade.py merge` → `namesakes.py`, `make_examples.py`,
`make_timing.py`, `make_report.py`. Python standard library only; every Wikidata response is
cached by request hash under `raw/wikidata/`, so a re-run makes no repeat requests.
