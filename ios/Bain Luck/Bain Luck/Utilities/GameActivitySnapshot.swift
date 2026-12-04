import Foundation

/// Public display state for one canonical game. ActivityKit delivery is a separate owner.
nonisolated struct GameActivitySnapshot: Codable, Hashable, Sendable {
    nonisolated enum Lifecycle: String, Codable, Hashable, Sendable {
        case scheduled, live, suspended, final, closed, unknown
    }
    /// #10864 — the server's own verdict on a final, never one read off the
    /// scores (a shootout or an aggregate tie is not settled by them).
    nonisolated enum Result: String, Codable, Hashable, Sendable {
        case home, away, draw
    }

    let eventID: Int
    let homeTeam: String
    let awayTeam: String
    let homeScore: Int?
    let awayScore: Int?
    let lifecycle: Lifecycle
    let homeRenderedPercent: Int?
    let scoreObservedAt: Date?
    let probabilityObservedAt: Date?
    /// #10864 — display fields for the Live Activity's matchup layout. All are
    /// optional: a pushed state from a server that predates them carries none,
    /// and the views fall back to the team names above. `awayRenderedPercent`
    /// exists only for two-way sports (a priced draw leaves it empty), and the
    /// period is a label only — a running clock would freeze between updates.
    let awayRenderedPercent: Int?
    let homeAbbreviation: String?
    let awayAbbreviation: String?
    let homeColorHex: String?
    let awayColorHex: String?
    let periodLabel: String?
    /// Admitted projected final and its label ("Projected final"), before start
    /// or while live (`#14525`); a live snapshot refuses any pregame label, and
    /// a final has its real score only. Both sides or neither, never confused
    /// with the actual score beside it.
    let projectedHomeScore: Int?
    let projectedAwayScore: Int?
    let projectionLabel: String?
    /// #10864 — present only on a final whose verdict the server stated.
    let result: Result?
    /// #199 — the page headline's "Now" for the home side, in tenths of a point
    /// (`EventHeadlineTenths10090`, so the Lock Screen prints the page's 66.2%,
    /// not a second rounding). Two-way games only; the away side is 1000 minus
    /// it, as on the page. Absent (an older server) ⇒ the whole percents above.
    let homeHeadlineTenths: Int?
    /// #199 / ruling 197 — the away team's second colour, which the headline
    /// switches to when both teams share a colour (`TeamTextContrast.cardColors`).
    let awaySecondaryColorHex: String?
    /// #199 — the sport key, so the Lock Screen prints the page's short names
    /// (`TeamShortName.shortPair`, which reads the sport). Absent ⇒ no sport.
    let sport: String?
    /// Direction 209 — the page's after-game "Pregame" column: each side's
    /// strict pregame chance in whole percents (`PrematchReading`, never the
    /// opening line). Two-way only, both or neither; shown once the game is final.
    let pregameAwayPercent: Int?
    let pregameHomePercent: Int?
    /// #13000 (Decision 250-A) — `true` only when a live match has no score feed
    /// carrying it (ATP Challenger / ITF tennis, etc.), so the Live Activity omits
    /// the Score column rather than showing dashes. Absent on older servers or covered games.
    let scoreSourceUnavailable: Bool?
    let homeSubOne: Bool?
    let homeAboveNinetyNine: Bool?
    let awaySubOne: Bool?
    let awayAboveNinetyNine: Bool?
    let pregameHomeSubOne: Bool?
    let pregameHomeAboveNinetyNine: Bool?
    let pregameAwaySubOne: Bool?
    let pregameAwayAboveNinetyNine: Bool?

    private enum CodingKeys: String, CodingKey {
        case eventID, homeTeam, awayTeam, homeScore, awayScore, lifecycle
        case homeRenderedPercent, scoreObservedAt, probabilityObservedAt
        case awayRenderedPercent, homeAbbreviation, awayAbbreviation
        case homeColorHex, awayColorHex, periodLabel
        case projectedHomeScore, projectedAwayScore, projectionLabel
        case result
        case homeHeadlineTenths, awaySecondaryColorHex
        case sport, pregameAwayPercent, pregameHomePercent
        case scoreSourceUnavailable
        case homeSubOne, homeAboveNinetyNine
        case awaySubOne, awayAboveNinetyNine
        case pregameHomeSubOne, pregameHomeAboveNinetyNine
        case pregameAwaySubOne, pregameAwayAboveNinetyNine
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        eventID = try c.decode(Int.self, forKey: .eventID)
        homeTeam = try c.decode(String.self, forKey: .homeTeam)
        awayTeam = try c.decode(String.self, forKey: .awayTeam)
        homeScore = try c.decodeIfPresent(Int.self, forKey: .homeScore)
        awayScore = try c.decodeIfPresent(Int.self, forKey: .awayScore)
        lifecycle = try c.decode(Lifecycle.self, forKey: .lifecycle)
        let home = try c.decodeIfPresent(Int.self, forKey: .homeRenderedPercent)
        scoreObservedAt = try c.decodeIfPresent(Date.self, forKey: .scoreObservedAt)
        probabilityObservedAt = try c.decodeIfPresent(Date.self, forKey: .probabilityObservedAt)
        let hasForecast = lifecycle == .live || lifecycle == .scheduled
        // Older activity states can carry a chance without its observation time.
        homeRenderedPercent = probabilityObservedAt == nil ? nil : home
        // Display-only fields are cleaned, never fatal: a bad badge or colour
        // must not cost the reader the score and chance that decoded fine.
        let away = (try? c.decodeIfPresent(Int.self, forKey: .awayRenderedPercent)) ?? nil
        let hasHome = homeRenderedPercent != nil
        awayRenderedPercent = away.flatMap { hasForecast && hasHome && (0...100).contains($0) ? $0 : nil }
        homeAbbreviation = Self.cleanBadge((try? c.decodeIfPresent(String.self, forKey: .homeAbbreviation)) ?? nil)
        awayAbbreviation = Self.cleanBadge((try? c.decodeIfPresent(String.self, forKey: .awayAbbreviation)) ?? nil)
        homeColorHex = Self.cleanHex((try? c.decodeIfPresent(String.self, forKey: .homeColorHex)) ?? nil)
        awayColorHex = Self.cleanHex((try? c.decodeIfPresent(String.self, forKey: .awayColorHex)) ?? nil)
        periodLabel = Self.cleanPeriod((try? c.decodeIfPresent(String.self, forKey: .periodLabel)) ?? nil,
                                       lifecycle: lifecycle)
        let projection = Self.cleanProjection(
            home: (try? c.decodeIfPresent(Int.self, forKey: .projectedHomeScore)) ?? nil,
            away: (try? c.decodeIfPresent(Int.self, forKey: .projectedAwayScore)) ?? nil,
            label: (try? c.decodeIfPresent(String.self, forKey: .projectionLabel)) ?? nil,
            lifecycle: lifecycle)
        projectedHomeScore = projection?.home
        projectedAwayScore = projection?.away
        projectionLabel = projection?.label
        // An older or malformed value reads as no verdict, never a failed reading.
        let decodedResult = (try? c.decodeIfPresent(Result.self, forKey: .result)) ?? nil
        result = lifecycle == .final ? decodedResult : nil
        let tenths = (try? c.decodeIfPresent(Int.self, forKey: .homeHeadlineTenths)) ?? nil
        let twoWay = awayRenderedPercent != nil
        homeHeadlineTenths = tenths.flatMap { twoWay && (0...1000).contains($0) ? $0 : nil }
        awaySecondaryColorHex = Self.cleanHex((try? c.decodeIfPresent(String.self, forKey: .awaySecondaryColorHex)) ?? nil)
        sport = Self.cleanSport((try? c.decodeIfPresent(String.self, forKey: .sport)) ?? nil)
        let pregame = Self.cleanPregame(away: (try? c.decodeIfPresent(Int.self, forKey: .pregameAwayPercent)) ?? nil,
                                        home: (try? c.decodeIfPresent(Int.self, forKey: .pregameHomePercent)) ?? nil)
        pregameAwayPercent = pregame?.away
        pregameHomePercent = pregame?.home
        let decodedUnavailable = (try? c.decodeIfPresent(Bool.self, forKey: .scoreSourceUnavailable)) ?? nil
        scoreSourceUnavailable = (lifecycle == .live && homeScore == nil && awayScore == nil && decodedUnavailable == true) ? true : nil
        let decodedHomeSubOne = hasForecast && hasHome
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .homeSubOne)) ?? nil) : nil
        let decodedHomeAbove99 = hasForecast && hasHome
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .homeAboveNinetyNine)) ?? nil) : nil
        let validHomeMarks = !(decodedHomeSubOne == true && decodedHomeAbove99 == true)
        if validHomeMarks, decodedHomeSubOne == true || decodedHomeAbove99 == true {
            homeSubOne = decodedHomeSubOne == true ? true : nil
            homeAboveNinetyNine = decodedHomeAbove99 == true ? true : nil
        } else if validHomeMarks, decodedHomeSubOne == nil, decodedHomeAbove99 == nil,
                  hasForecast, hasHome, let t = homeHeadlineTenths {
            homeSubOne = t < 10 ? true : nil
            homeAboveNinetyNine = t > 990 ? true : nil
        } else {
            homeSubOne = nil
            homeAboveNinetyNine = nil
        }

        let hasAway = hasForecast && awayRenderedPercent != nil
        let decodedAwaySubOne = hasAway
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .awaySubOne)) ?? nil) : nil
        let decodedAwayAbove99 = hasAway
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .awayAboveNinetyNine)) ?? nil) : nil
        let validAwayMarks = !(decodedAwaySubOne == true && decodedAwayAbove99 == true)
        if validAwayMarks, decodedAwaySubOne == true || decodedAwayAbove99 == true {
            awaySubOne = decodedAwaySubOne == true ? true : nil
            awayAboveNinetyNine = decodedAwayAbove99 == true ? true : nil
        } else if validAwayMarks, decodedAwaySubOne == nil, decodedAwayAbove99 == nil,
                  hasAway, let t = homeHeadlineTenths {
            let awayTenths = 1000 - t
            awaySubOne = awayTenths < 10 ? true : nil
            awayAboveNinetyNine = awayTenths > 990 ? true : nil
        } else {
            awaySubOne = nil
            awayAboveNinetyNine = nil
        }

        let decodedPreHomeSub = pregame != nil
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .pregameHomeSubOne)) ?? nil) : nil
        let decodedPreHomeAbove = pregame != nil
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .pregameHomeAboveNinetyNine)) ?? nil) : nil
        let validPreHomeMarks = !(decodedPreHomeSub == true && decodedPreHomeAbove == true)
        pregameHomeSubOne = (validPreHomeMarks && decodedPreHomeSub == true) ? true : nil
        pregameHomeAboveNinetyNine = (validPreHomeMarks && decodedPreHomeAbove == true) ? true : nil

        let decodedPreAwaySub = pregame != nil
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .pregameAwaySubOne)) ?? nil) : nil
        let decodedPreAwayAbove = pregame != nil
            ? ((try? c.decodeIfPresent(Bool.self, forKey: .pregameAwayAboveNinetyNine)) ?? nil) : nil
        let validPreAwayMarks = !(decodedPreAwaySub == true && decodedPreAwayAbove == true)
        pregameAwaySubOne = (validPreAwayMarks && decodedPreAwaySub == true) ? true : nil
        pregameAwayAboveNinetyNine = (validPreAwayMarks && decodedPreAwayAbove == true) ? true : nil
        guard eventID > 0,
              !homeTeam.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !awayTeam.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              homeScore.map({ $0 >= 0 }) ?? true, awayScore.map({ $0 >= 0 }) ?? true,
              home.map({ (0...100).contains($0) && hasForecast }) ?? true,
              probabilityObservedAt == nil || home != nil,
              scoreObservedAt == Self.validDate(scoreObservedAt),
              probabilityObservedAt == Self.validDate(probabilityObservedAt) else {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath,
                                                   debugDescription: "Invalid game activity snapshot"))
        }
    }

    /// Supply clocks from the producers of these exact values, never fetch/receipt time.
    /// A typed lifecycle keeps the widget independent of phone status parsing.
    init?(eventID: Int, homeTeam: String, awayTeam: String, lifecycle: Lifecycle,
          homeScore: Int? = nil, awayScore: Int? = nil,
          homeProbability: Double? = nil, awayProbability: Double? = nil,
          drawProbability: Double? = nil, sport: String? = nil,
          scoreObservedAt: Date? = nil, probabilityObservedAt: Date? = nil,
          homeAbbreviation: String? = nil, awayAbbreviation: String? = nil,
          homeColorHex: String? = nil, awayColorHex: String? = nil,
          periodLabel: String? = nil,
          projectedHomeScore: Int? = nil, projectedAwayScore: Int? = nil,
          projectionLabel: String? = nil, servedResult: String? = nil,
          awaySecondaryColorHex: String? = nil,
          pregameAwayPercent: Int? = nil, pregameHomePercent: Int? = nil,
          scoreSourceUnavailable: Bool? = nil,
          pregameAwayProbability: Double? = nil, pregameHomeProbability: Double? = nil) {
        let home = homeTeam.trimmingCharacters(in: .whitespacesAndNewlines)
        let away = awayTeam.trimmingCharacters(in: .whitespacesAndNewlines)
        guard eventID > 0, !home.isEmpty, !away.isEmpty else { return nil }
        self.eventID = eventID
        self.homeTeam = home
        self.awayTeam = away
        self.homeScore = homeScore.flatMap { $0 >= 0 ? $0 : nil }
        self.awayScore = awayScore.flatMap { $0 >= 0 ? $0 : nil }
        self.lifecycle = lifecycle
        self.scoreObservedAt = Self.validDate(scoreObservedAt)
        let validHome = Self.validProbability(homeProbability)
        let validAway = Self.validProbability(awayProbability)
        let hasSport = sport?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
        if let observedAt = Self.validDate(probabilityObservedAt),
           lifecycle == .live || lifecycle == .scheduled {
            if !hasSport || DrawPricedWinner.sportPricesADraw(sport) || Self.validProbability(drawProbability) != nil {
                homeRenderedPercent = renderedPercent(validHome)
                awayRenderedPercent = nil
            } else {
                let duel = renderedDuelPercents(away: validAway, home: validHome)
                homeRenderedPercent = duel[1]
                awayRenderedPercent = duel[1] == nil ? nil : duel[0]
            }
            homeHeadlineTenths = awayRenderedPercent == nil ? nil
                : Self.headlineTenths(home: validHome, away: validAway)
            self.probabilityObservedAt = homeRenderedPercent == nil ? nil : observedAt
            if self.probabilityObservedAt != nil {
                homeSubOne = ExternalSurfaceProbabilityFormat.isSubOne(validHome) ? true : nil
                homeAboveNinetyNine = ExternalSurfaceProbabilityFormat.isAboveNinetyNine(validHome) ? true : nil
                if awayRenderedPercent != nil {
                    awaySubOne = ExternalSurfaceProbabilityFormat.isSubOne(validAway) ? true : nil
                    awayAboveNinetyNine = ExternalSurfaceProbabilityFormat.isAboveNinetyNine(validAway) ? true : nil
                } else {
                    awaySubOne = nil
                    awayAboveNinetyNine = nil
                }
            } else {
                homeSubOne = nil
                homeAboveNinetyNine = nil
                awaySubOne = nil
                awayAboveNinetyNine = nil
            }
        } else {
            homeRenderedPercent = nil
            awayRenderedPercent = nil
            homeHeadlineTenths = nil
            self.probabilityObservedAt = nil
            homeSubOne = nil
            homeAboveNinetyNine = nil
            awaySubOne = nil
            awayAboveNinetyNine = nil
        }
        self.homeAbbreviation = Self.cleanBadge(homeAbbreviation)
        self.awayAbbreviation = Self.cleanBadge(awayAbbreviation)
        self.homeColorHex = Self.cleanHex(homeColorHex)
        self.awayColorHex = Self.cleanHex(awayColorHex)
        self.periodLabel = Self.cleanPeriod(periodLabel, lifecycle: lifecycle)
        let projection = Self.cleanProjection(home: projectedHomeScore, away: projectedAwayScore,
                                              label: projectionLabel, lifecycle: lifecycle)
        self.projectedHomeScore = projection?.home
        self.projectedAwayScore = projection?.away
        self.projectionLabel = projection?.label
        self.result = lifecycle == .final ? servedResult.flatMap(Result.init(rawValue:)) : nil
        self.awaySecondaryColorHex = Self.cleanHex(awaySecondaryColorHex)
        self.sport = Self.cleanSport(sport)
        let pregame = Self.cleanPregame(away: pregameAwayPercent, home: pregameHomePercent)
        self.pregameAwayPercent = pregame?.away
        self.pregameHomePercent = pregame?.home
        let validPreHome = Self.validProbability(pregameHomeProbability)
        let validPreAway = Self.validProbability(pregameAwayProbability)
        self.pregameHomeSubOne = (pregame != nil && ExternalSurfaceProbabilityFormat.isSubOne(validPreHome)) ? true : nil
        self.pregameHomeAboveNinetyNine = (pregame != nil && ExternalSurfaceProbabilityFormat.isAboveNinetyNine(validPreHome)) ? true : nil
        self.pregameAwaySubOne = (pregame != nil && ExternalSurfaceProbabilityFormat.isSubOne(validPreAway)) ? true : nil
        self.pregameAwayAboveNinetyNine = (pregame != nil && ExternalSurfaceProbabilityFormat.isAboveNinetyNine(validPreAway)) ? true : nil
        self.scoreSourceUnavailable = (lifecycle == .live && self.homeScore == nil && self.awayScore == nil && scoreSourceUnavailable == true) ? true : nil
    }

    /// A short plain sport key ("americanfootball_nfl"), else none.
    private static func cleanSport(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty,
              value.count <= 64, value.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "_" }) else { return nil }
        return value
    }

    /// Both pregame percents, each 0–100, or neither: one side alone would read
    /// as a duel the reading is not.
    private static func cleanPregame(away: Int?, home: Int?) -> (away: Int, home: Int)? {
        guard let away, let home, (0...100).contains(away), (0...100).contains(home) else { return nil }
        return (away, home)
    }

    /// #199 — the home side's tenths exactly as the page headline derives them:
    /// a complement pair normalised by its total. A pair that isn't one (a total
    /// outside 99–101%) has no single tenths line, so the views keep whole numbers.
    private static func headlineTenths(home: Double?, away: Double?) -> Int? {
        guard let home, let away else { return nil }
        let total = home + away
        guard total >= 0.99, total <= 1.01 else { return nil }
        return EventHeadlineTenths10090.tenths(home / total)
    }

    /// #199 — the page headline's "Now" text for one side, or nil when this
    /// reading has no tenths (then the views print the whole percent). Tenths
    /// alone can't tell 99.97% from certainty, so a live reading never prints
    /// "100%" or "0%" here: the ends read ">99%" and "<1%", as the page does
    /// for anything short of an exact 1 or 0.
    /// Before kickoff the chance prints whole (39%, 61%): tenths only once play
    /// starts, the rule #12822 / #12837 set for the page headline.
    func headlineNowText(home: Bool) -> String? {
        guard lifecycle == .live || lifecycle == .suspended, let t = homeHeadlineTenths else { return nil }
        let side = home ? t : 1000 - t
        let probability = min(max(Double(side) / 1000, 0.0001), 0.9999)
        return EventHeadlineTenths10090.text(tenths: side, probability: probability)
    }

    var isTerminal: Bool { lifecycle == .final || lifecycle == .closed }
    var isFinal: Bool { lifecycle == .final }
    var statusLabel: String {
        switch lifecycle {
        case .scheduled: return "Upcoming"
        case .live: return EventState.authoritySourceStoppageLabel(periodLabel) ?? "Live"
        case .suspended: return EventState.authoritySourceStoppageLabel(periodLabel) ?? "Live"
        case .final: return "Final"
        case .closed: return "Closed · result unverified"
        case .unknown: return "Game state unavailable"
        }
    }
    var matchup: String { "\(awayTeam) at \(homeTeam)" }
    var probabilityText: String? {
        ExternalSurfaceProbabilityFormat.openWholePercent(
            homeRenderedPercent,
            subOne: homeSubOne == true,
            aboveNinetyNine: homeAboveNinetyNine == true
        )
    }
    var probabilityLabel: String? { probabilityText.map { "\(homeTeam) win · \($0)" } }
    var scoreText: String? {
        guard let awayScore, let homeScore else { return nil }
        return "\(awayTeam) \(awayScore), \(homeTeam) \(homeScore)"
    }
    var resultText: String? {
        guard isTerminal else { return nil }
        guard isFinal else { return "Closed · result unverified" }
        guard let scoreText else { return "Final score unavailable" }
        // Scores alone do not establish the winner of shootout or aggregate fixtures.
        return "Final · \(scoreText)"
    }
    func scoreAge(at now: Date) -> TimeInterval? { Self.age(scoreObservedAt, at: now) }
    func probabilityAge(at now: Date) -> TimeInterval? { Self.age(probabilityObservedAt, at: now) }

    /// A served team badge ("KC"), never a guess: one to six visible characters.
    private static func cleanBadge(_ value: String?) -> String? {
        guard let text = value?.trimmingCharacters(in: .whitespacesAndNewlines),
              (1...6).contains(text.count) else { return nil }
        return text
    }
    /// A served team colour as `#RRGGBB`, or nothing.
    private static func cleanHex(_ value: String?) -> String? {
        guard let text = value?.trimmingCharacters(in: .whitespacesAndNewlines),
              text.range(of: #"^#?[0-9A-Fa-f]{6}$"#, options: .regularExpression) != nil else { return nil }
        return (text.hasPrefix("#") ? text : "#" + text).uppercased()
    }
    /// The period chip ("Q4", "2nd Half") while a game is under way; nothing otherwise.
    private static func cleanPeriod(_ value: String?, lifecycle: Lifecycle) -> String? {
        guard lifecycle == .live || lifecycle == .suspended,
              let text = value?.trimmingCharacters(in: .whitespacesAndNewlines),
              (1...24).contains(text.count) else { return nil }
        return text
    }
    /// A whole projected pair with its label before start or while live; a live
    /// snapshot refuses any pregame label, and a final keeps its real score only.
    private static func cleanProjection(home: Int?, away: Int?, label: String?,
                                        lifecycle: Lifecycle) -> (home: Int, away: Int, label: String)? {
        guard lifecycle == .live || lifecycle == .scheduled,
              let home, let away, home >= 0, away >= 0,
              let text = label?.trimmingCharacters(in: .whitespacesAndNewlines),
              (1...40).contains(text.count) else { return nil }
        let lower = text.lowercased()
        if lifecycle == .live && (lower.contains("pregame") || lower.contains("before scheduled start")) {
            return nil
        }
        return (home, away, text)
    }
    private static func validProbability(_ value: Double?) -> Double? {
        value.flatMap { $0.isFinite && (0...1).contains($0) ? $0 : nil }
    }
    private static func validDate(_ date: Date?) -> Date? {
        date.flatMap { $0.timeIntervalSinceReferenceDate.isFinite ? $0 : nil }
    }
    private static func age(_ observed: Date?, at now: Date) -> TimeInterval? {
        guard let observed, now.timeIntervalSinceReferenceDate.isFinite, observed <= now else { return nil }
        return now.timeIntervalSince(observed)
    }
}
