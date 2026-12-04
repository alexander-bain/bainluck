import Foundation

/// How a native surface reads an event's state — one enum, so no two screens
/// disagree about what a status MEANS.
///
/// This is the Swift half of `frontend/lib/eventState.ts` and it exists for the
/// same reason: `suspended` (live/048) landed in a vocabulary that every view
/// model and card had been reading with its own inline `== "closed"` chain. On
/// native the fall-through was worse than the web's. The three grid buckets are
/// written as three independent `filter` calls —
///
///     liveNow:       status == "live"
///     justHappened:  status == "completed" || status == "closed"
///     upcoming:      status == "scheduled" || status == nil
///
/// — and an unrecognised status matches NONE of them, so a suspended match did
/// not land in the wrong section: it landed in no section, and vanished from
/// Discover, Sports and My Stuff without leaving a gap anyone could see.
///
/// THE APPS DO NOT CRASH ON THE NEW VALUE, and that was checked rather than
/// assumed: `FeedEventData.status` is a `String?`, not a `RawRepresentable`
/// enum, so an unknown state decodes cleanly and every comparison above simply
/// returns false. That is why this ships with the web and API halves instead of
/// waiting behind a client-version gate — there is no old client to protect,
/// only an old client that shows one card fewer until it updates.
///
/// Keep in step with `frontend/lib/eventState.ts` and with `SETTLED_STATUSES`
/// in `backend/app/utils/event_completion.py`.
enum EventState {

    /// Something with standing said this event is over. Renders as Final.
    static func isFinished(_ status: String?) -> Bool {
        status == "completed" || status == "closed"
    }

    /// The clock ran out and no authority, venue settlement or score feed said
    /// the match ended. Non-terminal: it can go back to `live`, and it can be
    /// settled later by something that actually watched.
    static func isSuspended(_ status: String?) -> Bool {
        status == "suspended"
    }

    /// Whether the clock agrees the event has started.
    ///
    /// A nil `commenceTime` returns TRUE. That is the deliberate default and not
    /// a shrug: `suspended` is produced by something that watched a match begin
    /// and never saw it end, so a row carrying that status and no date is far
    /// more likely to be a started game we lost the schedule for than a fixture
    /// nobody has played. The false direction matters too — defaulting to
    /// "not started" would put the #4002 hero back to a blank badge on every
    /// dateless suspended row.
    static func hasStarted(commenceTime: Date?, now: Date = Date()) -> Bool {
        guard let commenceTime else { return true }
        return commenceTime <= now
    }

    /// The suspended TREATMENT: the status **and** the clock agreeing.
    ///
    /// 🔴 #4021 — `suspended` IS A STATUS, NOT A PHASE, and the two can disagree.
    /// Event 416569 (Ohio State @ Texas, kick-off 2026-09-12) sat at
    /// `status='suspended'` four days BEFORE it was due to be played. There is
    /// exactly one such row today — measured twice, by lane1b/084 and again
    /// independently — but one is enough, because the treatment it wrongly
    /// receives is the settled one: "No result reported" over a game nobody has
    /// played, a hidden broadcast, and a time chip reading "Started" about a date
    /// in the future.
    ///
    /// lane1b named the durable shape on #4021 and it is the reason this function
    /// exists rather than a fix at one call site: *a renderer deciding "no result"
    /// from a status it does not otherwise handle, without first asking whether
    /// the game has even started.* That is the denylist shape in
    /// `docs/gotchas-reference.md` — the first unfamiliar state inherits the
    /// settled claim. Asking the clock is what stops the NEXT odd status doing it.
    ///
    /// Every surface that renders the suspended treatment reads THIS, not
    /// ``isSuspended(_:)``. `isSuspended` stays as the plain vocabulary test for
    /// callers that want the status alone (grid bucketing, section titles), where
    /// a future-dated row landing in the live section is harmless.
    static func isSuspendedAndStarted(
        _ status: String?, commenceTime: Date?, now: Date = Date()
    ) -> Bool {
        isSuspended(status) && hasStarted(commenceTime: commenceTime, now: now)
    }

    /// Whether a FINAL can still arrive for this event.
    ///
    /// #4018 — the question a forecast has to answer, and it is NOT "is the game
    /// over?". `isFinished` is false for a suspended match, so every surface that
    /// gated a projection on `!isFinished` went on offering one for a game nobody
    /// will ever grade: on `15301312` (Chunichi Dragons v Tokyo Yakult Swallows,
    /// abandoned 2026-09-04) the Runs map read **`PROJECTION 4.8`** four days
    /// later. Measured on production over the 7 days to 2026-09-08: **184
    /// suspended games carrying a projection** against 1 live one.
    ///
    /// #4002 drew exactly this distinction for the hero and PR #4016 photographed
    /// it, but it stayed a private computed property on `EventDetailView` while
    /// three market cards one scroll below kept their own `isFinished` copy. This
    /// is that helper lifted to where the vocabulary lives, so there is one answer
    /// to "can this still be graded?" rather than a fourth inline version of it.
    ///
    /// IT IS DELIBERATELY NOT `isDone`. Flipping the cards' settled flag would be
    /// the easy change and it is wrong: those branches read `homeScore`/`homeTeam`
    /// totals and label them **FINAL**, so a suspended game with a partial score
    /// would have that partial published as the result. `suspendedSummary` above
    /// calls the same number a "last score" for precisely this reason. A forecast
    /// and a result are two questions and they get two predicates.
    static func canStillBeGraded(
        _ status: String?, commenceTime: Date?, now: Date = Date()
    ) -> Bool {
        !isFinished(status)
            && !isSuspendedAndStarted(status, commenceTime: commenceTime, now: now)
    }

    /// Whether the page should say the VENUE has already settled this event.
    ///
    /// #6381, the native consumer half. The producer answers one question about
    /// rows we already hold — "does a graded `api_settlement` outcome exist for
    /// this event?" — and hands the surface `venue_settled`. On the phone the
    /// page it corrects does not say "No result reported" at all: event
    /// `15310639` (Liverpool FC v Fulham FC, graded `Draw 0-0` on 2026-09-12)
    /// served `status: scheduled`, no scores and no prices, so the hero drew
    /// two crests, the kick-off date and the word **vs** — an ordinary upcoming
    /// fixture, 3.6 days after it was played, one scroll above its own graded
    /// `Draw 0-0 · 100%`. The suspended arm (889 rows) prints
    /// ``suspendedLabel`` over the same held grade.
    ///
    /// 🔴 A `true` HERE IS NOT A `status`, AND THIS IS NOT ``isFinished``.
    /// Nothing about the row's status, scores or rail membership moves — the
    /// server deliberately did not settle the event, because that is a data
    /// write and it collides with the rail semantics #3211 depends on. So this
    /// predicate may only be read by the slots that would otherwise CLAIM the
    /// event is unplayed. A caller reaching for it to decide "is this over" has
    /// the wrong question and wants ``canStillBeGraded``.
    ///
    /// The clock is part of the test for #4021's reason, one state along: a row
    /// whose kick-off is still ahead of us must not receive the settled
    /// treatment, whatever a market attached to it has been graded as. A nil
    /// date counts as started, matching ``hasStarted``'s documented default.
    ///
    /// ``isFinished`` is excluded because a Final already says this, better —
    /// it has a score and a winner, and a second settled voice beside it would
    /// be two chips making one claim.
    static func showsVenueSettledVerdict(
        _ status: String?, venueSettled: Bool?, commenceTime: Date?, now: Date = Date()
    ) -> Bool {
        guard venueSettled == true else { return false }
        guard !isFinished(status) else { return false }
        return hasStarted(commenceTime: commenceTime, now: now)
    }

    /// Whether the row says the venue CLOSED the contest with no winner — a
    /// draw, a no contest, a split settlement.
    ///
    /// #5811, the native consumer half. Production 2026-09-30: Erick Visconde v
    /// Ilias Bulaid (15320964, UFC, `suspended`, no score) sat under "Live &
    /// Paused" on the MMA page with the badge "No result reported", hours after
    /// Kalshi finalized both fight markets as `scalar`. Nothing named a winner,
    /// so `venue_settled` was rightly false and the row had no end state to give.
    ///
    /// Read off the producer's `venue_closed_no_winner` (live's PR #9821: every
    /// market on a scoreless row carries #7035's `venue_voided` stamp and no
    /// outcome from any source is a winner). The key is PRESENT ONLY WHEN TRUE —
    /// absent means "not established", never "still going".
    ///
    /// Same gates as ``showsVenueSettledVerdict`` for the same reasons (a Final
    /// already says it better; a future kick-off is still pregame), plus two:
    /// a graded winner OUTRANKS it — the web rule (`venueSettledSummary`'s third
    /// argument) — and a `live` row keeps its live badge, as web's card does.
    static func showsVenueClosedNoWinner(
        _ status: String?, venueSettled: Bool?, venueClosedNoWinner: Bool?,
        commenceTime: Date?, now: Date = Date()
    ) -> Bool {
        guard venueClosedNoWinner == true, venueSettled != true else { return false }
        guard status != "live", !isFinished(status) else { return false }
        return hasStarted(commenceTime: commenceTime, now: now)
    }

    /// What a row the venue closed with no winner says. Pinned to the web's
    /// `VENUE_CLOSED_NO_WINNER_LABEL` by `eventStatusSingleSource.test.ts`.
    static let venueClosedNoWinnerLabel = "Ended · no winner"

    /// Whether a LIST ROW prints the date and time the event starts.
    ///
    /// #6444 — Alex photographed search for "Boston Red Sox" and got three rows
    /// reading **"Boston Red Sox vs Baltimore Orioles · MLB · FINAL"**, one
    /// under the other, with nothing on any of them saying which game it was.
    /// They are the September 3, 4 and 6 games of one series; the payload has
    /// carried `commence_time` on every row throughout. The row printed it only
    /// when `status == "scheduled"`, so the date was drawn on exactly the rows
    /// whose badge already says "In 3h" and withheld from every row where the
    /// reader has no other way to tell one fixture from the next.
    ///
    /// A DATE IS IDENTITY, NOT DECORATION, which is why the rule is stated
    /// positively for every state rather than extended one status at a time:
    /// `completed`, `closed`, `suspended`, `postponed` and an unrecognised
    /// status all need it, and the denylist shape that left them out is the one
    /// `isSuspendedAndStarted` above exists to stop repeating.
    ///
    /// `live` is the single exclusion and it is not "the date does not matter
    /// there": a live row's badge is already the clock — "Bottom 7th", "Q1
    /// 5:11" — which answers *when* better than a start time does, and it is
    /// the widest badge on the row. Nothing that had a date loses one.
    static func listRowPrintsDate(_ status: String?) -> Bool {
        status != "live"
    }

    /// The short badge an event the venue has already graded wears.
    ///
    /// Deliberately not "Final": a final has a score from something that
    /// watched the game, and this row has neither — what we hold is the house
    /// that took the bets saying the question is answered.
    ///
    /// ── WHY THE BARE WORD, AND WHY IT IS NOT THIS LANE'S CHOICE TO MAKE ──
    ///
    /// This shipped for a day as "Result settled", on the reasoning that
    /// "Settled" alone reads as a market state. The app itself refutes that:
    /// `TournamentHubPresentation` already prints `"Settled · Elena Rybakina
    /// won the title."` and `"Settled · this draw is decided."` — the same
    /// word, in the same `label · verdict` shape, for the same meaning, on a
    /// surface a reader reaches from this one. The web half of this very pair
    /// (`frontend/lib/eventState.VENUE_SETTLED_LABEL`, ux, already on master)
    /// landed on `"Settled"` from the same evidence.
    ///
    /// So "Result settled" was the outlier against both the web twin AND this
    /// app's own settled vocabulary, and Alex's standing ruling is that there
    /// is ONE system-wide settled language. The tiers are pinned to each other
    /// by `eventStatusSingleSource.test.ts`, which reads the web constant
    /// rather than restating the string, so neither side can drift alone.
    static let venueSettledLabel = "Settled"

    /// The short badge a suspended event wears.
    ///
    /// Deliberately NOT the bare word "Suspended": for a rain-delayed US Open
    /// match that reads right, but the same state also covers a fixture whose
    /// only source went dark, and telling a reader that match is "suspended"
    /// invents a stoppage nobody reported. What both cases share is that no
    /// result was ever reported, so that is what the badge says.
    static let suspendedLabel = "No result reported"

    /// #9208 / #8810 — what a suspended row says INSTEAD of ``suspendedLabel``
    /// when the authority watching it said it was stopped before it could be
    /// played, or nil, which keeps ``suspendedLabel``.
    ///
    /// Production 2026-10-02: Orioles @ Yankees (15319530, Sep 27) is
    /// `suspended` and serves `espn.period = "Canceled"`. Web search and the
    /// team page said Canceled (ux #10052); the phone said "No result reported"
    /// on the same rows, which is the sentence for a match whose sources went
    /// dark. This one's source did not go dark: it told us.
    ///
    /// The Swift twin of web's `authorityStoppageLabel` (`lib/gameTimeLabel.ts`),
    /// and the same EXACT allowlist for the same reason: the status ladder has
    /// already decided the row is suspended, the word only picks the label. A
    /// word not listed keeps the old label, so a live period ("End 9th") left
    /// on a row that went dark can never print as a stoppage. Pinned to the web
    /// table by `eventStatusSingleSource.test.ts`.
    ///
    /// Takes the authority's PERIOD — `espn.period` on the feed, search and
    /// event doors, or the team door's `stoppage`, which the server has already
    /// run through this allowlist (feeding a label back through it returns it).
    static func authorityStoppageLabel(_ authorityPeriod: String?) -> String? {
        guard let authorityPeriod else { return nil }
        let key = authorityPeriod.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return authorityStoppageWords[key]
    }

    static let authorityStoppageWords: [String: String] = [
        "postponed": "Postponed",
        "canceled": "Canceled",
        "cancelled": "Canceled",
    ]

    /// #14177 (Decision 520: A + Fable call 67) — source-reported resumable play
    /// stoppages that read "Paused" on a card under "Live Now". Live play periods
    /// ("2nd Half", "Top 5th", "Q3") can never match.
    static let authorityPausedWords: Set<String> = [
        "suspended",
        "play suspended",
        "suspended - weather",
        "suspended - rain",
        "suspended - darkness",
        "interrupted",
    ]

    /// #14177 (Fable call 67) — source-reported delays and cricket close-of-day
    /// ("Stumps") that keep printing the source's own word instead of "Paused".
    static let authorityDelayWords: [String: String] = [
        "rain delay": "Rain Delay",
        "weather delay": "Weather Delay",
        "lightning delay": "Lightning Delay",
        "delayed": "Delayed",
        "stumps": "Stumps",
    ]

    static func authorityPausedLabel(_ authorityPeriod: String?) -> String? {
        guard let authorityPeriod else { return nil }
        let key = authorityPeriod.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return authorityPausedWords.contains(key) ? "Paused" : nil
    }

    static func authorityDelayLabel(_ authorityPeriod: String?) -> String? {
        guard let authorityPeriod else { return nil }
        let key = authorityPeriod.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return authorityDelayWords[key]
    }

    static func authoritySourceStoppageLabel(_ authorityPeriod: String?) -> String? {
        authorityPausedLabel(authorityPeriod) ?? authorityDelayLabel(authorityPeriod)
    }

    /// The suspended badge's words for one row: called-off word ("Postponed"/"Canceled"),
    /// source-reported resumable stoppage ("Paused", "Rain Delay", "Stumps"), or ``suspendedLabel``.
    static func suspendedLabel(authorityPeriod: String?) -> String {
        authorityStoppageLabel(authorityPeriod)
            ?? authoritySourceStoppageLabel(authorityPeriod)
            ?? suspendedLabel
    }

    /// The score half of a suspended row's line, or nil when we hold no score.
    ///
    /// Side order is AWAY-HOME, matching the web summary and every native card:
    /// the away crest is drawn first and the title reads "{away} @ {home}". A
    /// partial line (one side known, the other nil) yields nil — half a score
    /// under a "last score" label is the same partial-line trap that graded the
    /// CERT-752 specimen 1.0/0.0, told smaller.
    ///
    /// Lifted out of ``suspendedSummary`` so the card detail below spells "last
    /// score" from the same place. Two literals would be two chances to drift,
    /// and this pair of strings is read side by side on one row.
    static func lastScoreFragment(away: Int?, home: Int?) -> String? {
        guard let away, let home else { return nil }
        return "last score \(away)-\(home)"
    }

    /// The one line a card prints for a suspended event when nothing else on
    /// that card has said the state. Discover's hero card is the caller: its
    /// corner chip says "PAUSED", so this line is where the words live.
    ///
    /// #9208 — `authorityPeriod` picks the words (``suspendedLabel(authorityPeriod:)``),
    /// and under a stoppage word a 0-0 is dropped: ESPN publishes 0-0 for both
    /// sides of a postponed fixture, so that pair is filler, not a last score
    /// (web's #8960 rule). A non-zero pair — stopped mid-game — still prints.
    static func suspendedSummary(away: Int?, home: Int?, authorityPeriod: String? = nil) -> String {
        let label = suspendedLabel(authorityPeriod: authorityPeriod)
        guard let fragment = stoppageAwareScoreFragment(
            away: away, home: home, authorityPeriod: authorityPeriod) else { return label }
        return "\(label) · \(fragment)"
    }

    /// ``lastScoreFragment``, minus #8960's filler: nil for a 0-0 under an
    /// authority stoppage word.
    static func stoppageAwareScoreFragment(away: Int?, home: Int?, authorityPeriod: String?) -> String? {
        if authorityStoppageLabel(authorityPeriod) != nil, (away ?? 0) == 0, (home ?? 0) == 0 {
            return nil
        }
        return lastScoreFragment(away: away, home: home)
    }

    /// What the feed/search/team card's TRAILING slot prints for a suspended
    /// row — everything about that row EXCEPT the state, which the card's own
    /// `StatusBadge` has already said in the same 6pt-spaced `HStack`.
    ///
    /// 🔴 THE DEFECT THIS EXISTS FOR IS A DUPLICATE, AND IT WAS THE WHOLE LINE.
    /// `EventCardView.topBar` drew `StatusBadge` on the left and
    /// ``suspendedSummary`` on the right, and `suspendedSummary` OPENS with
    /// ``suspendedLabel`` — the badge's exact four words. Measured on production
    /// 2026-09-16: of 1,788 events `status='suspended'` inside 30 days,
    /// **1,786 carry both scores null**, so the summary degenerates to the bare
    /// label and 99.9% of these cards said "No result reported · No result
    /// reported". Photographed on the Sports tab, MMA 15310788 (Hunt v Perea),
    /// `artifacts/native-189/02-sports.png`.
    ///
    /// The web card does not have this problem for a structural reason worth
    /// keeping in mind before "fixing" it there: `FeedCard.tsx` draws NO
    /// suspended badge at all, so its right-hand slot is the only statement and
    /// correctly carries the full sentence. Native's card family says the state
    /// in a chip (LIVE · FINAL · Settled · No result reported) and the detail on
    /// the right — so the chip keeps the words and this slot keeps the detail.
    /// That is the card's own grammar, not a third opinion about the state.
    ///
    /// The DATE is #6361's finding, built on native for the first time here. Web
    /// added it because an undated "No result reported" row sits directly above
    /// a sibling reading "Sep 13 FINAL" and a reader cannot age the result-less
    /// one. Identical on the phone, and the primitive is the same one the
    /// finished arm of this very slot already uses. live/048's refusal stands
    /// untouched: this is the PAST-TENSE date, never `formattedDateTime`'s
    /// "Today 7:00 PM", which would re-advertise a start time that has passed.
    ///
    /// Returns nil — the slot draws nothing — when we hold neither a score nor a
    /// date. The badge has already spoken; an empty slot beside it is quiet,
    /// where a second copy of the badge is noise.
    ///
    /// #9208 — a 0-0 beside a "Postponed"/"Canceled" badge is dropped for the
    /// reason given on ``suspendedSummary(away:home:authorityPeriod:)``.
    static func suspendedCardDetail(
        away: Int?, home: Int?, date: String?, authorityPeriod: String? = nil
    ) -> String? {
        let parts = [stoppageAwareScoreFragment(
            away: away, home: home, authorityPeriod: authorityPeriod), date]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// What the player-props card calls the number on each rung.
    ///
    /// #4018 / D120 — THE PROPS CARD IS THE THIRD CARD, AND IT WAS LEFT OUT ON
    /// PURPOSE UNTIL ALEX RULED. The other two cards printed a number the APP
    /// computes and labels as a forecast of the final, which is mechanically
    /// wrong once no final can arrive, so `canStillBeGraded` suppressed them.
    /// This card prints the MARKET's price for a prop — a real quote — so there
    /// is nothing false about the number and suppressing it would throw away the
    /// record. Only the CAPTION is wrong: "chance of hitting" is present tense
    /// over a game that stopped. Alex ruled option C (Thu 2026-09-10, via
    /// Fable-5): keep the numbers, change three words.
    ///
    /// It reads ``isSuspendedAndStarted`` and NOT ``isSuspended``, for #4021's
    /// reason: event 416569 sat at `status='suspended'` four days before kick-off,
    /// and captioning a fixture nobody has played "last quoted chance" is the same
    /// false settled claim one size smaller.
    ///
    /// 🔴 NOT TENSED BY THE FINISHED STATUS ALONE, and #6826 is the reason the
    /// third argument exists rather than a `!canStillBeGraded` widening. The
    /// original rule left a finished game on "chance of hitting" because on a
    /// final this card draws the actual value and a ✓/– beside every rung, so
    /// the caption reads as the historical quote it is. That premise is a claim
    /// about the RUNGS, not about the status — and on Manchester United 0–1
    /// Manchester City (15297724, FINAL, Sep 13) it is false: the served rungs
    /// carry `actual: null, hit: null`, so the card drew no value and no mark
    /// and captioned a frozen 99% "chance of hitting" four days after the
    /// whistle. So the predicate reads the premise directly — is there a
    /// verdict under this caption — instead of trusting the status to imply it.
    ///
    /// ``hasGradedRung`` IS SCOPED TO THE GROUP THE CAPTION SITS ON, not to the
    /// event, and that is measured rather than assumed. Across 6 finished
    /// events carrying priced prop groups (2026-09-17, `/api/events/{id}/
    /// game-markets`): 297 priced groups, 38 of them with no verdict on any
    /// rung — and 36 of those 38 sit on events that ALSO carry graded groups.
    /// An event-scoped predicate would therefore have repaired the 2 rungs of
    /// the filed specimen and left 95% of the class saying "chance of hitting"
    /// over a finished game with nothing beneath it. Five of the six events
    /// were mixed; only the filed soccer one was uniformly ungraded.
    ///
    /// A graded group is unchanged in every case: there the ✓/– marks carry the
    /// settled meaning exactly as the original note describes.
    ///
    /// **490: B (#14033, Alex Nov 30):** Present-tense threshold ladders read
    /// `"chance of at least"` (never `"chance of hitting"`), so the row reads as
    /// a sentence with its number (`"chance of at least 250"`).
    static func propsChanceCaption(
        _ status: String?,
        commenceTime: Date?,
        now: Date = Date(),
        hasGradedRung: Bool
    ) -> String {
        if isSuspendedAndStarted(status, commenceTime: commenceTime, now: now) {
            return "last quoted chance"
        }
        if isFinished(status) && !hasGradedRung {
            return "last quoted chance"
        }
        return "chance of at least"
    }

    /// Which grid section a status belongs to.
    ///
    /// `suspended` returns `.live` — not because the match is being played, but
    /// because the buckets answer "has this happened yet?" and the honest
    /// answer for a suspended row is the same as a live one: it started, it has
    /// not finished. The section TITLE distinguishes them (`liveSectionTitle`).
    enum Section {
        case live
        case finished
        case upcoming
    }

    static func section(_ status: String?) -> Section {
        if status == "live" || isSuspended(status) { return .live }
        if isFinished(status) { return .finished }
        return .upcoming
    }

    /// Backstop single-day bound when a source reported a resumable stoppage (#14134 / Rule 5).
    static let suspendedLiveBoundSeconds: TimeInterval = 6 * 3600

    /// #14177 (Decision 520: A + Fable call 67) — mirrors `SPORT_MAX_DURATIONS` in
    /// `backend/app/tasks/config.py` so silent games sit under "Live Now" for at most
    /// their sport's plausible length and then file under finished / leave My Stuff landing.
    static let sportMaxDurationHours: [String: Double] = [
        "tennis": 6.0,
        "basketball": 3.5,
        "baseball": 5.0,
        "americanfootball": 4.5,
        "icehockey": 3.5,
        "mma": 4.0,
        "boxing": 3.0,
        "golf": 8.0,
        "lacrosse": 3.0,
        "default": 4.0,
    ]

    static let silentCricketTestHours: Double = 132
    static let silentGolfHours: Double = 108
    static let sourceStoppageTennisHours: Double = 30
    static let sourceStoppageCricketOtherHours: Double = 12

    private static func sportMaxDurationPrefix(_ sportKey: String?) -> String {
        let normalized = (sportKey ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        if normalized.hasPrefix("americanfootball") { return "americanfootball" }
        if normalized.hasPrefix("icehockey") { return "icehockey" }
        if normalized.hasPrefix("basketball") { return "basketball" }
        if normalized.hasPrefix("baseball") { return "baseball" }
        if normalized.hasPrefix("tennis") { return "tennis" }
        if normalized.hasPrefix("mma") { return "mma" }
        if normalized.hasPrefix("boxing") { return "boxing" }
        if normalized.hasPrefix("golf") { return "golf" }
        if normalized.hasPrefix("lacrosse") { return "lacrosse" }
        return "default"
    }

    /// Longest plausible length (seconds) for a silent game with NO score-source stoppage word.
    static func silentLiveBoundSeconds(for sportKey: String?) -> TimeInterval {
        let normalized = (sportKey ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        if normalized.hasPrefix("cricket"), normalized.contains("test") {
            return silentCricketTestHours * 3600
        }
        if normalized.hasPrefix("golf") {
            return silentGolfHours * 3600
        }
        let key = sportMaxDurationPrefix(normalized)
        let hours = sportMaxDurationHours[key] ?? sportMaxDurationHours["default"] ?? 4.0
        return hours * 3600
    }

    /// Longest live-section length (seconds) when the score source reported a resumable stoppage (#14134 / Rule 5).
    static func sourceStoppageBoundSeconds(for sportKey: String?) -> TimeInterval {
        let normalized = (sportKey ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        if normalized.hasPrefix("cricket") {
            return (normalized.contains("test") ? silentCricketTestHours : sourceStoppageCricketOtherHours) * 3600
        }
        if normalized.hasPrefix("golf") {
            return silentGolfHours * 3600
        }
        if normalized.hasPrefix("tennis") {
            return sourceStoppageTennisHours * 3600
        }
        return max(suspendedLiveBoundSeconds, silentLiveBoundSeconds(for: normalized))
    }

    /// Per-sport live bound: uses ``sourceStoppageBoundSeconds(for:)`` when the score source
    /// reported a resumable stoppage, or ``silentLiveBoundSeconds(for:)`` for silent rows.
    static func suspendedLiveBoundSeconds(for sportKey: String?, authorityPeriod: String? = nil) -> TimeInterval {
        if authoritySourceStoppageLabel(authorityPeriod) != nil {
            return sourceStoppageBoundSeconds(for: sportKey)
        }
        return silentLiveBoundSeconds(for: sportKey)
    }

    /// True when the authority reported `Postponed` or `Canceled` on a suspended row,
    /// matching web's `#9265` rule so it files with finished outcomes instead of paused.
    static func isSuspendedWithAuthorityStoppage(_ status: String?, authorityPeriod: String?) -> Bool {
        isSuspended(status) && authorityStoppageLabel(authorityPeriod) != nil
    }

    /// Whether a `suspended` event has exceeded its plausible live horizon past its
    /// listed start without a final result, venue closure (`Ended · no winner`), or an
    /// explicit `Postponed`/`Canceled` authority stoppage word.
    static func isAgedOutSuspendedWithoutResult(
        _ status: String?,
        commenceTime: Date?,
        sportKey: String? = nil,
        venueClosedNoWinner: Bool? = nil,
        authorityPeriod: String? = nil,
        now: Date = Date()
    ) -> Bool {
        guard isSuspended(status) else { return false }
        if authorityStoppageLabel(authorityPeriod) != nil { return false }
        if showsVenueClosedNoWinner(
            status,
            venueSettled: nil,
            venueClosedNoWinner: venueClosedNoWinner,
            commenceTime: commenceTime,
            now: now
        ) {
            return false
        }
        guard let commenceTime else { return true }
        let bound = suspendedLiveBoundSeconds(for: sportKey, authorityPeriod: authorityPeriod)
        return now.timeIntervalSince(commenceTime) > bound
    }

    /// #14177 (520: A Rule 3) — true when a `suspended` row has started, carries NO
    /// score-source stoppage word, NO venue settlement/void, and is still inside its sport's
    /// plausible length: sits under "Live Now" and draws like a live game with no score.
    static func isSilentWithinLiveWindow(
        _ status: String?,
        commenceTime: Date?,
        sportKey: String? = nil,
        venueSettled: Bool? = nil,
        venueClosedNoWinner: Bool? = nil,
        authorityPeriod: String? = nil,
        now: Date = Date()
    ) -> Bool {
        guard isSuspendedAndStarted(status, commenceTime: commenceTime, now: now) else { return false }
        if authorityStoppageLabel(authorityPeriod) != nil { return false }
        if authoritySourceStoppageLabel(authorityPeriod) != nil { return false }
        if showsVenueSettledVerdict(status, venueSettled: venueSettled, commenceTime: commenceTime, now: now) {
            return false
        }
        if showsVenueClosedNoWinner(
            status,
            venueSettled: venueSettled,
            venueClosedNoWinner: venueClosedNoWinner,
            commenceTime: commenceTime,
            now: now
        ) {
            return false
        }
        guard let commenceTime else { return false }
        return now.timeIntervalSince(commenceTime) <= silentLiveBoundSeconds(for: sportKey)
    }

    /// True when the event is a started `suspended` fixture with no final result,
    /// no venue settlement/closure, no authority stoppage word, and outside its
    /// plausible live window (#14432 / 563: A — `"Ended · no result reported"`).
    static func isEndedWithoutResult(
        _ status: String?,
        commenceTime: Date?,
        sportKey: String? = nil,
        venueSettled: Bool? = nil,
        venueClosedNoWinner: Bool? = nil,
        authorityPeriod: String? = nil,
        now: Date = Date()
    ) -> Bool {
        guard !isFinished(status) else { return false }
        guard isSuspendedAndStarted(status, commenceTime: commenceTime, now: now) else { return false }
        if showsVenueSettledVerdict(status, venueSettled: venueSettled, commenceTime: commenceTime, now: now) {
            return false
        }
        if showsVenueClosedNoWinner(
            status,
            venueSettled: venueSettled,
            venueClosedNoWinner: venueClosedNoWinner,
            commenceTime: commenceTime,
            now: now
        ) {
            return false
        }
        if authorityStoppageLabel(authorityPeriod) != nil
            || authoritySourceStoppageLabel(authorityPeriod) != nil {
            return false
        }
        return !isSilentWithinLiveWindow(
            status,
            commenceTime: commenceTime,
            sportKey: sportKey,
            venueSettled: venueSettled,
            venueClosedNoWinner: venueClosedNoWinner,
            authorityPeriod: authorityPeriod,
            now: now
        )
    }

    /// #14177 (Decision 520: A Rule 1) — no section anywhere is named for paused games.
    static func liveSectionTitle(hasSuspended: Bool = false) -> String {
        _ = hasSuspended
        return "Live Now"
    }

    /// The line an event page prints where its market sections would have been.
    ///
    /// #3821 — THE SENTENCE IS TENSED, and it was written only for a game that
    /// had not started. On the FINAL Cardinals 10 — Rockies 8 (15305472) it read
    /// *"No prediction markets for this game YET"* under a hero saying
    /// `FINAL · Cardinals Win`, promising a market that can never arrive. That is
    /// #3465's defect exactly, one card lower on the same page: #3465 tensed the
    /// score chart's unit-mismatch note on the same question and this sentence
    /// was missed. Alex's standing ruling is that settled means settled, and it
    /// binds an empty state's copy as tightly as it binds a hero.
    ///
    /// 🔴 THE SETTLED LINE DELIBERATELY DOES NOT SAY WHY, and that is the whole
    /// of the wording decision. This empty state covers two populations that the
    /// view cannot tell apart: a game no venue ever listed, and — per
    /// `EventDetailView`'s own note on the branch (#1092) — "an aged-out closed
    /// game whose Kalshi/odds markets have expired". "No venue covered this game"
    /// is false for the second, which HAD markets that we no longer hold. So the
    /// settled reading drops the false promise and claims nothing in its place.
    /// Trading a sentence that is wrong for a sentence that is merely quiet is
    /// the trade; inventing a cause we did not measure would be a new #3821.
    ///
    /// Takes the raw status rather than a `settled` flag so the status test stays
    /// in this file. Every other reading of "is it over?" on native already comes
    /// from ``isFinished``, and a caller that computes the boolean itself is one
    /// more place the app can disagree with itself about what `closed` means.
    static func noGameMarketsLine(status: String?) -> String {
        isFinished(status)
            ? "No prediction markets for this game."
            : "No prediction markets for this game yet."
    }
}
