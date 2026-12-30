#!/usr/bin/env python3
"""Daily one-command growth read from allowlisted production endpoints (#14563).

Fetches `/api/admin/funnel-summary?days=30`, `/api/guess/admin/return-counts?days=365`,
and `/api/telemetry/anonymous-counts/summary?days=365` via `tools/admin/readonly_read.py`,
writes a shareable shares-only `growth-read.md` into `--out-dir`
(default: `/Users/bain/bainluck-dev/exports/<PT-day>`), and optionally writes the private
full-count report (`growth-read-full.md`) only when `--full` is passed.

`--steps tell_app,tell_email,tell_none --at-least 100` reads the funnel summary alone and
answers one question about the named steps (#15588): each one's share, by day, and whether
it was counted at least that many times. Shares and yes or no only, never a bare count.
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


#: Who can send a step: "G" is the game on the website, "S" the app, "E" a shared game
#: page. A share is of everybody who came in by a door that CAN send the step, tapped or
#: not, so one tap more never changes who is counted. These three lists are the senders'
#: own (#15588); two tests read the website's and the app's code and hold them equal.
APP_STEPS = frozenset({
    "arrived", "first_card_answered", "easy_finished", "all_fifteen_finished",
    "market_tap_through", "first_follow", "reminder_yes", "reminder_no", "account_yes",
    "account_no", "invite_sent", "opened_next_day", "opened_within_week",
    "d1_back_yes", "d1_back_maybe", "d1_back_no",
})
SHARED_PAGE_STEPS = frozenset({"arrived", "opened_next_day", "opened_within_week", "first_follow"})
#: The website's game sends every step the funnel knows except these three.
APP_ONLY_STEPS = frozenset({"market_tap_through", "reminder_yes", "reminder_no"})
#: An answer to an account ask counts under the door the person came in by, wherever on
#: the website it was given (#15210). The app sends the plain yes and no only.
ACCOUNT_MOMENTS = ("first_pin", "first_guess_finish", "discover_like", "my_stuff")
ACCOUNT_STEPS = frozenset(
    f"account_{answer}{moment}"
    for answer in ("yes", "no")
    for moment in ("", *(f"_{name}" for name in ACCOUNT_MOMENTS))
)


def doors_that_send(step: str) -> str:
    """The doors that can send ``step``, as letters: ``"GS"`` is the website and the app."""
    senders = (
        ("G", step not in APP_ONLY_STEPS),
        ("S", step in APP_STEPS),
        ("E", step in SHARED_PAGE_STEPS or step in ACCOUNT_STEPS),
    )
    return "".join(door for door, sends in senders if sends)


def render_step_shares(
    *, funnel: dict[str, Any], steps: list[str], at_least: int, report_day: str
) -> str:
    """Answer one question about named steps: shares, by day, and "at least N: yes or no"."""
    # `arrived` is what every share is a share of. Asking for it as well adds its
    # own row and column, and changes no other number.
    steps = list(dict.fromkeys(steps))
    taps = [step for step in steps if step != "arrived"]
    # Steps that come in by different doors have different people behind them. Each set
    # gets its own tables, and nothing is added up or compared across two sets.
    sets: dict[str, list[str]] = {}
    for step in taps or steps:
        sets.setdefault(doors_that_send(step), []).append(step)

    lines = [
        "Shares-only step read (safe to post on GitHub; base sizes are shown in bands, with no raw counts).",
        "",
        f"# Steps: {', '.join(steps)} ({report_day})",
        "",
    ]
    if len(sets) > 1:
        two_bases = (
            "These steps come in by different doors, so each set below has its own base. "
            "Shares from two sets are not added up or compared."
        )
        lines += [two_bases, ""]
    for letters, members in sets.items():
        shown = [s for s in steps if s in members or s == "arrived"]
        lines += _step_set(funnel, letters, shown, at_least)
    return "\n".join(lines)


def _step_set(funnel: dict[str, Any], letters: str, steps: list[str], at_least: int) -> list[str]:
    """The two tables for steps that all come in by the same doors."""

    def share(num: int, den: int) -> str:
        return _pct(num, den) if den >= 50 else "too few to say"

    def enough(count: int) -> str:
        return "yes" if count >= at_least else "no"

    taps = [step for step in steps if step != "arrived"]
    doors = [d for d in funnel.get("doors") or [] if str(d.get("door")) in letters]
    counts = {step: _sum_doors(doors, step) for step in ("arrived", *taps)}
    arrived = counts["arrived"]
    together = sum(counts[step] for step in taps)

    # The days add up the same keys as the window, each of them once.
    by_day: dict[str, dict[str, int]] = {}
    for door in doors:
        for row in door.get("per_day") or []:
            day = by_day.setdefault(str(row.get("day")), dict.fromkeys(counts, 0))
            for step in counts:
                day[step] += int((row.get("counts") or {}).get(step) or 0)

    lines = [
        (
            f"Window: **{funnel.get('start_day')} to {funnel.get('end_day')}**, "
            f"doors {', '.join(letters)}, base size: **{_base_band(arrived)}**. "
            "A person is counted once for each step, on the day of the tap."
        ),
        "",
        f"| Step | Share of arrived | Share of these steps | At least {at_least} |",
        "|---|---:|---:|---|",
    ]
    for step in steps:
        of_these = "" if step == "arrived" else f"{share(counts[step], together)} "
        lines.append(
            f"| `{step}` | {share(counts[step], arrived)} | {of_these}| {enough(counts[step])} |"
        )
    if len(taps) > 1:
        lines.append(
            f"| All of these together | {share(together, arrived)} | | {enough(together)} |"
        )

    days = [
        day
        for day in sorted(by_day, reverse=True)
        if any(by_day[day][s] for s in taps or steps)
    ]
    lines.extend(["", "## By day (share of that day's arrivals)", ""])
    if not days:
        lines.append("None of these steps was counted on any day in this window.")
    else:
        lines.append(
            "| Day | Base size | " + " | ".join(f"`{s}`" for s in steps) + " |"
        )
        lines.append("|---|---|" + "---:|" * len(steps))
        for day in days:
            base = by_day[day]["arrived"]
            shares = " | ".join(share(by_day[day][s], base) for s in steps)
            lines.append(f"| {day} | {_base_band(base)} | {shares} |")
    lines.append("")
    return lines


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
    parser.add_argument(
        "--steps",
        default=None,
        help="Comma-separated funnel steps: print each one's share, by day, and stop (reads the funnel only).",
    )
    parser.add_argument(
        "--at-least",
        type=int,
        default=100,
        help="With --steps: say yes or no to 'counted at least this many times' (default 100).",
    )
    args = parser.parse_args()
    if args.at_least < 1:
        parser.error("--at-least needs a whole number of 1 or more")

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    src_dir = args.from_dir or out_dir

    funnel_path = src_dir / "admin-funnel-summary.json"
    return_path = src_dir / "guess-admin-return-counts.json"
    anon_path = src_dir / "telemetry-anonymous-counts-summary.json"

    if args.from_dir is None:
        _run_readonly(args.lane, args.issue, "/api/admin/funnel-summary?days=30", funnel_path)

    if args.steps is not None:
        funnel = json.loads(funnel_path.read_text(encoding="utf-8"))
        steps = list(
            dict.fromkeys(s.strip() for s in args.steps.split(",") if s.strip())
        )
        unknown = [s for s in steps if s not in (funnel.get("steps") or [])]
        # Neither of these is "nobody tapped it", so neither may print as a share.
        if not funnel.get("available", True):
            raise SystemExit(
                f"The funnel summary could not be read ({funnel.get('error')}). No shares were worked out."
            )
        if not steps or unknown:
            parser.error(
                f"--steps needs names the funnel counts; not known: {', '.join(unknown) or '(none given)'}"
            )
        report = render_step_shares(
            funnel=funnel, steps=steps, at_least=args.at_least, report_day=today_pt
        )
        steps_path = out_dir / "growth-read-steps.md"
        steps_path.write_text(report, encoding="utf-8")
        print(report)
        print(f"Wrote {steps_path}")
        return 0

    if args.from_dir is None:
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
