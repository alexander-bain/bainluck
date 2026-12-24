#!/usr/bin/env python3
"""Item 5: what a full read of the options would take, from the markets actually read."""
import json
import os

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
RATE = 6  # requests a minute, the public rate this run used
ROSTER_NOV30 = 51668   # #1809's frozen roster of every open market, game-linked included (#13897)

M = [json.loads(l) for l in open(os.path.join(OUT, "markets.jsonl"))]
cut = [m for m in M if (m.get("outcome_count") or 0) > len(m["options"])]
hidden = sum(m["outcome_count"] - len(m["options"]) for m in cut)
browse_total = 28852
game_linked = ROSTER_NOV30 - browse_total


def hrs(req):
    return req / RATE / 60


ev_lo, ev_hi = game_linked // 20, game_linked // 10
detail_h = hrs(len(cut))
events_h_lo, events_h_hi = hrs(ev_lo + 50), hrs(ev_hi + 50)
export_pages = (ROSTER_NOV30 + 199) // 200
prose = (
    f"**Two gaps.** (1) The list route shows each market's top three options: **{len(cut):,} of the {len(M):,} markets read hide "
    f"{hidden:,} more options**. (2) It leaves out every market tied to a game (`event_id` set). Their number was not measured. "
    f"The best available stand-in is #1809's frozen roster of all open markets (51,668 on Nov 30) minus today's list total "
    f"(28,852): **about {game_linked:,}**.\n\n"
    f"**A full read through today's public routes, at 6 requests a minute:**\n"
    f"- hidden options: one `GET /api/futures/{{id}}` per cut market, **{len(cut):,} requests, about {detail_h:.0f} hours**;\n"
    f"- game-linked markets: the events list (`GET /api/events?days=…&limit=500`, a few dozen pages), then one "
    f"`GET /api/events/{{id}}/game-markets` per event. At 10 to 20 markets per event that is about {ev_lo:,}–{ev_hi:,} "
    f"event reads, **{events_h_lo:.0f}–{events_h_hi:.0f} hours**. The event count is an assumption, not a measurement;\n"
    f"- together, **roughly {detail_h + events_h_lo:.0f}–{detail_h + events_h_hi:.0f} hours of one-at-a-time reading**. "
    f"That is a multi-day crawl of a production API, and its own snapshot drifts while it runs.\n\n"
    f"**Cheapest honest way (proposed, not done):** one read-only export, run once on the server side by a lane allowed to "
    f"read production. It would write every open market's id, name, event id and all option names to a file: two tables, one pass, "
    f"minutes, and no public requests at all. The alternative is a public paging route that returns all options and "
    f"includes game-linked markets, which would be about {export_pages:,} requests (about {hrs(export_pages) * 60:.0f} minutes at "
    f"6 a minute) but needs a change under `backend/app`. Either one is the founder's call: the first is a production "
    f"read, which this research run is not allowed, and the second is code."
)
json.dump({"cut_markets": len(cut), "hidden_options": hidden, "markets_read": len(M), "game_linked_est": game_linked,
           "detail_hours": round(detail_h, 1), "event_reads": [ev_lo, ev_hi], "prose": prose},
          open(os.path.join(OUT, "options_gap.json"), "w"), indent=1)
print(prose)
