#!/usr/bin/env python3
"""Daily one-command growth read from allowlisted production endpoints (#14563).

Fetches `/api/admin/funnel-summary?days=30`, `/api/guess/admin/return-counts?days=365`,
and `/api/telemetry/anonymous-counts/summary?days=365` via `tools/admin/readonly_read.py`,
writes a shareable shares-only `growth-read.md` into `--out-dir`
(default: `/Users/bain/bainluck-dev/exports/<PT-day>`), and optionally writes the private
full-count report (`growth-read-full.md`) only when `--full` is passed.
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
    if den < 50:
        return "too few to say"
    return f"{(num / den) * 100:.1f}%"


def _pct_full(num: int, den: int) -> str:
    if den <= 0:
        return "0.0%"
    return f"{(num / den) * 100:.1f}%"


def _base_band(n: int) -> str:
    """Describe a base size in words without revealing any raw count."""
    if n <= 0:
        return "none"
    if n < 50:
        return "under 50"
    if n <= 200:
        return "50 to 200"
    return "over 200"


def _sum_doors(doors: list[dict[str, Any]], key: str) -> int:
    return sum(int((d.get("totals") or {}).get(key) or 0) for d in doors)


def render_shares_growth_read(
    *,
    funnel: dict[str, Any],
    return_counts: dict[str, Any],
    anon_counts: dict[str, Any],
    report_day: str,
) -> str:
    """Render the default shareable report (shares and base-size bands only; no bare counts)."""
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
        "Shares-only growth read (safe to post on GitHub; base sizes are shown in bands, with no raw counts).",
        "",
        f"# Growth Read (Shares Only) — {report_day}",
        "",
        (
            f"Window: **{funnel.get('start_day')} to {funnel.get('end_day')}** "
            f"(30-day funnel summary; base size: **{_base_band(arrived)}**) and "
            f"**{return_counts.get('start_day')} to {return_counts.get('end_day')}** "
            f"(return counts & anonymous telemetry summary)."
        ),
        "",
        "## Headline Shares",
        "",
        "| Metric | Share of Arrived | Base Size |",
        "|---|---:|---|",
        f"| Answered first card (`first_card_answered`) | {_pct(card1, arrived)} | {_base_band(arrived)} |",
        f"| Finished Easy (`easy_finished`) | {_pct(easy_fin, arrived)} | {_base_band(arrived)} |",
        f"| **Finished first game (`all_fifteen_finished`)** | **{_pct(all15, arrived)}** | {_base_band(arrived)} |",
        f"| **Came back next day (`opened_next_day`)** | **{_pct(next_day, arrived)}** ({_pct(next_day, all15)} of finishers) | {_base_band(arrived)} (finishers: {_base_band(all15)}) |",
        f"| **Came back within 7 days (`opened_within_week`)** | **{_pct(within_week, arrived)}** ({_pct(within_week, all15)} of finishers) | {_base_band(arrived)} (finishers: {_base_band(all15)}) |",
        f"| **Sent a group / invite link (`invite_sent`)** | **{_pct(invite_sent, arrived)}** ({_pct(invite_sent, all15)} of finishers) | {_base_band(arrived)} (finishers: {_base_band(all15)}) |",
        f"| **Opened a group / invite link (`campaign=invite` arrived)** | {_pct(invite_arrived, arrived)} | {_base_band(arrived)} |",
        "",
        "### Native App Anonymous Telemetry (Shares Only)",
        f"- `first_run_finished` / `first_open`: **{_pct(first_run_finished, first_open)}** (base: {_base_band(first_open)})",
        f"- `previous_session_crashed` / `first_open`: **{_pct(crashed, first_open)}** (base: {_base_band(first_open)})",
        "",
        "## Split by How They Arrived",
        "",
        "### By Door",
        "| Door | Base Size | Card 1 | Easy Finished | All 15 Finished | Next Day | Within 7d | Invite Sent |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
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
            f"| **{d.get('door')}** | {_base_band(a)} | {_pct(c1, a)} | {_pct(ef, a)} | {_pct(af, a)} | {_pct(nd, a)} | {_pct(ww, a)} | {_pct(iv, a)} |"
        )

    lines.extend(
        [
            "",
            "### By Campaign",
            "| Campaign | Base Size | Card 1 | Easy Finished | All 15 Finished | Next Day | Within 7d | Invite Sent |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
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
            f"| **{c.get('campaign')}** | {_base_band(a)} | {_pct(c1, a)} | {_pct(ef, a)} | {_pct(af, a)} | {_pct(nd, a)} | {_pct(ww, a)} | {_pct(iv, a)} |"
        )

    has_return_rows = bool(return_counts.get("rows"))
    lines.extend(
        [
            "",
            "## What Cannot Be Measured Yet",
            f"1. **Day-N cohort return counts (`guess_return_counts`)**: `/api/guess/admin/return-counts` returned {'rows' if has_return_rows else 'no cohort rows yet'}; next-day and 7-day shares above come from the funnel.",
            "2. **Unattributed group/Showdown link opens**: funnel counts `invite_sent` and `campaign=invite` arrivals, but cannot break out unattributed opens or Showdown-by-link opens separately.",
            "3. **Native iOS door split & Day-1 / Day-7 return**: `telemetry/anonymous-counts/summary` provides aggregate event shares only, with no arrival-door split or retention events.",
            "4. **Landing-to-Play tap drop-off**: the funnel tracks `arrived` and `first_card_answered`, with no separate Play-button press step in between.",
            "",
        ]
    )
    return "\n".join(lines)


def render_full_growth_read(
    *,
    funnel: dict[str, Any],
    return_counts: dict[str, Any],
    anon_counts: dict[str, Any],
    report_day: str,
) -> str:
    """Render the private full-count report (off by default; never post on GitHub)."""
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
        "PRIVATE — raw first-run counts; NEVER post this file or its counts on GitHub.",
        "",
        f"# Growth Read (Full Counts) — {report_day}",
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
        f"| Answered first card (`first_card_answered`) | {card1} | {_pct_full(card1, arrived)} |",
        f"| Finished Easy (`easy_finished`) | {easy_fin} | {_pct_full(easy_fin, arrived)} |",
        f"| **Finished first game (`all_fifteen_finished`)** | **{all15}** | **{_pct_full(all15, arrived)}** |",
        f"| **Came back next day (`opened_next_day`)** | **{next_day}** | **{_pct_full(next_day, arrived)}** ({_pct_full(next_day, all15)} of finishers) |",
        f"| **Came back within 7 days (`opened_within_week`)** | **{within_week}** | **{_pct_full(within_week, arrived)}** ({_pct_full(within_week, all15)} of finishers) |",
        f"| **Sent a group / invite link (`invite_sent`)** | **{invite_sent}** | **{_pct_full(invite_sent, arrived)}** ({_pct_full(invite_sent, all15)} of finishers) |",
        f"| **Opened a group / invite link (`campaign=invite` arrived)** | **{invite_arrived}** | {_pct_full(invite_arrived, arrived)} of total arrivals |",
        "",
        "### Native App Anonymous Telemetry",
        f"- `first_open`: **{first_open}**",
        f"- `first_run_finished`: **{first_run_finished}** ({_pct_full(first_run_finished, first_open)} of `first_open`)",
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
            f"| **{d.get('door')}** | {a} | {c1} ({_pct_full(c1, a)}) | {ef} ({_pct_full(ef, a)}) | {af} ({_pct_full(af, a)}) | {nd} ({_pct_full(nd, a)}) | {ww} ({_pct_full(ww, a)}) | {iv} ({_pct_full(iv, a)}) |"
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
            f"| **{c.get('campaign')}** | {a} | {c1} ({_pct_full(c1, a)}) | {ef} ({_pct_full(ef, a)}) | {af} ({_pct_full(af, a)}) | {nd} ({_pct_full(nd, a)}) | {ww} ({_pct_full(ww, a)}) | {iv} ({_pct_full(iv, a)}) |"
        )
    lines.append("")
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
    parser.add_argument(
        "--full",
        action="store_true",
        help="Also write private full-count report to growth-read-full.md (never post on GitHub).",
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

    shares_report = render_shares_growth_read(
        funnel=funnel,
        return_counts=return_counts,
        anon_counts=anon_counts,
        report_day=today_pt,
    )
    report_path = out_dir / "growth-read.md"
    report_path.write_text(shares_report, encoding="utf-8")
    print(f"Wrote {report_path}")

    if args.full:
        full_report = render_full_growth_read(
            funnel=funnel,
            return_counts=return_counts,
            anon_counts=anon_counts,
            report_day=today_pt,
        )
        full_path = out_dir / "growth-read-full.md"
        full_path.write_text(full_report, encoding="utf-8")
        print(f"Wrote {full_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
