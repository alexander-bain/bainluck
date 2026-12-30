"""Audit Discover feed quality.

Fetches the futures-only feed, classifies top items with the same quality
utility used by the feed route, and reports precision-oriented metrics.

Usage:
    python3 backend/scripts/audit_feed_quality.py
    FEED_AUDIT_URL=http://localhost:8000/api/feed python3 backend/scripts/audit_feed_quality.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.utils.agent_origin import tagged  # noqa: E402

from app.utils.external_curator_ground_truth import (  # noqa: E402
    load_external_curator_ground_truth_report_from_env,
)
from app.utils.feed_quality_debug import (  # noqa: E402
    build_feed_quality_debug,
    load_default_ground_truth_items,
    why_now_coverage,
)
from app.utils.served_window_quality import served_window_quality  # noqa: E402
from app.utils.served_six_topic_mix import (  # noqa: E402
    ALEX_SIX_TOPICS,
    served_six_topic_mix,
)
from app.utils.polymarket_email_ground_truth import (  # noqa: E402
    load_polymarket_email_ground_truth_report_from_env,
    summarize_polymarket_email_ground_truth,
)


def _load_polymarket_email_ground_truth() -> dict:
    return load_polymarket_email_ground_truth_report_from_env()


def _load_external_curator_ground_truth() -> dict:
    return load_external_curator_ground_truth_report_from_env()


def main() -> int:
    base_url = os.getenv("FEED_AUDIT_URL", "https://api.bainluck.com/api/feed")
    limit = int(os.getenv("FEED_AUDIT_LIMIT", "50"))
    params = {
        "limit": str(limit),
        "include_events": "false",
        "include_futures": "true",
    }

    resp = httpx.get(base_url, params=params, timeout=30, headers=tagged(base_url))
    resp.raise_for_status()
    payload = resp.json()
    items = [i for i in payload.get("items", []) if i.get("type") == "futures"]

    email_ground_truth_report = _load_polymarket_email_ground_truth()
    email_ground_truth_items = email_ground_truth_report["items"]
    external_curator_report = _load_external_curator_ground_truth()
    external_curator_items = external_curator_report["items"]
    ground_truth_items = (
        load_default_ground_truth_items()
        + email_ground_truth_items
        + external_curator_items
    )
    debug = build_feed_quality_debug(
        items,
        ground_truth_items=ground_truth_items,
        top_n=20,
    )
    classified = debug["items"]
    summary = debug["summary"]
    boring20 = [
        c for c in classified[:20] if c["quality_class"] in ("low_quality", "suppress")
    ]
    duplicate_families = summary["duplicate_families"]

    print("DISCOVER FEED QUALITY AUDIT")
    print("=" * 72)
    print(f"URL: {base_url}")
    print(f"Items: {len(classified)}")
    degraded_reason = payload.get("degraded_reason")
    if degraded_reason:
        print(f"DEGRADED: {degraded_reason}")
    print()

    # THE VACUITY REFUSAL (UX-P102). This script used to print
    # `boring-rate@20: 0/20` over ZERO items and exit 0. That is what it did on
    # 2026-08-19, when the feed answered 200 with `degraded_reason:
    # futures_timeout` and served 25 concept/tournament cards and no futures —
    # a total measurement failure rendered as a perfect score.
    #
    # A rate needs its denominator. `boring_count` over an empty window is not
    # 0%, it is undefined, and the emptier reading must never be the better
    # one (gotcha #53). Refuse it, loudly, and exit non-zero so a caller that
    # only checks the status code cannot mistake it for a pass either.
    if not classified:
        print("boring-rate@20:          NOT MEASURABLE — zero items classified.")
        print()
        print("This is a FAILED audit, not a clean one. The feed returned no")
        print("futures cards to grade" + (f" ({degraded_reason})." if degraded_reason else "."))
        return 2

    if len(classified) < 20:
        print(
            f"WARNING: only {len(classified)} items — the @20 metrics below are "
            f"over a SHORT window and are not comparable to a full page."
        )

    # TWO WINDOWS, BOTH NAMED, AND EACH WITH ITS ROLE (UX-P103 -> ruling 100).
    #
    # Cycle 100 established that the two windows measure different twenties and
    # that neither may stand in for the other. Fable's cycle-101 ruling assigned
    # them their JOBS, which is the part a reader needs:
    #
    #   SERVED  — THE TARGET. What users see is the product truth, so this is
    #             the number `boring-rate@20` refers to and the one that has to
    #             be zero. `enforce_first_page_quality_floor` is its control.
    #   SUPPLY  — the futures-only window. NOT a demoted metric: it measures the
    #             POOL THE FLOOR MUST SCREEN, which makes it the early warning
    #             for pages the floor cannot save. A floor that is working hard
    #             and a floor that has nothing to do read identically on the
    #             served number and differently here.
    #
    # It is also what every prior cycle's number means, so it keeps its name and
    # its place. Printing one without the other is the defect ruling 098 named.
    served = served_window_quality(
        payload.get("items", []), ground_truth_items=ground_truth_items, top_n=20
    )
    six_topic = served_six_topic_mix(payload.get("items", []), top_n=20)
    # D1 (#4066). Printed with the SERVED block because it grades the same
    # window a reader sees, and because a page can be 20/20 on explanation
    # coverage and 0/10 here — which is what it was on 2026-09-08.
    why_now = why_now_coverage(payload.get("items", []), top_n=10)
    print(
        f"why-now-coverage@10 [SERVED — does the card say why it is here TODAY]: "
        f"{why_now['with_why_now']}/{why_now['slots']}"
    )
    for row in why_now["items"]:
        if not row["why_now"]:
            print(
                f"    NO WHY-NOW at slot {row['rank']} ({row['type']}): "
                f"{row['name']} — {row['served_copy']!r}"
            )
    print()
    print(
        f"boring-rate@20 [SERVED — the target]: "
        f"{served['boring_count']}/{served['slots']} slots"
        f"  ({served['non_futures_in_window']} non-futures cards in the window:"
        f" {served['types']})"
    )
    mix_parts = ", ".join(
        f"{topic}={six_topic['counts'][topic]}/{six_topic['target_counts'][topic]:g}"
        for topic in ALEX_SIX_TOPICS
    )
    print(
        f"six-topic-mix@20 [SERVED — Alex's 6 topics, grouped cards included]: "
        f"{mix_parts} | L1={six_topic['l1_distance']:g} | pwm_total={six_topic['pwm_total']}"
    )
    print(f"variety [SERVED — #13551]: {served['variety_summary']['summary_line']}")
    split_findings = served.get("split_set_audit_report") or []
    print(f"split-sets [REPORT-ONLY — #13544]: {len(split_findings)} flagged")
    for row in served["boring"]:
        print(f"    OFFENDER ON THE SERVED PAGE: {row['name']}  {row['reasons']}")
    print()
    print(
        "--- [SUPPLY — the pool the floor screens] the futures-only window, "
        "comparable to prior cycles ---"
    )
    print(f"boring-rate@20:          {summary['boring_count']}/20")
    print(f"ladder/bucket-rate@20:   {summary['ladder_count']}/20")
    print(f"duplicate-family-rate@20:{summary['duplicate_family_count']}/20")
    print(f"explanation-coverage@20: {summary['explanation_ok_count']}/20")
    print(f"ground-truth-hit@50:     {summary['ground_truth_hit_count_50']}/50")
    print(
        f"positive-archetypes@20:  {summary['positive_archetype_hits']}/"
        f"{summary['positive_targets_total']}"
    )
    print(
        f"strict-variety@20:       {summary['strict_variety_hits']}/"
        f"{summary['strict_targets_total']}"
    )
    print(f"fun-market-presence@10:  {summary['fun_market_presence_10']}")
    print(
        f"snippet-issues@20:      {summary['snippet_issue_count']}/20 "
        f"{summary['snippet_issue_distribution']}"
    )
    print(
        f"category-spread@20:      {summary['category_spread']} categories, "
        f"max={summary['max_category_count']}"
    )
    print(f"category distribution@20:{summary['category_distribution']}")
    print(f"archetype distribution@20:{summary['archetype_distribution']}")
    print(f"positive targets@20:     {summary['positive_targets']}")
    print(f"strict targets@20:       {summary['strict_targets']}")
    print()

    if email_ground_truth_items:
        email_summary = summarize_polymarket_email_ground_truth(
            classified,
            email_ground_truth_items,
        )
        metadata = email_ground_truth_report["metadata"]
        print("POLYMARKET EMAIL GROUND TRUTH")
        print("-" * 72)
        print(
            f"rows loaded/raw:         {metadata['loaded_count']}/"
            f"{metadata['raw_row_count']}"
        )
        print(
            f"latest email date:       {metadata['latest_date'] or 'unknown'} "
            f"(stale={metadata['stale']})"
        )
        print(
            f"email-hit@20:            {email_summary['top20_hits']}/"
            f"{email_summary['total']}"
        )
        print(
            f"email-hit@50:            {email_summary['top50_hits']}/"
            f"{email_summary['total']} ({email_summary['hit_rate_50']:.0%})"
        )
        if email_summary["hits"]:
            print("email hits:")
            for hit in email_summary["hits"][:10]:
                print(
                    f"  #{hit['rank']:02d} {hit['name'][:74]} "
                    f"({hit.get('category') or '?'})"
                )
        if email_summary["missing_items"]:
            print("email misses:")
            for item in email_summary["missing_items"][:10]:
                print(
                    f"  [{item.get('category') or '?'}] "
                    f"{(item.get('name') or '')[:78]}"
                )
        print()
    elif email_ground_truth_report["metadata"].get("configured"):
        metadata = email_ground_truth_report["metadata"]
        print("POLYMARKET EMAIL GROUND TRUTH")
        print("-" * 72)
        print(f"rows loaded/raw:         0/{metadata['raw_row_count']}")
        print(f"latest email date:       {metadata['latest_date'] or 'unknown'}")
        if metadata.get("error"):
            print(f"error:                   {metadata['error']}")
        print()

    if external_curator_items:
        external_summary = summarize_polymarket_email_ground_truth(
            classified,
            external_curator_items,
        )
        metadata = external_curator_report["metadata"]
        print("EXTERNAL CURATOR GROUND TRUTH")
        print("-" * 72)
        print(
            f"rows loaded/raw:         {metadata['loaded_count']}/"
            f"{metadata['raw_row_count']}"
        )
        print(
            f"curator-hit@20:          {external_summary['top20_hits']}/"
            f"{external_summary['total']}"
        )
        print(
            f"curator-hit@50:          {external_summary['top50_hits']}/"
            f"{external_summary['total']} ({external_summary['hit_rate_50']:.0%})"
        )
        if metadata.get("error"):
            print(f"error:                   {metadata['error']}")
        if external_summary["missing_items"]:
            print("curator misses:")
            for item in external_summary["missing_items"][:10]:
                print(
                    f"  [{item.get('category') or '?'}] "
                    f"{(item.get('name') or '')[:78]}"
                )
        print()
    elif external_curator_report["metadata"].get("configured"):
        metadata = external_curator_report["metadata"]
        print("EXTERNAL CURATOR GROUND TRUTH")
        print("-" * 72)
        print(f"rows loaded/raw:         0/{metadata['raw_row_count']}")
        if metadata.get("error"):
            print(f"error:                   {metadata['error']}")
        print()

    print("TOP 50")
    print("-" * 72)
    for c in classified[:50]:
        flags = []
        if c["quality_class"] != "normal":
            flags.append(c["quality_class"])
        if c["ladder"]:
            flags.append("ladder")
        if c["ground_truth"]:
            flags.append("gt")
        flag_text = f" [{' '.join(flags)}]" if flags else ""
        print(
            f"#{c['rank']:02d} score={c['score']:>3} "
            f"[{c['category'][:12]:12s}] {c['name'][:84]}{flag_text}"
        )
        if c["reasons"]:
            print(f"     reasons={','.join(c['reasons'][:6])}")
        if c["headline"] or c["reason"]:
            print(f"     why={c['headline'] or c['reason']} ({c['archetype']})")
        if c.get("snippet_issues"):
            visible_issues = [i for i in c["snippet_issues"] if i != "missing"]
            if visible_issues:
                print(f"     snippet_issues={','.join(visible_issues)}")

    if boring20 or duplicate_families:
        print()
        print("LIKELY FIX TARGETS")
        print("-" * 72)
        for c in boring20[:10]:
            print(f"boring #{c['rank']:02d}: {c['name']} ({','.join(c['reasons'])})")
        for family, count in duplicate_families.items():
            print(f"duplicate family x{count}: {family}")

    missing = debug.get("missing_ground_truth") or []
    if missing:
        missing_summary = debug.get("missing_ground_truth_summary") or {}
        print()
        print("MISSING GROUND TRUTH")
        print("-" * 72)
        print(f"buckets: {missing_summary.get('bucket_counts', {})}")
        for item in missing[:20]:
            print(
                f"[{item['triage_bucket']}] [{item['source']}:{item['category']}] "
                f"{item['name'][:84]} ({item['archetype']}, {item['quality_class']})"
            )

    # Gold-set label comparison
    gold_set_report = _load_gold_set_labels(base_url)
    if gold_set_report["loaded"]:
        _print_gold_set_report(gold_set_report, classified)

    return 0


def _load_gold_set_labels(base_url: str) -> dict:
    """Try to load human-labeled gold-set data from the eval-export endpoint."""
    admin_token = os.getenv("ADMIN_TOKEN", "")
    if not admin_token:
        return {"loaded": False, "reason": "ADMIN_TOKEN not set"}

    api_base = base_url.rsplit("/api/feed", 1)[0]
    if not api_base.endswith("/api"):
        api_base = api_base.rstrip("/")
        if "/api/" in api_base:
            api_base = api_base.rsplit("/api/", 1)[0] + "/api"
        else:
            api_base = api_base + "/api"

    export_url = f"{api_base}/admin/ranking-judgments/eval-export"
    try:
        resp = httpx.get(
            export_url,
            params={"days": "90", "limit": "10000"},
            timeout=30,
            headers=tagged(export_url, {"Authorization": f"Bearer {admin_token}"}),
        )
        if resp.status_code != 200:
            return {"loaded": False, "reason": f"HTTP {resp.status_code}"}
        data = resp.json()
        rows = data.get("rows", [])
        if not rows:
            return {"loaded": False, "reason": "no labeled rows"}
        return {
            "loaded": True,
            "rows": rows,
            "total": data.get("total", len(rows)),
            "split_counts": data.get("split_counts", {}),
            "label_counts": data.get("label_counts", {}),
        }
    except Exception as exc:
        return {"loaded": False, "reason": str(exc)}


def _print_gold_set_report(
    gold_set_report: dict,
    classified_feed: list[dict],
) -> None:
    """Print gold-set label comparison against current feed output."""
    rows = gold_set_report["rows"]
    gold_by_market_id: dict[int, list[dict]] = {}
    for row in rows:
        mid = row.get("market_id")
        if mid is not None:
            gold_by_market_id.setdefault(mid, []).append(row)

    # Build feed market_id set
    feed_market_ids: dict[int, dict] = {}
    for card in classified_feed:
        mid = card.get("id") or card.get("market_id")
        if mid is not None:
            try:
                feed_market_ids[int(mid)] = card
            except (TypeError, ValueError):
                pass

    # Match gold-set rows against feed
    gold_in_feed = []
    gold_not_in_feed = []
    for mid, label_rows in gold_by_market_id.items():
        # Use first (most recent) label per market
        label_row = label_rows[0]
        if mid in feed_market_ids:
            gold_in_feed.append({**label_row, "feed_card": feed_market_ids[mid]})
        else:
            gold_not_in_feed.append(label_row)

    # Precision: of items in feed top 20, how many have gold labels?
    top20_ids = set()
    for card in classified_feed[:20]:
        mid = card.get("id") or card.get("market_id")
        if mid is not None:
            try:
                top20_ids.add(int(mid))
            except (TypeError, ValueError):
                pass

    top20_labeled = [
        gold_by_market_id[mid][0]
        for mid in top20_ids
        if mid in gold_by_market_id
    ]
    top20_interesting = [
        r for r in top20_labeled if r.get("label") in ("love", "fine")
    ]
    top20_boring = [
        r for r in top20_labeled if r.get("label") in ("bad", "kill")
    ]

    # Recall: of gold "love" labels, how many are in the feed?
    gold_love = [r for r in rows if r.get("label") == "love"]
    gold_love_in_feed = [r for r in gold_love if r.get("market_id") in feed_market_ids]

    # Boring intrusion: "bad"/"kill" labels that appear in top 20
    gold_bad_or_kill = [r for r in rows if r.get("label") in ("bad", "kill")]
    boring_in_top20 = [r for r in gold_bad_or_kill if r.get("market_id") in top20_ids]

    print()
    print("GOLD-SET LABEL COMPARISON")
    print("-" * 72)
    print(f"labeled rows:            {gold_set_report['total']}")
    print(f"split counts:            {gold_set_report['split_counts']}")
    print(f"label counts:            {gold_set_report['label_counts']}")
    print(
        f"gold-in-feed:            {len(gold_in_feed)}/{len(gold_by_market_id)} "
        f"({len(gold_in_feed) / max(len(gold_by_market_id), 1):.0%})"
    )
    print(
        f"top20-labeled:           {len(top20_labeled)}/20 "
        f"({len(top20_labeled) / 20:.0%} coverage)"
    )
    if top20_labeled:
        print(
            f"top20-interesting:       {len(top20_interesting)}/{len(top20_labeled)} "
            f"({len(top20_interesting) / max(len(top20_labeled), 1):.0%} precision)"
        )
    print(
        f"boring-intrusion@20:     {len(boring_in_top20)}/20 "
        f"(target: 0)"
    )
    if gold_love:
        print(
            f"love-recall@feed:        {len(gold_love_in_feed)}/{len(gold_love)} "
            f"({len(gold_love_in_feed) / max(len(gold_love), 1):.0%})"
        )

    if boring_in_top20:
        print("boring intrusions in top 20:")
        for row in boring_in_top20[:5]:
            print(
                f"  [{row.get('category', '?')}] {row.get('market_name', '')[:78]} "
                f"(label={row['label']})"
            )

    if gold_not_in_feed and gold_love:
        missing_love = [r for r in gold_not_in_feed if r.get("label") == "love"]
        if missing_love:
            print("loved markets missing from feed:")
            for row in missing_love[:5]:
                print(
                    f"  [{row.get('category', '?')}] {row.get('market_name', '')[:78]}"
                )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
