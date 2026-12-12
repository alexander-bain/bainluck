# Four ways to search by chance

Proposed for submitted Search at b052f3a28c. A reader types the phrase, optionally followed by “in” and a category. Return up to ten existing market cards. Apply the category before sorting and use the market ID to break ties. Keep ordinary text queries, team requests, complete titles and suggestions on their existing paths.

|Search|What a reader sees|Existing inputs|Keep out|Production changes|Acceptance test|
|---|---|---|---|---|---|
|Close races|The two leaders and their gap, smallest gap first, through five percentage points.|Two highest displayed whole percentages on a complete single-winner field, outcome relation, labels, category and common checks below.|All common exclusions, ties between aliases of one choice, missing runners-up and incomplete fields.|Shared files below, field comparison in the number selector.|A 45–40–15 field qualifies. A 45–39–16 field does not. A true tie ranks first. Removing any required quote hides the field.|
|Around a chance|“Around 40%” shows chances from 37% through 43%, nearest first. “Near 50%” is the midpoint shortcut.|The displayed affirmative chance on a complementary yes/no market, category and common checks.|All common exclusions, independent choices, implied complements and targets outside 0–100%.|Shared files below, whole-percent parser and distance comparison.|37 and 43 qualify for 40. 36 and 44 do not. 40 comes first. A year, a dollar amount and a missing percent sign never trigger this search.|
|Big leads|The top two choices with at least 30 points between them, largest gap first.|Same complete field as Close races, after the full board is normalized.|All common exclusions, multi-winner boards, cropped fields, missing leaders and already decided outcomes.|Shared files below, reverse the field comparison for this intent.|60–30–10 qualifies. 59–30–11 does not. A hidden runner-up or stale third choice cannot manufacture a big lead.|
|Long shots|An open yes/no market with a displayed chance of 10% or less, smallest first.|Same affirmative value as Around a chance. Require a supported open quote.|All common exclusions, one-cent placeholders, settled zeroes, backfilled values and inferred negatives.|Shared files below, upper bound in the number selector.|A backed 10% qualifies. 11% does not. A 95% yes cannot appear by flipping it. A withheld price never becomes zero.|

## Shared checks

Every row excludes spreads, betting lines, totals, single-subject ladders including sibling cuts, closed or protected items and aliases, unknown timestamps, future timestamps, quotes older than 48 hours and missing or withheld numbers. Test 48 hours exactly and one second over. Recheck at display time, including after a cache hit or live update. Missing evidence about a necessary component withholds the result. A timeout uses Search’s incomplete state. A complete empty answer says there are no matches.

Use only existing blended, displayed numbers, observation times, scope, stored shape and CU junk flags. Reuse the current source checks and full-field rounding before taking two leaders. A one-winner board cannot exceed 100% in total. No extra writer, call to a model, stored field or migration.

## Shared files and gates

- In `backend/app/utils/explicit_search.py` recognize the four complete requests separately from team and title intents. In `backend/app/routes/events.py` branch at `search_events` and return existing Search cards. Add the small pure selector in `backend/app/utils/number_search.py`. Use a bounded pool of already served Discover candidates with the existing time budget. State the pool limit to readers. An unrestricted database scan or the first page of keyword hits cannot establish the best ten.
- Reuse `_search_withheld_price_ids`, `_build_search_top_outcomes` and `_format_futures_for_search` in that route, `backend/app/utils/discover_llm_view.py`, `cu_junk_flags.py`, `outcome_display.py` and existing game reservations. Verify support across every board member before slicing. A single record cannot detect every sibling ladder. Withhold ambiguous families until existing grouping evidence clears them.
- In `frontend/app/search/page.tsx` and `ios/Bain Luck/Bain Luck/Views/SearchView.swift` add the four shortcuts and explain the range, scope or gap. Re-run the filter on refreshed numbers. Keep the same route and result types.
- Add `backend/tests/test_number_search.py` for the four rows plus common exclusions, scope, ties, cache expiry, 11 matches, timeouts and no spill into ordinary Search. Run the existing Search recall contract and client checks for the displayed gap and a price crossing the boundary. Measure query cost on the bounded pool before release.

This is a ship map only. The archived preview lacks per-quote timestamps and cannot prove production eligibility.
