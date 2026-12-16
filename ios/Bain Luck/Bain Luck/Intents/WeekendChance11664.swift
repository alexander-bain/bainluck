import AppIntents
import Foundation

/// #11664: Explicit "this weekend" date window in Pacific time (`America/Los_Angeles`).
/// Runs from Friday 00:00 through Monday 00:00 exclusive `[start, end)`.
/// On Friday, Saturday, or Sunday, this returns the current weekend; Monday through
/// Thursday returns the upcoming weekend so Thursday/Monday games stay excluded.
nonisolated enum WeekendWindow11664 {
    static let pacificTimeZone = TimeZone(identifier: "America/Los_Angeles") ?? .current

    static func window(at now: Date, timeZone: TimeZone = pacificTimeZone) -> DateInterval {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let today = calendar.startOfDay(for: now)
        let weekday = calendar.component(.weekday, from: today) // 1 Sun ... 6 Fri, 7 Sat
        let offsetToFriday: Int
        switch weekday {
        case 1: offsetToFriday = -2 // Sunday -> Friday two days prior
        case 7: offsetToFriday = -1 // Saturday -> yesterday's Friday
        default: offsetToFriday = 6 - weekday // Mon..Fri -> 0..+4 days to Friday
        }
        let start = calendar.date(byAdding: .day, value: offsetToFriday, to: today) ?? today
        let end = calendar.date(byAdding: .day, value: 3, to: start) ?? start.addingTimeInterval(3 * 86_400)
        return DateInterval(start: start, end: end)
    }

    static func contains(_ date: Date, in window: DateInterval) -> Bool {
        date >= window.start && date < window.end
    }

    static func requestsWeekend(_ rawText: String) -> Bool {
        let tokens = rawText
            .lowercased()
            .split { $0.isWhitespace || $0.isPunctuation }
            .map(String.init)
        return tokens.contains("weekend")
    }
}

/// #11664: Deterministic selection of a team's weekend game(s) from search/team events.
nonisolated enum WeekendGamePick11664 {
    enum Resolution: Sendable {
        case one(SearchEvent)
        case several([SearchEvent])
        case noGame(next: SearchEvent?)
    }

    static func isStoppedOrCancelled(status: String?, authorityPeriod: String?) -> Bool {
        let lower = (status ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if lower == "postponed" || lower == "canceled" || lower == "cancelled" {
            return true
        }
        return EventState.authorityStoppageLabel(authorityPeriod) != nil
    }

    static func isActiveWeekendEvent(_ event: SearchEvent, window: DateInterval) -> Bool {
        guard event.startIsTbd != true,
              !isStoppedOrCancelled(status: event.status, authorityPeriod: event.espn?.period),
              let start = event.commenceTime?.asDate else {
            return false
        }
        return WeekendWindow11664.contains(start, in: window)
    }

    static func isActiveWeekendDetail(_ event: EventDetail, window: DateInterval) -> Bool {
        guard event.startIsTbd != true,
              !isStoppedOrCancelled(status: event.status, authorityPeriod: event.espn?.period),
              let start = event.commenceTime?.asDate else {
            return false
        }
        return WeekendWindow11664.contains(start, in: window)
    }

    static func weekendCandidates(team: String, games: [SearchEvent], window: DateInterval) -> [SearchEvent] {
        let matching = games.filter { event in
            (event.homeTeam == team || event.awayTeam == team) && isActiveWeekendEvent(event, window: window)
        }
        return sortWeekend(matching)
    }

    static func sortWeekend(_ events: [SearchEvent]) -> [SearchEvent] {
        events.sorted { lhs, rhs in
            let lRank = rank(lhs)
            let rRank = rank(rhs)
            if lRank.0 != rRank.0 { return lRank.0 < rRank.0 }
            if lRank.1 != rRank.1 { return lRank.1 < rRank.1 }
            return lhs.id < rhs.id
        }
    }

    static func resolve(team: String, games: [SearchEvent], window: DateInterval, now: Date = Date()) -> Resolution {
        let matches = weekendCandidates(team: team, games: games, window: window)
        if matches.count == 1 { return .one(matches[0]) }
        if matches.count > 1 { return .several(matches) }

        let own = games.filter { event in
            (event.homeTeam == team || event.awayTeam == team)
                && event.startIsTbd != true
                && !isStoppedOrCancelled(status: event.status, authorityPeriod: event.espn?.period)
        }
        if let live = own.first(where: { TeamGameResolver208B.isLive($0.status) }) {
            return .noGame(next: live)
        }
        let upcoming = own
            .filter { event in
                TeamGameResolver208B.isUpcoming(event.status)
                    && (event.commenceTime?.asDate ?? .distantPast) >= now
            }
            .sorted { ($0.commenceTime?.asDate ?? .distantFuture) < ($1.commenceTime?.asDate ?? .distantFuture) }
        return .noGame(next: upcoming.first)
    }

    private static func rank(_ event: SearchEvent) -> (Int, TimeInterval) {
        let stamp = event.commenceTime?.asDate?.timeIntervalSince1970 ?? .greatestFiniteMagnitude
        if TeamGameResolver208B.isLive(event.status) { return (0, stamp) }
        if TeamGameResolver208B.isUpcoming(event.status) { return (1, stamp) }
        return (2, -stamp) // Finished games: most recent weekend result first
    }
}

/// #11664: Spoken and displayed dated answer matching `ProbabilityAnswer10873.gameBothSides`.
nonisolated enum WeekendChanceAnswer11664 {
    static func game(
        _ event: EventDetail,
        now: Date = Date(),
        timeZone: TimeZone = WeekendWindow11664.pacificTimeZone,
        locale: Locale = Locale(identifier: "en_US_POSIX")
    ) -> ProbabilityAnswer10873 {
        let base = ProbabilityAnswer10873.gameBothSides(event, now: now)
        let prefix: String
        if event.startIsTbd != true, let start = event.commenceTime?.asDate {
            prefix = "This weekend (\(day(start, timeZone: timeZone, locale: locale))): "
        } else {
            prefix = "This weekend: "
        }
        return ProbabilityAnswer10873(
            kind: base.kind,
            text: prefix + base.text,
            figure: base.figure,
            figures: base.figures
        )
    }

    static func noGame(
        team: String,
        next: SearchEvent?,
        timeZone: TimeZone = WeekendWindow11664.pacificTimeZone,
        locale: Locale = Locale(identifier: "en_US_POSIX")
    ) -> String {
        if let next, let start = next.commenceTime?.asDate {
            let matchup = ProbabilityAnswer10873.matchup(away: next.awayTeam, home: next.homeTeam)
            return "The \(team) have no game this weekend. Next game: \(day(start, timeZone: timeZone, locale: locale)), \(matchup)."
        }
        return "The \(team) have no game this weekend, and Bain Luck has no upcoming game listed."
    }

    static func day(_ date: Date, timeZone: TimeZone, locale: Locale) -> String {
        var style = Date.FormatStyle(date: .omitted, time: .omitted, locale: locale, timeZone: timeZone)
            .weekday(.wide)
            .month(.abbreviated)
            .day()
        style.calendar = Calendar(identifier: .gregorian)
        return date.formatted(style)
    }
}

nonisolated struct WeekendChanceFailure11664: Error, CustomLocalizedStringResourceConvertible {
    let message: String

    init(_ message: String) {
        self.message = message
    }

    var localizedStringResource: LocalizedStringResource { "\(message)" }
}

/// #11664: "Ask Bain Luck about the Patriots this weekend" /
/// "Ask Bain Luck if the Patriots win this weekend": resolves to the exact
/// dated weekend game in Pacific time, speaks the detail hero's probability
/// or settled result, and opens `/events/<id>`.
struct TeamWeekendChanceIntent11664: AppIntent {
    static let title: LocalizedStringResource = "Ask About a Team This Weekend"
    static let description = IntentDescription(
        "Says the chances Bain Luck shows for a team's game this weekend, or the final result, and opens that game.")

    @Parameter(title: "Team", requestValueDialog: "Which team?")
    var team: TeamEntity208B

    /// Asked only when a team has more than one game in the weekend window.
    @Parameter(title: "Game")
    var game: GameOrMarketEntity10873?

    static var parameterSummary: some ParameterSummary {
        Summary("Ask about the \(\.$team) this weekend")
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog & OpensIntent {
        SiriProbabilityTipRule12315.markUsed()
        let now = Date()
        let window = WeekendWindow11664.window(at: now)
        let entity = team

        let resolved: (teamName: String, matches: [SearchEvent], next: SearchEvent?)
        do {
            resolved = try await IntentReadDeadline10873.run {
                try await TeamGameResolver208B.weekendResolution(for: entity, window: window, now: now)
            }
        } catch {
            throw WeekendChanceFailure11664(ProbabilityAnswer10873.failure(error, subject: "the \(entity.nickname)").text)
        }

        var detailByID: [Int: EventDetail] = [:]
        var verified: [EventDetail] = []
        for candidate in resolved.matches {
            do {
                let detail = try await IntentReadDeadline10873.run {
                    try await APIClient.shared.fetchEvent(id: candidate.id)
                }
                if WeekendGamePick11664.isActiveWeekendDetail(detail, window: window) {
                    detailByID[detail.id] = detail
                    verified.append(detail)
                }
            } catch APIError.httpError(let status, _) where status == 404 {
                continue
            } catch {
                throw WeekendChanceFailure11664(ProbabilityAnswer10873.failure(error, subject: "the \(entity.nickname)").text)
            }
        }

        guard !verified.isEmpty else {
            throw WeekendChanceFailure11664(
                WeekendChanceAnswer11664.noGame(team: resolved.teamName, next: resolved.next)
            )
        }

        let chosenDetail: EventDetail
        if verified.count == 1 {
            chosenDetail = verified[0]
        } else {
            let choices = verified.map(GameOrMarketCatalog10873.entity(from:))
            if let supplied = game, let existing = detailByID[supplied.recordID] {
                chosenDetail = existing
            } else {
                let chosen = try await $game.requestDisambiguation(among: choices, dialog: "Which weekend game?")
                guard let matched = detailByID[chosen.recordID] else {
                    throw WeekendChanceFailure11664("Bain Luck couldn't load that weekend game.")
                }
                chosenDetail = matched
            }
        }

        let answer = WeekendChanceAnswer11664.game(chosenDetail, now: now)
        var openIntent = OpenGameOrMarketIntent10873()
        openIntent.subject = GameOrMarketCatalog10873.entity(from: chosenDetail)
        return .result(value: answer.text, opensIntent: openIntent, dialog: IntentDialog("\(answer.text)"))
    }
}
