import SwiftUI

// MARK: - Sport Emoji (shared)

func sportEmoji(for sport: String?) -> String {
    switch sport?.lowercased().split(separator: "_").first.map(String.init) {
    case "basketball": return "🏀"
    case "football", "americanfootball": return "🏈"
    case "baseball": return "⚾"
    case "hockey", "icehockey": return "🏒"
    case "soccer": return "⚽"
    case "golf": return "⛳"
    case "mma", "boxing": return "🥊"
    case "tennis": return "🎾"
    case "cricket": return "🏏"
    case "motorsports": return "🏎"
    case "olympics": return "🏅"
    default: return "🍀"
    }
}

// MARK: - Event Card

struct NativeEventDiscoverCard: View {
    let event: FeedEventData
    let feedContext: String?
    let expandedContext: String?
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil
    var onContextExpand: (() -> Void)? = nil
    var onContextCollapse: (() -> Void)? = nil
    /// Fired when the reader taps the share icon — see the `ShareLink` below for
    /// why this is a simultaneous gesture and not a button action. #5525.
    var onShare: (() -> Void)? = nil
    /// #12616 (Ruling 191-A): defaults `true` so games in progress and finished
    /// games render the chart panel under the rows while scheduled games stay compact.
    var pictureVariant191Adopted: Bool = DiscoverSingleGameCard190C.defaultPictureVariant191Adopted
    /// Optional preloaded `/history` response for deterministic snapshot/unit tests.
    var chartHistory: EventHistoryResponse? = nil

    init(
        event: FeedEventData,
        feedContext: String?,
        expandedContext: String?,
        navigationPath: Binding<NavigationPath>,
        onOpen: (() -> Void)? = nil,
        onContextExpand: (() -> Void)? = nil,
        onContextCollapse: (() -> Void)? = nil,
        onShare: (() -> Void)? = nil,
        pictureVariant191Adopted: Bool = DiscoverSingleGameCard190C.defaultPictureVariant191Adopted,
        chartHistory: EventHistoryResponse? = nil
    ) {
        var reading = event
        reading.currentOdds = CompactGameCard12616.currentOddsForCard(event)
        self.event = reading
        self.feedContext = feedContext
        self.expandedContext = expandedContext
        self._navigationPath = navigationPath
        self.onOpen = onOpen
        self.onContextExpand = onContextExpand
        self.onContextCollapse = onContextCollapse
        self.onShare = onShare
        self.pictureVariant191Adopted = pictureVariant191Adopted
        self.chartHistory = chartHistory
    }

    /// #8144 — the status column between the crests is sized against the strings
    /// THIS card draws at THIS text size, so both of these are inputs to a layout
    /// decision rather than decoration. See `GameCardStatusColumn`.
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.discoverCardLikeAction420D) private var likeAction
    @Environment(\.accessibilityDifferentiateWithoutColor) private var accessibilityDifferentiateWithoutColor
    @ScaledMetric(relativeTo: .subheadline) private var shareIconSizeAX: CGFloat = 15
    @ObservedObject var clock = MinuteClock.shared
    @State private var heroContentWidth: Double = 0

    /// This card's slate/blue defaults are where `ProbabilityBarPalette`'s came
    /// from — it was the one card that already used a *pair* rather than one
    /// colour twice, so the palette adopts its values and Discover looks
    /// unchanged. What it gains is the collision arm: two crests that do not
    /// read apart (or one crest sitting on this card's own default) no longer
    /// produce a flat bar. #2902.
    /// #7036 — the palette's contract is that the two sides read apart from EACH
    /// OTHER; nothing in it makes either side read against the white card. This
    /// card paints both win-probability percentages as text in these colours
    /// (and, in the collapsed one-number branch, the side's NAME as well), so a
    /// club storing `#ffffff` put its number on Discover — the app's default
    /// landing surface — in white on white. `TeamTextContrast` reports a colour
    /// under the WCAG floor as absent, so the palette's existing
    /// default-and-ladder path runs and the pair contract is re-derived rather
    /// than bypassed.
    ///
    /// Exposed rather than `private` because the floor's WIRING is the part no
    /// unit test of the helper can see: a revert to
    /// `ProbabilityBarPalette.colors(awayHex:homeHex:)` compiles, renders and
    /// leaves every contrast test green. A test drives this on a real payload.
    var barColorHexes: (away: String, home: String) {
        barColorHexes(for: .light)
    }

    func barColorHexes(for scheme: ColorScheme) -> (away: String, home: String) {
        if scheme == .dark {
            return TeamTextContrast.darkSurfaceColorHexes(
                awayHex: event.awayTeamData?.primaryColor,
                homeHex: event.homeTeamData?.primaryColor,
                awaySecondaryHex: event.awayTeamData?.secondaryColor,
                homeSecondaryHex: event.homeTeamData?.secondaryColor
            )
        }
        return TeamTextContrast.cardColorHexes(
            awayHex: event.awayTeamData?.primaryColor,
            homeHex: event.homeTeamData?.primaryColor,
            awaySecondaryHex: event.awayTeamData?.secondaryColor
        )
    }

    private var barColors: (away: Color, home: Color) {
        let hexes = barColorHexes(for: colorScheme)
        return (Color(hex: hexes.away), Color(hex: hexes.home))
    }

    private var awayColor: Color { barColors.away }

    private var homeColor: Color { barColors.home }

    private var sportKey: String {
        event.sport?.split(separator: "_").first.map(String.init)?.lowercased() ?? "sports"
    }

    private var gradient: (Color, Color) {
        sportCategoryGradients[sportKey] ?? sportDefaultGradient
    }

    private var silentWithinLive: Bool {
        EventState.isSilentWithinLiveWindow(
            event.status,
            commenceTime: event.commenceTime?.asDate,
            sportKey: event.sport,
            venueClosedNoWinner: event.venueClosedNoWinner,
            authorityPeriod: event.espn?.period,
            now: clock.now
        )
    }

    private var sourceStoppage: String? {
        EventState.authoritySourceStoppageLabel(event.espn?.period)
    }

    private var isLive: Bool {
        event.status == "live" || silentWithinLive
    }

    private var isDone: Bool {
        EventState.isFinished(event.status)
    }

    /// #11296 — on a final, the sportsbooks' last pair before the scheduled
    /// start, by the same rule as the Sports card (`EventCardView`). Nil draws
    /// nothing. Internal so the suite reaches the wiring.
    var finalForecast11296: FinalForecastComparison11296.Comparison? {
        guard isDone else { return nil }
        return FinalForecastComparison11296.resolve(
            sport: event.sport, status: event.status,
            homeScore: event.homeScore, awayScore: event.awayScore,
            actualPeriod: FinalForecastComparison11296.actualPeriod(
                sport: event.sport, servedFinalScorePeriod: event.finalScorePeriod),
            projection: event.pregameProjection)
    }

    /// #2920 — on a live game, the producer's marked in-play pair, by the same
    /// rule as the Sports card (`EventCardView`). Nil draws nothing. Internal so
    /// the suite reaches the wiring.
    var liveProjectedFinal2920: LiveProjectedFinalAdmission2920.Printed? {
        guard isLive, !isSuspended, !silentWithinLive else { return nil }
        return LiveProjectedFinal2920.card(event)
    }

    /// The card's team line, for every state of the game (#5538).
    ///
    /// This used to read `"\(away) \(isDone ? "" : "@") \(home)"`. Dropping the
    /// "@" once a game is over is a defensible intent — the score is right
    /// there — but the two spaces live OUTSIDE the interpolation, so a finished
    /// card rendered `"Away" + " " + "" + " " + "Home"`: a double space and no
    /// relationship word at all. "Seattle Mariners  Athletics". Overnight and
    /// every morning most of the feed is finished games, so that was the
    /// MAJORITY state of this card, not an edge case.
    ///
    /// It is now unconditional, which is also the parity fix: the web twin
    /// (`frontend/components/discover/EventCard.tsx`) prints `{away} @ {home}`
    /// with no finished/live branch at all, and standing notice 35 says a match
    /// card is the same component everywhere. Away-at-home is true whether or
    /// not the game has ended, so there was never a second reading to serve.
    ///
    /// Static and internal so the contract is testable without rendering a
    /// SwiftUI view — the same shape `DiscoverView.applyDismissFloor` uses.
    static func matchTitle(away: String, home: String) -> String {
        "\(away) @ \(home)"
    }

    /// #11325 — the title's line cap; nil is no cap.
    ///
    /// On a finished card the score lives in the hero, whose names truncate,
    /// so this title is the one place the reader learns who played. At AX5 the
    /// two-line cap cut it to "Washing-/ton Com…" (320pt) and to a partial
    /// "Commanders" (393pt). A finished card at an accessibility size drops
    /// the cap so both full names print above the forecast line; every other
    /// card keeps its two lines (`FinishedCardAccessibility11325`).
    static func matchTitleLineLimit(isDone: Bool, typeSize: DynamicTypeSize) -> Int? {
        FinishedCardAccessibility11325.applies(isFinished: isDone, typeSize: typeSize) ? nil : 2
    }

    /// live/048 + CERT-786. The `statusText` default arm below is the literal
    /// string "vs" — the pregame reading — so a suspended match printed the
    /// crest strip of a game that has not started, on the app's default screen.
    /// #4021 — and the CLOCK is part of the test, for the same reason the
    /// comment above gives: the default arm is the pregame reading. Event 416569
    /// carried `status='suspended'` four days BEFORE kick-off, and without this
    /// the app's default screen would answer that with "No result reported"
    /// instead of the "vs" that is actually true. Found by the discovery scan in
    /// `eventStatusSingleSource.test.ts`, not by hand.
    private var isSuspended: Bool {
        !silentWithinLive && EventState.isSuspendedAndStarted(
            event.status, commenceTime: event.commenceTime?.asDate, now: clock.now)
    }

    /// #14177 (520: A + call 67) — prints called-off word ("POSTPONED"/"CANCELED"),
    /// source-reported stoppage ("PAUSED", "RAIN DELAY", "STUMPS"), or "ENDED" —
    /// NEVER "PAUSED" on a silent game.
    private var suspendedCornerWord: String {
        if let calledOff = EventState.authorityStoppageLabel(event.espn?.period) {
            return calledOff.uppercased()
        }
        if let sourceStoppage {
            return sourceStoppage.uppercased()
        }
        return "ENDED"
    }

    private var closedNoWinner: Bool {
        EventState.showsVenueClosedNoWinner(
            event.status, venueSettled: nil,
            venueClosedNoWinner: event.venueClosedNoWinner,
            commenceTime: event.commenceTime?.asDate)
    }

    private var sportLabel: String {
        sportCategoryDisplayName(event.sportName ?? event.sport).uppercased()
    }

    private var statusText: String {
        if isLive {
            return silentWithinLive ? "LIVE" : (sourceStoppage ?? event.espn?.period ?? "LIVE")
        }
        if isDone {
            if let a = event.awayScore, let h = event.homeScore {
                return "\(a) - \(h)"
            }
            return "Final"
        }
        if closedNoWinner { return "Ended" }
        if isSuspended {
            return EventState.authorityStoppageLabel(event.espn?.period) ?? sourceStoppage ?? ""
        }
        return "vs"
    }

    private var contextText: String? {
        // Direction 199 + Ruling 204-C: during and after a game, print no grey
        // sentence under the card; before a game, keep a real non-records reason.
        guard !isLive, !isDone, !isSuspended else { return nil }
        if let cleaned = CompactGameCard12616.sanitizedReason(feedContext) { return cleaned }
        if let cleaned = CompactGameCard12616.sanitizedReason(event.highlight?.label) { return cleaned }
        if let ei = event.ei, let score = ei.score, score >= 60, let label = ei.label {
            return "Excitement Index \(score): \(label)"
        }
        return nil
    }

    private var prematch: PrematchReading? {
        PrematchReading.resolve(prematch: event.prematchOdds, opening: event.openingOdds)
    }

    private var discoverLiveSidePregame12616: (away: String?, home: String?, draw: String?) {
        guard isLive, !isSuspended,
              !EventCardView.EventCardFooter.reasonStatesTheOpening(contextText) else {
            return (nil, nil, nil)
        }
        return CompactGameCard12616.liveSidePregameLabels(event: event, prematch: prematch)
    }

    private var showsDiscoverInlinePregame12616: Bool {
        let labels = discoverLiveSidePregame12616
        guard labels.away != nil || labels.home != nil else { return false }
        return CompactGameCard12616.liveInlinePregameFits(
            awayShortName: cardSides.away,
            homeShortName: cardSides.home,
            typeSize: dynamicTypeSize
        )
    }

    private var shareURL: URL {
        URL(string: eventShareURL(event.id, style: .nativeCard)) ?? bainLuckFallbackURL
    }

    private var shareMessage: String {
        // #4306 — the same `duelPercents` call the card body makes, so the
        // sentence a reader shares carries the two integers they were looking
        // at. Rounding here independently would print a share that disagrees
        // with its own card by a point.
        let duel = duelPercents(
            away: event.currentOdds?.awayProbability,
            home: event.currentOdds?.homeProbability,
            servedAway: event.currentOdds?.awayRenderedPercent,
            servedHome: event.currentOdds?.homeRenderedPercent
        )
        // #5363 — the sentence LEAVES THE APP, so it is the last place a
        // complement may be quoted. On a draw-priced sport the away percent is
        // withheld, which makes this half a duel — and `eventShareMessage`
        // already answers that with the bare fixture and no numbers ("no price
        // is not a price"). Deliberately NOT a new one-sided sentence form: the
        // share's stated job is to mirror a card a reader can check it against,
        // and "Boca 68%" with no second number reads, out of context in someone
        // else's chat, as the pair it is not.
        let awayPercent = DrawPricedWinner.sportPricesADraw(event.sport) ? nil : duel[0]
        return eventShareMessage(
            away: event.awayTeam,
            home: event.homeTeam,
            awayPercent: awayPercent,
            homePercent: duel[1]
        )
    }

    var usesPictureLayout190C: Bool {
        DiscoverSingleGameCard190C.usesPictureLayout(
            event: event,
            prematch: prematch,
            pictureVariant191Adopted: pictureVariant191Adopted
        )
    }

    var body: some View {
        DiscoverCompactSingleGameCard190CView(
            event: event,
            prematch: prematch,
            awayColor: awayColor,
            homeColor: homeColor,
            usesPictureLayout191A: usesPictureLayout190C,
            preloadedChartHistory: chartHistory,
            projectionAndSuspendedLines: { discoverProjectionAndSuspendedLines },
            footerRow: { discoverFooterRow }
        )
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color.barTrack.opacity(0.55), lineWidth: 0.5))
        .shadow(color: .black.opacity(0.07), radius: 12, x: 0, y: 5)
        .contentShape(Rectangle())
        .onTapGesture {
            navigationPath.append(Route.eventDetail(id: event.id))
            onOpen?()
        }
        // The card opens on `.onTapGesture`, not a Button or a NavigationLink,
        // so it carries no trait a tap-driven test can find it by: in the
        // accessibility tree it is an unnamed `Other` among ~40 of them. A test
        // that instead located it by some label inside it ("the element holding
        // a StaticText with ' @ '") would be keyed on the card's COPY, so a
        // formatting ship would red the navigation journey.
        //
        // `.contain` is load-bearing and was MEASURED, not assumed. An
        // identifier on its own INHERITS down to every leaf in the subtree, so
        // one card became 20-odd matching elements and the query's `.firstMatch`
        // resolved to whichever leaf came first — on a live feed, the ⚾ emoji, a
        // 104pt-wide StaticText. Tapping it still worked (the gesture bubbles),
        // which is the trap: the navigation test passed while the SWIPE test
        // failed, because a 104pt element cannot be dragged the 120pt
        // `DiscoverSwipeState.commitDistance` needs, and the count-the-cards
        // assertions were counting leaves (48 of them across the page).
        //
        // `.contain` makes the card one accessibility CONTAINER, so the
        // identifier lands once, on an element with the card's own frame. It
        // does not hide or merge the children — a VoiceOver reader still hears
        // every label in the same order; the card is additionally navigable as
        // the group it visually already is.
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(Self.tapTargetIdentifier)
    }

    @ViewBuilder
    private var discoverProjectionAndSuspendedLines: some View {
        // #11296 — the final score is above; the forecast before it is one
        // quiet line here, in the card's team order.
        // Ruling 204-C: during a live game, `Proj.` is a column (`Score · Proj. · Now`)
        // and the card prints no grey line.
        if let finalForecast = finalForecast11296 {
            FinalForecastLine11296(
                comparison: finalForecast, awayName: event.awayTeam, homeName: event.homeTeam)
        }

        // live/048 — the shared summary, in the slot the settled card
        // uses for its result. Same string the web Discover card
        // prints for the same row.
        if isSuspended {
            Text(closedNoWinner
                 ? EventState.venueClosedNoWinnerLabel
                 : EventState.suspendedSummary(
                    away: event.awayScore, home: event.homeScore,
                    authorityPeriod: event.espn?.period))
                .font(.caption2.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder
    private var discoverFooterRow: some View {
        VStack(alignment: .leading, spacing: 8) {
            GameCardTeamFollowBar295A(event: event)

            // Context text + footer (#10373 — share button rides the caption row).
            if let contextText {
                if dynamicTypeSize.isAccessibilitySize {
                    contextCaption(contextText)
                    HStack {
                        Spacer()
                        footerMarks
                    }
                } else {
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .center, spacing: 8) {
                            contextCaption(contextText)
                            Spacer(minLength: 4)
                            footerMarks
                        }
                        VStack(alignment: .leading, spacing: 8) {
                            contextCaption(contextText)
                            HStack {
                                Spacer()
                                footerMarks
                            }
                        }
                    }
                }
            } else {
                HStack {
                    Spacer()
                    footerMarks
                }
            }
        }
    }

    private var pictureCardBody: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Hero section with gradient background (#2095 / #7074, third instance).
            heroContent
                .padding(14)
                .frame(
                    maxWidth: .infinity,
                    minHeight: EventHero.discoverCardMinimumHeight
                )
                .background { heroBackground }
                .clipShape(UnevenRoundedRectangle(topLeadingRadius: 18, topTrailingRadius: 18))

            // Bottom section
            VStack(alignment: .leading, spacing: 12) {
                // Team names
                Text(NativeEventDiscoverCard.matchTitle(away: event.awayTeam, home: event.homeTeam))
                    .font(.headline.weight(.bold))
                    .lineLimit(NativeEventDiscoverCard.matchTitleLineLimit(
                        isDone: isDone, typeSize: dynamicTypeSize))
                    .fixedSize(horizontal: false, vertical: true)

                discoverProjectionAndSuspendedLines

                // Probability bar — hidden once the game is done: a settled
                // game's "Win Probability" is stale/meaningless (the result is
                // the final score shown above), so we never surface a live-looking
                // split on a FINAL card (Queue #238 settled-state honesty).
                // live/048 — `!isSuspended` for the same honesty reason as
                // `!isDone`: the split would be the last live blend on a match
                // nothing is reporting on, drawn as a current read.
                //
                // #5363 — THE PAIR RULE, and this strip is a genuine two-slot
                // surface, so `printablePair` is the right question: its
                // two-way behaviour ("no away price ⇒ no strip") is exactly the
                // guard that stood here before, and its draw-priced answer
                // withholds the away slot. On soccer the away figure is
                // `1 − P(home)` = *away win **or** draw*, so the strip printed a
                // pair summing to 100 on a match that can be drawn.
                if !isDone, !isSuspended,
                   let printable = DrawPricedWinner.printablePair(
                       away: event.currentOdds?.awayProbability,
                       home: event.currentOdds?.homeProbability,
                       sport: event.sport) {
                    let homeProbability = printable.home
                    // UX-P114 — these two are two sides of ONE question (the feed
                    // derives away as `1 - home`), so they are decided together or
                    // they sum to 101. Measured 2026-08-21: 34 of 414 live/upcoming
                    // events printed 101 here, always 101 and never 99. The server
                    // decides it; `renderedDuelPercents` is the fallback for a
                    // cached or pre-deploy payload, driven by the same contract
                    // table so it cannot answer differently.
                    //
                    // #2279 — BOTH SERVED OR NEITHER, and `duelPercents` is where
                    // that is decided. This site used to coalesce per side, so a
                    // payload carrying one field and not the other printed a
                    // served value beside a derived one and summed to 101 again.
                    // Both probabilities above come from `currentOdds`, so the
                    // served pair describes exactly the pair being drawn.
                    let duel = duelPercents(
                        away: printable.away ?? (1 - homeProbability),
                        home: homeProbability,
                        servedAway: event.currentOdds?.awayRenderedPercent,
                        servedHome: event.currentOdds?.homeRenderedPercent
                    )
                    let awayPct = duel[0]
                    let homePct = duel[1]
                    // #8258 — at an accessibility text size the label sat between
                    // two `.title3` numerals and was squeezed into whatever width
                    // they left, so it broke mid-word ("Probabili-" / "ty") and
                    // each `%` fell onto its own line. There the label takes its
                    // own full-width line above the numbers, and the numbers keep
                    // their whole width. Below accessibility sizes the row is
                    // unchanged.
                    let labelOnOwnLine = dynamicTypeSize.isAccessibilitySize
                    VStack(spacing: 6) {
                        if labelOnOwnLine {
                            winProbabilityLabel
                                .multilineTextAlignment(printable.away == nil ? .leading : .center)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(
                                    maxWidth: .infinity,
                                    alignment: printable.away == nil ? .leading : .center)
                        }
                        HStack {
                            if let awayProbability = printable.away {
                                Text(formatProbability(awayProbability, renderedPercent: awayPct))
                                    .font(.title3.weight(.black).monospacedDigit())
                                    .lineLimit(1)
                                    .fixedSize()
                                    .foregroundStyle(awayColor)
                                    .accessibilityLabel(spokenProbabilityText(formatProbability(awayProbability, renderedPercent: awayPct)))
                                Spacer()
                                if !labelOnOwnLine {
                                    winProbabilityLabel
                                    Spacer()
                                }
                                Text(formatProbability(homeProbability, renderedPercent: homePct))
                                    .font(.title3.weight(.black).monospacedDigit())
                                    .lineLimit(1)
                                    .fixedSize()
                                    .foregroundStyle(homeColor)
                                    .accessibilityLabel(spokenProbabilityText(formatProbability(homeProbability, renderedPercent: homePct)))
                            } else {
                                // #5363 — the strip has collapsed to ONE number,
                                // and a lone number in a slot a reader learned to
                                // read positionally belongs to neither side. So
                                // it is NAMED, exactly as the event page's hero
                                // names its survivor, using the short name the
                                // crests above already carry (#3430 — the pair
                                // decides it, so both sides never read "Tigers").
                                //
                                // Rounded plainly, not through `duelPercents`:
                                // that contract's job is to stop a PAIR summing
                                // to 101, and its answer for one side can be
                                // `100 − other` — a number about the complement
                                // this branch exists to refuse.
                                if !labelOnOwnLine {
                                    winProbabilityLabel
                                }
                                Spacer()
                                Text(cardSides.home)
                                    .font(.caption2.weight(.bold))
                                    .lineLimit(1)
                                    .foregroundStyle(homeColor)
                                Text(formatProbability(homeProbability))
                                    .font(.title3.weight(.black).monospacedDigit())
                                    .lineLimit(1)
                                    .fixedSize()
                                    .foregroundStyle(homeColor)
                                    .accessibilityLabel(spokenProbabilityText(formatProbability(homeProbability)))
                                discoverInlinePregameLabel(discoverLiveSidePregame12616.home)
                            }
                        }
                        if printable.away != nil,
                           discoverLiveSidePregame12616.away != nil || discoverLiveSidePregame12616.home != nil {
                            HStack {
                                if let awayPre = discoverLiveSidePregame12616.away {
                                    Text(awayPre)
                                        .font(.caption2.monospacedDigit())
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .lineLimit(1)
                                        .fixedSize(horizontal: true, vertical: false)
                                        .accessibilityLabel(spokenProbabilityText(awayPre))
                                }
                                Spacer()
                                Text("Pregame")
                                    .font(.caption2)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)
                                Spacer()
                                if let homePre = discoverLiveSidePregame12616.home {
                                    Text(homePre)
                                        .font(.caption2.monospacedDigit())
                                        .foregroundStyle(DS.textSecondaryReadable)
                                        .lineLimit(1)
                                        .fixedSize(horizontal: true, vertical: false)
                                        .accessibilityLabel(spokenProbabilityText(homePre))
                                }
                            }
                        }
                        probabilityBar(
                            awayProbability: printable.away ?? (1 - homeProbability),
                            homeProbability: homeProbability,
                            drawProbability: CompactGameCard12616.hasExplicitThreeWayCurrent(event)
                                ? event.currentOdds?.drawProbability
                                : nil,
                            awayIsWithheld: printable.away == nil
                        )
                        .accessibilityHidden(true)
                    }
                }

                discoverFooterRow
            }
            .padding(14)
        }
    }

    /// How a tap-driven test finds this card. See the `onTapGesture` above.
    static let tapTargetIdentifier = "discover-card-event"

    @ViewBuilder
    private func discoverInlinePregameLabel(_ text: String?) -> some View {
        if showsDiscoverInlinePregame12616, let text {
            Text("\(text) pregame")
                .font(.caption2.monospacedDigit())
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
                .accessibilityLabel("\(spokenProbabilityText(text)) pregame")
        }
    }

    private func contextCaption(_ text: String) -> some View {
        ExpandableNativeContextText(
            text: text,
            expandedText: CompactGameCard12616.sanitizedReason(expandedContext),
            font: .caption,
            onExpand: onContextExpand,
            onCollapse: onContextCollapse
        )
    }

    /// Ruling 182-A — game cards remove signal bars; `footerMarks` holds the
    /// Like heart (#13769), bookmark pin and share buttons and still rides the caption's row (#10373).
    private var footerMarks: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                if let likeAction {
                    DiscoverLikeButton420D(isLiked: likeAction.isLiked, action: likeAction.onToggle)
                }
                eventPinShareControls
            }

            VStack(alignment: .trailing, spacing: 6) {
                if let likeAction {
                    DiscoverLikeButton420D(isLiked: likeAction.isLiked, action: likeAction.onToggle)
                }
                eventPinShareControls
            }
        }
    }

    private var eventPinShareControls: some View {
        HStack(spacing: 4) {
            PinButton(type: "event", id: event.id)
                .fixedSize(horizontal: true, vertical: false)

            ShareLink(
                item: shareURL,
                subject: Text("\(event.awayTeam) vs \(event.homeTeam)"),
                message: Text(shareMessage)
            ) {
                Image(systemName: "square.and.arrow.up")
                    .font(
                        dynamicTypeSize.isAccessibilitySize
                            ? .system(size: min(shareIconSizeAX, 22), weight: .medium)
                            : .subheadline.weight(.medium)
                    )
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(8)
                    .background(Color.secondary.opacity(0.10), in: Circle())
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Circle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Share")
            .recordsShareOpened { onShare?() }
            .contextMenu {
                Button(action: copyShareImage) {
                    Label("Copy Image", systemImage: "doc.on.doc")
                }

                #if os(iOS)
                Button(action: saveShareImage) {
                    Label("Save Image", systemImage: "square.and.arrow.down")
                }
                #endif
            }
        }
    }

    /// #3430 — the card draws BOTH competitors side by side, so their labels
    /// are resolved together and handed in. Deriving each from its own name
    /// inside this function is what let the two sides print the same word.
    private var cardSides: (away: String, home: String) {
        TeamShortName.shortPair(
            away: event.awayTeam, home: event.homeTeam, sportKey: event.sport
        )
    }

    /// #10714 — a tile that spells a result word ("Learner Tien" `TIE`, "Dallas
    /// Wings" `WIN`) is re-lettered (`LT`, `DW`); every other badge is the pair's.
    /// `event.sport` reaches only the re-lettering, so a person gets first and last
    /// initial; the pair itself is asked exactly as before.
    private var cardBadges: (away: String, home: String) {
        Self.cardBadges(
            away: event.awayTeam,
            home: event.homeTeam,
            awayServed: event.awayTeamData?.abbreviation,
            homeServed: event.homeTeamData?.abbreviation,
            sportKey: event.sport
        )
    }

    static func cardBadges(
        away: String,
        home: String,
        awayServed: String? = nil,
        homeServed: String? = nil,
        sportKey: String?
    ) -> (away: String, home: String) {
        let pair = TeamShortName.abbreviationPair(
            away: away,
            home: home,
            awayServed: awayServed,
            homeServed: homeServed,
            sportKey: TeamShortName.isCollegeSport(sportKey: sportKey) ? sportKey : nil
        )
        return (
            TeamShortName.refusingResultWord(pair.away, name: away, sportKey: sportKey),
            TeamShortName.refusingResultWord(pair.home, name: home, sportKey: sportKey)
        )
    }

    /// The avatar decision for one side, exposed so the suite can pin the WIRING
    /// and not merely the ladder: a correct ladder that this card does not call is
    /// invisible from the outside, which is the shape #2977 actually was.
    ///
    /// `event.sport` deliberately, NOT this view's own `sportKey` — that one is the
    /// first component only ("baseball"), and the ladder's flag rung matches on the
    /// whole key ("soccer_fifa_world_cup").
    func avatarSlot(home: Bool) -> TeamAvatarSlot {
        teamAvatarSlot(
            avatar: event.avatar(home: home),
            teamName: home ? event.homeTeam : event.awayTeam,
            sportKey: event.sport
        )
    }

    /// The consolation prize: the team's colour, wearing its abbreviation.
    private func badgeTile(badge: String, color: Color) -> some View {
        RoundedRectangle(cornerRadius: 12)
            .fill(color)
            .frame(width: 52, height: 52)
            .overlay(
                Text(badge)
                    .font(.caption.weight(.heavy))
                    .foregroundStyle(.white)
            )
    }

    // MARK: - The hero (#2095 / #7074, third instance)

    /// What the hero draws BEHIND its content, as a background rather than a
    /// sibling with a height of its own. See `EventHero` for the measurement
    /// that made this a floor.
    private var heroBackground: some View {
        LinearGradient(
            colors: [gradient.0, gradient.1],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
        .overlay(
            // Decorative watermark at 0.08 opacity — never read, so it is
            // deliberately NOT ramped (#1772). Scaling it would move a
            // background glyph behind live text for no legibility gain. The
            // census guard exempts exactly this line.
            Text(sportEmoji(for: event.sport))
                .font(.system(size: 96))
                .opacity(0.08)
        )
    }

    /// The hero's own content: the chip row that #2095 is about, and the
    /// matchup beneath it. `Spacer(minLength: 10)` is what spends the floor —
    /// at default type it pushes the matchup to the bottom of the 160pt the
    /// card has always drawn; when the content needs more than 160 it collapses
    /// to its minimum and the hero grows instead of cutting the chip off.
    private var heroContent: some View {
        VStack(spacing: 0) {
            // Top row: Ruling 182-A — plain text for league, scheduled time
            // (date when days away, countdown inside the last hour), finished
            // date, and stoppage; a capsule is ONLY for live status.
            HStack {
                Text(sportLabel)
                    .font(.caption2.weight(.heavy))
                    .tracking(0.8)
                    .foregroundStyle(.white.opacity(0.85))

                Spacer()

                if isLive {
                    HStack(spacing: 4) {
                        Circle()
                            .fill(.white)
                            .frame(width: 5, height: 5)
                        Text(silentWithinLive ? "LIVE" : (sourceStoppage?.uppercased() ?? "LIVE"))
                            .font(.caption2.weight(.heavy))
                    }
                    .foregroundStyle(.white)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Color.red.opacity(0.85), in: Capsule())
                } else if isDone {
                    Text(StatusBadge.finishedGameCardTimeText(
                        commenceTime: event.commenceTime,
                        now: clock.now))
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.white.opacity(0.85))
                } else if isSuspended {
                    Text(closedNoWinner ? "ENDED" : suspendedCornerWord)
                        .font(.caption2.weight(.heavy))
                        .foregroundStyle(.white.opacity(0.85))
                } else if let scheduledWhen = StatusBadge.scheduledGameCardTimeText(
                    commenceTime: event.commenceTime,
                    startIsTbd: event.startIsTbd == true,
                    now: clock.now) {
                    Text(scheduledWhen)
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.white.opacity(0.85))
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 10)

            // Matchup row. #8144 — the status between the crests used to be
            // `.frame(width: 50)`, "sized for Q3", which `Bottom 6th` overran at
            // the DEFAULT text size and shredded to one letter per line at the
            // largest. It is now sized to its own ink, and it sits between the
            // crests only while it fits there on one line — past that the row
            // reflows and it takes its own line underneath. `GameCardStatusColumn`
            // takes that decision from the strings this card is about to draw.
            VStack(spacing: GameCardStatusColumn.stackedLineSpacing) {
                HStack(alignment: .center, spacing: 0) {
                    heroTeam(
                        label: cardSides.away, badge: cardBadges.away,
                        slot: avatarSlot(home: false),
                        color: awayColor,
                        score: silentWithinLive ? nil : event.awayScore,
                        alignment: .leading
                    )

                    if case let .inline(statusWidth) = statusLayout {
                        statusLabel(maximumLines: GameCardStatusColumn.maximumInlineStatusLines)
                            .frame(width: statusWidth)
                    }

                    heroTeam(
                        label: cardSides.home, badge: cardBadges.home,
                        slot: avatarSlot(home: true),
                        color: homeColor,
                        score: silentWithinLive ? nil : event.homeScore,
                        alignment: .trailing
                    )
                }

                if statusLayout == .stacked {
                    statusLabel(maximumLines: GameCardStatusColumn.maximumStackedStatusLines)
                        .frame(maxWidth: .infinity)
                }
            }
        }
        // #8144 — the hero's own content width, measured rather than derived from
        // the screen: a card's width is a layout outcome (the feed's padding, an
        // iPad column, Stage Manager) and recomputing it from a screen size would
        // assert a layout instead of reading one. `.padding(14)` is applied
        // OUTSIDE this view, so this geometry is already the content box.
        .background(
            GeometryReader { geo in
                Color.clear.preference(
                    key: HeroContentWidthKey.self, value: geo.size.width)
            }
        )
        .onPreferenceChange(HeroContentWidthKey.self) { width in
            heroContentWidth = width
        }
    }

    /// #8144 — ONE status label, in one face, wherever the row decides to put it.
    /// Two copies would become two faces the first time either was edited, and
    /// `GameCardStatusColumn.statusFont` measures exactly this one — a model
    /// sizing a column against a font the view does not draw is the #4107 trap.
    private func statusLabel(maximumLines: Int) -> some View {
        Text(statusText)
            .font((isLive ? Font.caption2 : Font.footnote).weight(.heavy).monospacedDigit())
            .foregroundStyle(.white.opacity(0.7))
            .multilineTextAlignment(.center)
            .lineLimit(maximumLines)
            // #3966 — `lineLimit` alone still truncates when a parent proposes
            // one line's height. The pair is load-bearing together.
            .fixedSize(horizontal: false, vertical: true)
    }

    /// #8258 — one label for both strip shapes, so the inline and own-line
    /// placements cannot drift apart in wording or style.
    private var winProbabilityLabel: some View {
        Text("Win Probability")
            .font(.caption2.weight(.medium))
            .foregroundStyle(DS.textSecondaryReadable)
    }

    private var statusLayout: GameCardStatusColumn.Layout {
        GameCardStatusColumn.layout(
            statusText: statusText,
            isLive: isLive,
            scores: silentWithinLive ? [] : [event.awayScore, event.homeScore].compactMap { $0 }.map(String.init),
            availableWidth: heroContentWidth,
            typeSize: dynamicTypeSize
        )
    }

    private func heroTeam(
        label: String,
        badge: String,
        slot: TeamAvatarSlot,
        color: Color,
        score: Int?,
        alignment: HorizontalAlignment
    ) -> some View {
        VStack(spacing: 6) {
            switch slot {
            case let .image(url, isPhotograph):
                AsyncImage(url: url) { phase in
                    if let img = phase.image {
                        // A crest is shown whole; a headshot fills the slot and is
                        // cropped, because a portrait scaled to FIT a square becomes a
                        // sliver (see `ParticipantAvatar.isPhotograph`).
                        img.resizable()
                            .aspectRatio(contentMode: isPhotograph ? .fill : .fit)
                            .frame(width: 52, height: 52)
                            .clipShape(RoundedRectangle(cornerRadius: isPhotograph ? 12 : 0, style: .continuous))
                    } else if phase.error != nil {
                        // A url that 404s used to leave a 52pt hole with a shadow on
                        // it: `placeholder:` is the FAILURE state as well as the
                        // loading one, so the card drew nothing at all. The tile at
                        // least names the team.
                        badgeTile(badge: badge, color: color)
                    } else {
                        // Loading: hold the space so the row does not jump.
                        Color.clear.frame(width: 52, height: 52)
                    }
                }
                .shadow(color: .black.opacity(0.3), radius: 6, x: 0, y: 2)
            case .tile:
                badgeTile(badge: badge, color: color)
                    .shadow(color: .black.opacity(0.3), radius: 6, x: 0, y: 2)
            }

            Text(label)
                .font(.caption.weight(.bold))
                .foregroundStyle(.white.opacity(0.92))
                .lineLimit(1)

            if let score, (isLive || isDone || isSuspended) {
                Text("\(score)")
                    .font(.title2.weight(.black).monospacedDigit())
                    .foregroundStyle(.white)
                    .shadow(color: .black.opacity(0.25), radius: 4, x: 0, y: 2)
            }
        }
        .frame(maxWidth: .infinity)
    }

    /// #5363 — a withheld away side still has a BAR: the two segments are a
    /// partition and the remainder is a true quantity, "not the home team".
    /// What it is not is the away team, so it loses that team's colour along
    /// with its number (#5271's rule, `EventDetailView.probabilityBarAndNumbers`).
    private func probabilityBar(
        awayProbability: Double,
        homeProbability: Double,
        drawProbability: Double? = nil,
        awayIsWithheld: Bool
    ) -> some View {
        let explicitAway = event.currentOdds?.awayProbability ?? awayProbability
        let threeWayShares = drawProbability.map {
            ProbabilityBar.normalizedShares(
                awayProb: explicitAway,
                homeProb: homeProbability,
                drawProb: $0
            )
        }
        let differentiateWithoutColor = DifferentiateWithoutColorSupport.isEnabled(accessibilityDifferentiateWithoutColor)
        return GeometryReader { geo in
            HStack(spacing: 0) {
                if let shares = threeWayShares, shares.draw > 0 {
                    // #12616 (187-A) — Draw goes in the middle (`away · draw · home`).
                    ZStack(alignment: .trailing) {
                        Rectangle().fill(awayColor)
                        if differentiateWithoutColor {
                            DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .away)
                            Rectangle().fill(Color.white.opacity(0.75)).frame(width: 1.5)
                        }
                    }
                    .frame(width: max(3, geo.size.width * shares.away))
                    ZStack(alignment: .trailing) {
                        Rectangle().fill(Color.secondary.opacity(0.28))
                        if differentiateWithoutColor {
                            DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .draw)
                            Rectangle().fill(Color.white.opacity(0.75)).frame(width: 1.5)
                        }
                    }
                    .frame(width: max(3, geo.size.width * shares.draw))
                    Rectangle()
                        .fill(homeColor)
                        .frame(width: max(3, geo.size.width * shares.home))
                } else {
                    ZStack(alignment: .trailing) {
                        Rectangle().fill(awayIsWithheld ? Color.secondary.opacity(0.25) : awayColor)
                        if differentiateWithoutColor {
                            DifferentiateWithoutColorSupport.SegmentPatternOverlay(role: .away)
                            Rectangle().fill(Color.white.opacity(0.75)).frame(width: 1.5)
                        }
                    }
                    .frame(width: max(3, geo.size.width * awayProbability))
                    Rectangle()
                        .fill(homeColor)
                        .frame(width: max(3, geo.size.width * homeProbability))
                }
            }
            .clipShape(Capsule())
        }
        .frame(height: 8)
        .background(Color.barTrack.opacity(0.25), in: Capsule())
    }

    private func renderedShareImage() -> PlatformImage? {
        if EventState.isFinished(event.status) || event.heroProbabilitySource == "settled" {
            let pregame = PrematchReading.resolve(prematch: event.prematchOdds, opening: event.openingOdds)
            guard event.awayScore != nil || event.homeScore != nil || pregame != nil else {
                return nil
            }
            let awayWithheld = pregame?.awayIsComplement == true && DrawPricedWinner.sportPricesADraw(event.sport)
            return ShareCardRenderer.renderEventCard(
                homeTeam: event.homeTeam,
                awayTeam: event.awayTeam,
                awayAbbreviation: event.awayTeamData?.abbreviation,
                homeAbbreviation: event.homeTeamData?.abbreviation,
                homeProbability: pregame?.homeProbability ?? 0.5,
                awayProbability: awayWithheld ? nil : pregame?.awayProbability,
                awayRenderedPercent: pregame?.percents.first ?? nil,
                homeRenderedPercent: (pregame?.percents.count ?? 0) > 1 ? pregame?.percents[1] : nil,
                sportName: event.sportName ?? event.sport ?? "Sports",
                homeColor: homeColor,
                awayColor: awayColor,
                status: "completed",
                homeScore: event.homeScore,
                awayScore: event.awayScore,
                commenceTime: event.commenceTime?.asDate,
                pregameReading: pregame,
                sportKey: event.sport,
                authorityPeriod: event.espn?.period
            )
        }
        // #5363 — the same pair rule the card's own strip draws, so the image a
        // reader shares carries the reading they were looking at.
        guard event.heroProbabilitySource != OpeningLineHero.openingSource,
              let printable = DrawPricedWinner.printablePair(
                  away: event.currentOdds?.awayProbability,
                  home: event.currentOdds?.homeProbability,
                  sport: event.sport) else {
            return nil
        }
        return ShareCardRenderer.renderEventCard(
            homeTeam: event.homeTeam,
            awayTeam: event.awayTeam,
            awayAbbreviation: event.awayTeamData?.abbreviation,
            homeAbbreviation: event.homeTeamData?.abbreviation,
            homeProbability: printable.home,
            awayProbability: printable.away,
            // #7998 — the sentence above and the strip in the body both ask
            // `duelPercents` with this served pair; the image asked nobody and
            // rounded each side alone, so it printed 101 on 105 of 295 production
            // events and a different-but-summing-to-100 pair on 14 more. Handing
            // the served pair over is what makes the comment above true.
            awayRenderedPercent: event.currentOdds?.awayRenderedPercent,
            homeRenderedPercent: event.currentOdds?.homeRenderedPercent,
            sportName: event.sportName ?? event.sport ?? "Sports",
            homeColor: homeColor,
            awayColor: awayColor,
            status: event.status,
            homeScore: event.homeScore,
            awayScore: event.awayScore,
            // #4044 — the same reading this card's own `isSuspended` uses above.
            commenceTime: event.commenceTime?.asDate,
            sportKey: event.sport,
            // #9208 — the stoppage word the card's own summary reads.
            authorityPeriod: event.espn?.period
        )
    }

    private func copyShareImage() {
        if let image = renderedShareImage() {
            ShareCardRenderer.copyImageToClipboard(image)
        }
    }

    private func saveShareImage() {
        #if os(iOS)
        if let image = renderedShareImage() {
            ShareCardRenderer.saveImageToPhotos(image)
        }
        #endif
    }
}

/// #8144 — the hero's measured content width, published up from a
/// `GeometryReader` so `GameCardStatusColumn` can size the status against the
/// room that actually exists rather than a screen width it assumed.
struct HeroContentWidthKey: PreferenceKey {
    static let defaultValue: Double = 0
    static func reduce(value: inout Double, nextValue: () -> Double) {
        value = max(value, nextValue())
    }
}
