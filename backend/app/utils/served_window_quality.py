"""Shared report for the Discover audit and boring-rate census.

Keep the split-set and visual variety readers here. Both depend on roundup
builders that reach the feed route, which itself imports feed_quality_debug.
"""

from __future__ import annotations

from typing import Any

from app.utils.discover_opening_mix import summarize_discover_form_and_look_variety
from app.utils.feed_quality_debug import build_feed_quality_debug
from app.utils.set_split_audit_report import audit_served_public_sets_report_only


def served_window_quality(
    served_items: list[dict[str, Any]],
    *,
    ground_truth_items: list[dict[str, Any]] | None = None,
    top_n: int = 20,
) -> dict[str, Any]:
    """Grade the first ``top_n`` cards AS SERVED, not the first ``top_n`` futures.

    `boring-rate@20` has always been computed by filtering the payload to
    ``type == "futures"`` and taking the first twenty of that list. The served
    payload interleaves bundle/concept/tournament cards, so the two windows are
    the same only when the page contains nothing but futures.

    They routinely do not. Measured on three production payloads 2026-08-19, the
    served top-20 held 4-6 bundle cards, and every card the futures window
    flagged at rank 17-20 sat at served position 22-24 — past the fold of the
    page the metric names, and past the window
    ``enforce_first_page_quality_floor`` protects. On the same payload the
    server's own ``debug_summary.boring_count`` read 0 while a futures-window
    re-classification read 2. Both were right about their own window.

    The denominator is SLOTS. A page that is mostly bundles has not thereby
    earned a smaller denominator; a bundle is not an offender, but it is also
    not absent from the screen.
    """
    window = served_items[:top_n]
    futures = [i for i in window if i.get("type") == "futures"]
    debug = build_feed_quality_debug(
        futures,
        ground_truth_items=ground_truth_items or [],
        top_n=max(len(futures), 1),
    )
    boring = [
        {
            "rank": c.get("rank"),
            "name": c.get("name"),
            "quality_class": c.get("quality_class"),
            "reasons": c.get("reasons"),
        }
        for c in debug["items"]
        if c["quality_class"] in ("low_quality", "suppress")
    ]
    types: dict[str, int] = {}
    for item in window:
        key = item.get("type") or "?"
        types[key] = types.get(key, 0) + 1
    variety = summarize_discover_form_and_look_variety(served_items)
    split_audit = audit_served_public_sets_report_only(served_items)
    return {
        "window": "served_top20" if top_n == 20 else f"served_top{top_n}",
        "slots": len(window),
        "futures_in_window": len(futures),
        "non_futures_in_window": len(window) - len(futures),
        "boring_count": len(boring),
        "boring": boring,
        "types": types,
        "forms_top10": variety["top_10"]["distinct_forms"],
        "looks_top10": variety["top_10"]["distinct_looks"],
        "forms_top20": variety["top_20"]["distinct_forms"],
        "looks_top20": variety["top_20"]["distinct_looks"],
        "variety_summary": variety,
        "split_set_audit_report": split_audit,
    }
