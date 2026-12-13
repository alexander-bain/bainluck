#!/usr/bin/env python3
"""Daily one-command growth read from allowlisted production endpoints (#14563).

Fetches `/api/admin/funnel-summary?days=30`, `/api/guess/admin/return-counts?days=365`,
and `/api/telemetry/anonymous-counts/summary?days=365` via `tools/admin/readonly_read.py`,
writes `growth-read.md` into `--out-dir` (default: `/Users/bain/bainluck-dev/exports/<PT-day>`),
and prints only the audit lines and output path.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
DEFAULT_EXPORTS_ROOT = Path("/Users/bain/bainluck-dev/exports")
READONLY_SCRIPT = Path(__file__).resolve().with_name("readonly_read.py")


def _pct(num: int, den: int) -> str:
    if den <= 0:
        return "0.0%"
    return f"{(num / den) * 100:.1f}%"


def _sum_doors(doors: list[dict[str, Any]], key: str) -> int:
    return sum(int((d.get("totals") or {}).get(key) or 0) for d in doors)


def render_growth_read(
    *,
    funnel: dict[str, Any],
    return_counts: dict[str, Any],
    anon_counts: dict[str, Any],
    report_day: str,
) -> str:
    doors = list(funnel.get("doors") or [])
    campaigns = list(funnel.get("campaigns") or [])

    arrived = _sum_doors(doors, "arrived")
    card1 = _sum_doors(doors, "first_card_answered")
    easy_fin = _sum_doors(doors, "easy_finished")
    all15 = _sum_doors(doors, "all_fifteen_finished")
    next_day = _sum_doors(doors, "opened_next_day")
    within_week = _sum_doors(doors, "opened_within_week")
    invite_sent = _sum_doors(doors, "invite_sent")

    invite_camp = next((c for c in campaigns if c.get("campaign") == "invite"), None)
    invite_arrived = int(((invite_camp or {}).get("totals") or {}).get("arrived") or 0)

    anon_by_event: dict[str, int] = {}
    for row in anon_counts.get("rows") or []:
        ev = str(row.get("event") or "")
        anon_by_event[ev] = anon_by_event.get(ev, 0) + int(row.get("count") or 0)
    first_open = anon_by_event.get("first_open", 0)
    first_run_finished = anon_by_event.get("first_run_finished", 0)
    crashed = anon_by_event.get("previous_session_crashed", 0)

    lines = [
        f"# Growth Read — {report_day}",
        "",
        (
            f"Window: **{funnel.get('start_day')} to {funnel.get('end_day')}** "
            f"({funnel.get('window_days')}-day funnel summary) and "
            f"**{return_counts.get('start_day')} to {return_counts.get('end_day')}** "
            f"({return_counts.get('days')}-day return counts & anonymous telemetry summary)."
        ),
        "",
        "## Headline Numbers (Full)",
        "",
        "| Metric | Count | Share of Arrived |",
        "|---|---:|---:|",
        f"| **Arrived** (all doors) | **{arrived}** | 100.0% |",
        f"| Answered first card (`first_card_answered`) | {card1} | {_pct(card1, arrived)} |",
        f"| Finished Easy (`easy_finished`) | {easy_fin} | {_pct(easy_fin, arrived)} |",
        f"| **Finished first game (`all_fifteen_finished`)** | **{all15}** | **{_pct(all15, arrived)}** |",
        f"| **Came back next day (`opened_next_day`)** | **{next_day}** | **{_pct(next_day, arrived)}** ({_pct(next_day, all15)} of finishers) |",
        f"| **Came back within 7 days (`opened_within_week`)** | **{within_week}** | **{_pct(within_week, arrived)}** ({_pct(within_week, all15)} of finishers) |",
        f"| **Sent a group / invite link (`invite_sent`)** | **{invite_sent}** | **{_pct(invite_sent, arrived)}** ({_pct(invite_sent, all15)} of finishers) |",
        f"| **Opened a group / invite link (`campaign=invite` arrived)** | **{invite_arrived}** | {_pct(invite_arrived, arrived)} of total arrivals |",
        "",
        "### Native App Anonymous Telemetry",
        f"- `first_open`: **{first_open}**",
        f"- `first_run_finished`: **{first_run_finished}** ({_pct(first_run_finished, first_open)} of `first_open`)",
        f"- `previous_session_crashed`: **{crashed}**",
        "",
        "## Split by How They Arrived",
        "",
        "### By Door",
        "| Door | Arrived | Card 1 | Easy Finished | All 15 Finished | Next Day | Within 7d | Invite Sent |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for d in doors:
        t = d.get("totals") or {}
        a = int(t.get("arrived") or 0)
        c1 = int(t.get("first_card_answered") or 0)
        ef = int(t.get("easy_finished") or 0)
        af = int(t.get("all_fifteen_finished") or 0)
        nd = int(t.get("opened_next_day") or 0)
        ww = int(t.get("opened_within_week") or 0)
        iv = int(t.get("invite_sent") or 0)
        lines.append(
            f"| **{d.get('door')}** | {a} | {c1} ({_pct(c1, a)}) | {ef} ({_pct(ef, a)}) | {af} ({_pct(af, a)}) | {nd} ({_pct(nd, a)}) | {ww} ({_pct(ww, a)}) | {iv} ({_pct(iv, a)}) |"
        )

    lines.extend(
        [
            "",
            "### By Campaign",
            "| Campaign | Arrived | Card 1 | Easy Finished | All 15 Finished | Next Day | Within 7d | Invite Sent |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for c in campaigns:
        t = c.get("totals") or {}
        a = int(t.get("arrived") or 0)
        c1 = int(t.get("first_card_answered") or 0)
        ef = int(t.get("easy_finished") or 0)
        af = int(t.get("all_fifteen_finished") or 0)
        nd = int(t.get("opened_next_day") or 0)
        ww = int(t.get("opened_within_week") or 0)
        iv = int(t.get("invite_sent") or 0)
        lines.append(
            f"| **{c.get('campaign')}** | {a} | {c1} ({_pct(c1, a)}) | {ef} ({_pct(ef, a)}) | {af} ({_pct(af, a)}) | {nd} ({_pct(nd, a)}) | {ww} ({_pct(ww, a)}) | {iv} ({_pct(iv, a)}) |"
        )

    ret_total = int(return_counts.get("total_count") or 0)
    lines.extend(
        [
            "",
            "## What Cannot Be Measured Yet",
            f"1. **Day-N cohort return counts (`guess_return_counts`)**: `/api/guess/admin/return-counts` returned `total_count={ret_total}` (`rows={len(return_counts.get('rows') or [])}`).",
            "2. **Unattributed group/Showdown link opens**: funnel counts `invite_sent` and `campaign=invite` arrivals, but cannot break out unattributed opens or Showdown-by-link opens separately.",
            "3. **Native iOS door split & Day-1 / Day-7 return**: `telemetry/anonymous-counts/summary` provides aggregate event totals only, with no arrival-door split or retention events.",
            "4. **Landing-to-Play tap drop-off**: the funnel tracks `arrived` and `first_card_answered`, with no separate Play-button press step in between.",
            "",
        ]
    )
    return "\n".join(lines)


def _run_readonly(lane: str, issue: str, path: str, out_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(READONLY_SCRIPT),
            "--lane",
            lane,
            "--issue",
            str(issue),
            path,
            "--out",
            str(out_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    if proc.stdout.strip():
        print(proc.stdout.strip())


def main() -> int:
    today_pt = datetime.now(PT).date().isoformat()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", default="Atlas")
    parser.add_argument("--issue", default="14563")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_EXPORTS_ROOT / today_pt)
    parser.add_argument(
        "--from-dir",
        type=Path,
        default=None,
        help="Optional directory with existing JSON exports (skips live reads).",
    )
    args = parser.parse_args()

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    src_dir = args.from_dir or out_dir

    funnel_path = src_dir / "admin-funnel-summary.json"
    return_path = src_dir / "guess-admin-return-counts.json"
    anon_path = src_dir / "telemetry-anonymous-counts-summary.json"

    if args.from_dir is None:
        _run_readonly(args.lane, args.issue, "/api/admin/funnel-summary?days=30", funnel_path)
        _run_readonly(args.lane, args.issue, "/api/guess/admin/return-counts?days=365", return_path)
        _run_readonly(
            args.lane,
            args.issue,
            "/api/telemetry/anonymous-counts/summary?days=365",
            anon_path,
        )

    funnel = json.loads(funnel_path.read_text(encoding="utf-8"))
    return_counts = json.loads(return_path.read_text(encoding="utf-8"))
    anon_counts = json.loads(anon_path.read_text(encoding="utf-8"))

    report = render_growth_read(
        funnel=funnel,
        return_counts=return_counts,
        anon_counts=anon_counts,
        report_day=today_pt,
    )
    report_path = out_dir / "growth-read.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"Wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
