# Content Understanding Fact-Labeling Guidelines (One-Page Reference)

Applies to the mandatory 10-card practice round (8/10 to pass), the frozen sealed Shared 100 (`300` total), and the development (`200`) set at `/admin/cu-labeling`.

> **Everything on the card itself:** Every question on `/admin/cu-labeling` carries one short instruction directly below it, with examples and full **Where** notes behind a single tap.

## Core Ground Rules

1. **Practice round first (10 cards, pass at 8/10).** Every helper completes 10 practice cards covering all common traps with immediate 1-sentence feedback. At least 8 right out of 10 opens the Shared 100; missed cards come back around until 8 are right.
2. **Label blindly.** Helpers never see each other's answers or the owner's earlier pass while labeling.
3. **Do not look dates up.** Use the card, the **"Open on Kalshi / Polymarket"** venue link, or a fixed public date you are sure of. Choose **`Cannot tell`** only when no date has been set, and **`It has a date, I don't know it`** when it happens on a real day you do not know from the card or link.
4. **Two helpers on facts; owner on taste (`486: B`).** On the Shared 100, fact agreement (`Names`, `The event's own day`, `Where`) and the fact key come from the two helpers plus Tie-break; the owner's earlier fact answers appear only at Tie-break as a third opinion. The owner's ratings (`How much this matters`, `How many people care`) stand as the taste key, with helper ratings reported beside them.
5. **Dev set `shared_100` vs sealed `shared_100`.** On the sealed set, `shared_100` is a representative stratified draw (`67` reader-weighted + `33` spread). On the development set, `shared_100` leads with the `100` markets that changed between repeated runs.

---

## Matching Rules (`472: A`, `485: A`, and `486: B`)

| Field | What the labeler answers | What counts as a match |
|---|---|---|
| **1. Names** (`entities`) | Pick candidate chips from the **title**, keep them and tap **Add a name** for any missing title name, or choose `"None of these"` / `"Not sure"`. Include every named person, team, company, bill, tournament, or country in the title — skip a country that only says where a league or team is based (`Where`) and skip the answer options. | Ignore entity `type` and ignore whether the name came from a chip or Add a name. Lowercase and strip punctuation (`'` removed, punctuation normalized to spaces). A labeled subject matches when either name contains the other as contiguous whole words, and each name can be used for one match only, so a word two teams share never stands in for both. Names joined by `and`, `&`, `at` or `vs` count as separate names (a country such as Trinidad and Tobago stays whole). The row is right only when **every** labeled subject has a match of its own. Extra writer-only names are counted separately. Two helpers agree only when they name the same number of subjects and every one pairs off, so a missing name always goes to Tie-break. `"None of these"` / `"Not sure"` omit the market from the subject score. |
| **2. The event's own day** (`event_date`) | Calendar day (`YYYY-MM-DD`, US Eastern `America/New_York`), `"No single day"`, `"Cannot tell"` (no date set), or `"It has a date, I don't know it"` (`date_unknown`) | Exact US Eastern calendar day match (`YYYY-MM-DD`), or both `null` when `"No single day"` is chosen. **Time zone (`America/New_York`):** all start times, payout dates, and date buttons are in US Eastern; for example, a game starting at **7:30 PM Eastern** (`00:30 UTC` the next day) is scored against that evening's US Eastern date (timezone-aware model timestamps are converted to US Eastern, and a plain `YYYY-MM-DD` for the next UTC day is marked **wrong**). **`485: A`:** **`"It has a date, I don't know it"`** omits the card from the day score (the same way `"Not sure"` omits Names). **`"Cannot tell"`** means only that no date has been set: if an AI model states a specific day anyway, the scorecard marks it **wrong**, whereas `null` / `"cannot_tell"` / not-known is right. `"Cannot tell"` or `"It has a date, I don't know it"` vs a date or `"No single day"` disagrees between helpers and routes to Tie-break. |
| **3. Where** (`geography`) | Non-overlapping choice: `local`, `us`, `country:<XX>`, or `global` | Case-insensitive exact match (`country:XX` two-letter ISO code). **Local:** one city, county, or US state. **US:** NHL, NBA, MLB, NFL and college games, even when a Canadian team plays; a US company; US federal topics. **One country:** a company or league based in one other country (`country:<XX>`). **Global:** two countries or national teams against each other; a worldwide total. |
| **4. How much this matters** (`stakes`) | Integer `1–5` (`486: B` taste key = owner's 100) | Writer matches within `±1` step of the owner's taste key. Helper ratings are reported beside the owner's ratings for product review. |
| **5. How many people care** (`breadth`) | Integer `1–5` (`486: B` taste key = owner's 100) | Writer matches within `±1` step of the owner's taste key. Helper ratings are reported beside the owner's ratings for product review. |

*(Code-checked fields — **not asked on this card**: **Market format** (`junk_flags`) and **Number and comparison** (`frame`) are evaluated deterministically against the option list and market title.)*

---

## Field-by-Field Edge Cases

### 1. Names (`subjects`)
- Pick every **specific** named person, team, company, bill, tournament, or country named **in the title** — never from the answer options or a generic ceremony name (`"3rd Largest Company end of November 2026?"` or `"Best Actor at the 99th Oscars?"` → **`None of these`**). Skip countries or smaller places that only say where a league or team is based (`"Will Boca Juniors finish top of Liga Profesional Argentina?"` → **`Boca Juniors`** only; put Argentina under **Where**).
- Keep selected chips and tap **Add a name** when a name from the title is missing from the chips (`Cowboys` + Add a name `Commanders`). **`None of these`** and **`Not sure`** clear all chips and typed names.
- **Teams beside competitions:** Pick the team (`San Jose Sharks`, not `NHL Playoffs`).
- **Actors beside targets:** Pick **all** named actors and targets in the title (`Moody's`, `S&P`, and `France`).
- **Elections:** Pick named candidates only if they appear **in the title** (`"Vermont House Orleans-3 winner?"` → **`None of these`**).

### 2. The event's own day (`485: A`)
**Do not look it up. Use the card, the venue link, or a date you are sure of.** All dates on the card (game start, venue settlement sentence, and date buttons) and all scorecard comparisons use **US Eastern (`America/New_York`)** — a 7:30 PM Eastern game (`00:30 UTC` the next day) uses its US Eastern calendar day (`YYYY-MM-DD`).
- **Specific day:** The real-world US Eastern calendar day the event happens — **never** a later venue settlement date (`Nov 7, 2028` for a US election, not Kalshi's `May 7, 2029` payout).
- **No single day:** Spans a month/season or is a `"by"` / `"before"` / `"through"` deadline.
- **Cannot tell:** No date has been set yet (for example, an unscheduled ruling or announcement).
- **It has a date, I don't know it:** It happens on one real day, but the card and venue page do not show it and you do not know it without looking it up.

### 3. Where (`Local` · `US` · `One country` · `Global`)
- **`Local`:** One city, county, or US state (or US state legislative district), anywhere in the world (`Denver`, `Tokyo`, `Vermont House Orleans-3`).
- **`US`:** NHL, NBA, MLB, NFL and college games, even when a Canadian team plays; a US company; US federal politics/macro.
- **`One country` (`country:<XX>`):** A company or league based in one other country (`Boca Juniors` / `Liga Profesional Argentina` → `AR`), or one other country's national politics/economy.
- **`Global`:** Two countries or national teams against each other; a worldwide total (`Ferrari total car shipments in 2026`, `Global remittance cost`).

## Tiebreak Rules (`486: B`)
- Triggered only when the two helpers disagree on a fact field (`Names`, `The event's own day`, or `Where`).
- Tie-break displays both helpers' fact answers plus the owner's earlier fact pass as a third opinion (never counted in helper agreement), and requires a written **`evidence_note`**.
- **Never** tiebreak `stakes` or `breadth`.
