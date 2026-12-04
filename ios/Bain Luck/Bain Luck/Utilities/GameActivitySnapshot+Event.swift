import Foundation

extension GameActivitySnapshot {
    /// Phone-only raw-status adapter delegates terminal authority to EventState.
    /// `final` is a provider alias of the canonical completed status.
    @MainActor
    private static func activityLifecycle(for status: String?) -> Lifecycle {
        let normalized = status?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let canonical = normalized == "final" ? "completed" : normalized
        if EventState.isFinished(canonical) {
            return normalized == "closed" ? .closed : .final
        }
        switch canonical {
        case "suspended": return .suspended
        case "live", "in_progress": return .live
        case "scheduled", "upcoming", "pregame": return .scheduled
        default: return .unknown
        }
    }

    @MainActor
    init?(eventID: Int, homeTeam: String, awayTeam: String, status: String?,
          homeScore: Int? = nil, awayScore: Int? = nil,
          homeProbability: Double? = nil, awayProbability: Double? = nil,
          drawProbability: Double? = nil, sport: String? = nil,
          scoreObservedAt: Date? = nil, probabilityObservedAt: Date? = nil) {
        self.init(eventID: eventID, homeTeam: homeTeam, awayTeam: awayTeam,
                  lifecycle: Self.activityLifecycle(for: status),
                  homeScore: homeScore, awayScore: awayScore,
                  homeProbability: homeProbability, awayProbability: awayProbability,
                  drawProbability: drawProbability, sport: sport,
                  scoreObservedAt: scoreObservedAt, probabilityObservedAt: probabilityObservedAt)
    }

    /// Follows a scheduled or started game (`#14525` adds pregame before kickoff).
    /// Opening-line pricing is never presented as a blended forecast, and a phone
    /// receipt never dates a score.
    @MainActor
    static func liveActivityReading(for event: EventDetail, now: Date = Date()) -> GameActivitySnapshot? {
        let lifecycle = activityLifecycle(for: event.status)
        guard lifecycle == .live || lifecycle == .suspended || lifecycle == .scheduled
            || lifecycle == .final || lifecycle == .closed else {
            return nil
        }
        guard lifecycle != .suspended || EventState.isSuspendedAndStarted(
            "suspended", commenceTime: event.commenceTime?.asDate, now: now) else {
            return nil
        }
        let hero: Double?
        let current: Double?
        if event.heroProbabilitySource == OpeningLineHero.openingSource {
            // Older detail bodies could put that same opening line in currentOdds.
            hero = nil
            current = nil
        } else {
            hero = event.heroProbability.flatMap {
                $0.isFinite && (0...1).contains($0) ? $0 : nil
            }
            current = event.currentOdds?.homeProbability.flatMap {
                $0.isFinite && (0...1).contains($0) ? $0 : nil
            }
        }
        // Match the phone's live headline, which receives pushed updates through
        // currentOdds. A hero timestamp can date it only when the values agree.
        let home = current ?? hero
        let away = home.flatMap { _ in
            current != nil ? event.currentOdds?.awayProbability : event.heroProbabilityAway
        }
        // #10864 — a pushed frame moves the hero to its own `p` and clock and
        // derives the away side as `1 - p` (clearing the served pair), leaving
        // the served `heroProbabilityAway` behind. That complement is the
        // frame's own value, so the frame's clock dates it too. Without this,
        // every update after the first push was sent already stale, and an
        // activity that has never been active is not shown at all.
        let pushedPair = event.currentOdds.map {
            $0.homeRenderedPercent == nil && $0.awayRenderedPercent == nil
        } == true
        let awayAgrees = away == event.heroProbabilityAway
            || (current != nil && pushedPair && home.map { away == 1 - $0 } == true)
        let matchingHeroClock = home != nil && home == hero && awayAgrees
        // #10864 — the period chip, never a clock: a Live Activity repaints only
        // when an update arrives, so "5:26" or soccer's "67'" would sit frozen.
        // The scoreboard chip ("Q4", "7th") stays true longest, and a period
        // that IS a clock is dropped.
        let chip = PeriodLabel.normalize(event.espn?.period ?? "", sport: event.sport)
        let period = chip.isEmpty || chip.contains(":") || chip.contains("'") ? nil : chip
        // #10864 / #14525 — live games use only the page's own admitted in-play
        // pair (#2920), never pregame or bare `projected_*`; scheduled games use
        // the event card's pregame pair (`ScheduledCardProjectedFinal12616`).
        let canGrade = EventState.canStillBeGraded(event.status, commenceTime: event.commenceTime?.asDate)
        var projected: (home: Int, away: Int, label: String)?
        if lifecycle == .live, case .admitted(let printed) = LiveProjectedFinal2920.page(event, now: now) {
            projected = (home: printed.home, away: printed.away, label: printed.label)
        } else if lifecycle == .scheduled,
                  let pair = ScheduledCardProjectedFinal12616.resolve(
                    odds: event.currentOdds,
                    sportKey: event.sport,
                    homeChance: canGrade ? home : nil,
                    awayChance: canGrade ? away : nil
                  ) {
            let label = FinalForecastComparison11296.unit(forSport: event.sport) == "goals"
                ? "Projected final (90 min)"
                : "Projected final"
            projected = (home: pair.home, away: pair.away, label: label)
        }
        let pregame = pregameReading(for: event)
        let showsLiveOrFinalScore = lifecycle != .scheduled
        return GameActivitySnapshot(
            eventID: event.id, homeTeam: event.homeTeam, awayTeam: event.awayTeam,
            lifecycle: lifecycle,
            homeScore: showsLiveOrFinalScore ? event.homeScore : nil,
            awayScore: showsLiveOrFinalScore ? event.awayScore : nil,
            homeProbability: home, awayProbability: away,
            sport: event.sport,
            // All three values are immutable fields from the same served response.
            // An orphan clock, partial tuple or absent attribution proves no age.
            scoreObservedAt: showsLiveOrFinalScore
                && event.homeScore.map({ $0 >= 0 }) == true
                && event.awayScore.map({ $0 >= 0 }) == true
                && event.scoreSource?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
                ? event.scoreObservedAt?.asDate : nil,
            probabilityObservedAt: matchingHeroClock ? event.heroProbabilityObservedAt?.asDate : nil,
            homeAbbreviation: event.homeTeamData?.abbreviation,
            awayAbbreviation: event.awayTeamData?.abbreviation,
            homeColorHex: event.homeTeamData?.primaryColor,
            awayColorHex: event.awayTeamData?.primaryColor,
            periodLabel: period,
            projectedHomeScore: projected?.home,
            projectedAwayScore: projected?.away,
            projectionLabel: projected?.label,
            // #10864 — the server's verdict on a final; the snapshot keeps it only then.
            servedResult: event.heroSettledResult,
            awaySecondaryColorHex: event.awayTeamData?.secondaryColor,
            pregameAwayPercent: pregame?.away,
            pregameHomePercent: pregame?.home,
            scoreSourceUnavailable: event.scoreSourceUnavailable,
            pregameAwayProbability: pregame?.awayProb,
            pregameHomeProbability: pregame?.homeProb
        )
    }

    /// Direction 209 — the page's after-game "Pregame" pair, by the page's own
    /// rule (`EventSportHeadlines12472`'s two-row after phase): the strict
    /// pregame reading (`prematch_odds`, never the opening line), only for a
    /// two-way game, in the pair's served whole percents.
    nonisolated static func pregamePercents(for event: EventDetail) -> (away: Int, home: Int)? {
        pregameReading(for: event).map { ($0.away, $0.home) }
    }

    private nonisolated static func pregameReading(for event: EventDetail) -> (away: Int, home: Int, awayProb: Double?, homeProb: Double)? {
        guard let pregame = PrematchReading.resolve(prematch: event.prematchOdds, opening: nil),
              let pair = DrawPricedWinner.printablePair(away: pregame.awayProbability,
                                                        home: pregame.homeProbability, sport: event.sport),
              pair.away != nil else { return nil }
        let served = pregame.percents
        if served.count > 1, let away = served[0], let home = served[1] {
            return (away, home, pregame.awayProbability, pregame.homeProbability)
        }
        let duel = renderedDuelPercents(away: pregame.awayProbability, home: pregame.homeProbability)
        guard let away = duel[0], let home = duel[1] else { return nil }
        return (away, home, pregame.awayProbability, pregame.homeProbability)
    }
}
