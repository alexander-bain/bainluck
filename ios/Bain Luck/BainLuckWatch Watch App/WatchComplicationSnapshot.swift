import Foundation
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_WIDGET_EXTENSION
@testable import Bain_Luck
#endif

/// Public display-only snapshot. Shared access requires the entitled App Group container.
nonisolated struct WatchComplicationSnapshot: Codable, Sendable {
    static let filename = "selected-game.json"
    static let maximumBytes = 16 * 1024
    let version: Int
    let eventID: Int
    let title: String
    let detail: String
    let observedAt: Date
    let savedAt: Date
    let circularReading: WatchCircularReading?
    let rectangularReading: WatchRectangularReading?
    /// Direction 217: colours, crests, pregame chances and the clock for the
    /// Matchup look. Absent in older snapshots, which keep today's card.
    let matchup: WatchMatchupFacts217?

    init(version: Int = 1, eventID: Int, title: String, detail: String,
         observedAt: Date, savedAt: Date, circularReading: WatchCircularReading? = nil,
         rectangularReading: WatchRectangularReading? = nil, matchup: WatchMatchupFacts217? = nil) {
        self.version = version
        self.eventID = eventID
        self.title = title
        self.detail = detail
        self.observedAt = observedAt
        self.savedAt = savedAt
        self.circularReading = circularReading
        self.rectangularReading = rectangularReading
        self.matchup = matchup
    }

    private enum CodingKeys: String, CodingKey {
        case version, eventID, title, detail, observedAt, savedAt, circularReading, rectangularReading, matchup
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        version = try c.decode(Int.self, forKey: .version)
        eventID = try c.decode(Int.self, forKey: .eventID)
        title = try c.decode(String.self, forKey: .title)
        detail = try c.decode(String.self, forKey: .detail)
        observedAt = try c.decode(Date.self, forKey: .observedAt)
        savedAt = try c.decode(Date.self, forKey: .savedAt)
        // Unknown or malformed optional compact data cannot hide the rectangular reading.
        circularReading = try? c.decode(WatchCircularReading.self, forKey: .circularReading)
        rectangularReading = try? c.decode(WatchRectangularReading.self, forKey: .rectangularReading)
        matchup = try? c.decode(WatchMatchupFacts217.self, forKey: .matchup)
    }

    var validatedCircularReading: WatchCircularReading? {
        return validatedCircularReading(now: Date())
    }

    func validatedCircularReading(now: Date) -> WatchCircularReading? {
        guard isValid(now: now), let circularReading, circularReading.matches(self) else { return nil }
        return circularReading
    }

    var validatedRectangularReading: WatchRectangularReading? {
        return validatedRectangularReading(now: Date())
    }

    func validatedRectangularReading(now: Date) -> WatchRectangularReading? {
        guard isValid(now: now), let rectangularReading, rectangularReading.matches(self) else { return nil }
        return rectangularReading
    }

    /// Corner's curved label is deliberately bounded; other families keep their contract.
    func validatedCornerForecast(showsWidgetLabel: Bool, now: Date = Date()) -> WatchCircularReading? {
        guard showsWidgetLabel, let reading = validatedCircularReading(now: now),
              reading.kind == .forecast, let home = reading.home,
              (1...2).contains(home.abbreviation.count) else { return nil }
        return reading
    }

    /// #13430 — Small Watch complication model (corner and circular), governed by
    /// the exact honesty gate of `accessoryRectangular` and `LockScreenSmallSlotFit13430`.
    /// A number that `accessoryRectangular` refuses is also refused here -> bookmark fallback.
    func smallSlotModel(now: Date = Date()) -> LockScreenSmallSlotModel13430? {
        guard let reading = validatedRectangularReading(now: now) else { return nil }
        guard !WatchMatchupReading217.finalHasPassed(self, now: now) else { return nil }

        func fallbackShort(_ name: String) -> String {
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            let parts = trimmed.split(whereSeparator: \.isWhitespace)
            if parts.count > 1, let last = parts.last { return String(last) }
            return trimmed
        }

        let homeAbbr = (reading.home?.isValid == true) ? reading.home!.abbreviation : fallbackShort(reading.homeName)
        let awayAbbr = (reading.away?.isValid == true) ? reading.away!.abbreviation : fallbackShort(reading.awayName)
        let gameRows = [
            LockScreenSmallSlotRow13430(label: reading.awayName, shortLabel: awayAbbr),
            LockScreenSmallSlotRow13430(label: reading.homeName, shortLabel: homeAbbr),
        ]

        switch reading.kind {
        case .scheduledForecast, .liveForecast:
            if reading.kind == .scheduledForecast, let start = reading.commenceTime, now >= start {
                return nil
            }
            guard let homePct = reading.homePercent, (0...100).contains(homePct) else { return nil }
            let out = WatchMatchupReading217.resolveOutcomePresentation(
                homePercent: homePct,
                homeName: reading.homeName,
                awayName: reading.awayName,
                homeAbbreviation: homeAbbr,
                awayAbbreviation: awayAbbr,
                isThreeWay: matchup?.isThreeWay == true,
                drawPercent: matchup?.drawPercent,
                awayPercent: matchup?.awayPercent,
                homeSubOne: reading.subOnePercent == true,
                homeAboveNinetyNine: reading.aboveNinetyNinePercent == true,
                drawSubOne: matchup?.drawSubOne == true,
                drawAboveNinetyNine: matchup?.drawAboveNinetyNine == true,
                awaySubOne: matchup?.awaySubOne == true,
                awayAboveNinetyNine: matchup?.awayAboveNinetyNine == true
            )
            let isSubOne = out.bigText == "<1%"
            let isAbove99 = out.bigText == ">99%"
            let parsedPct = isSubOne ? 0 : (isAbove99 ? 100 : (Int(out.bigText.dropLast()) ?? homePct))
            let share = ExternalSurfaceProbabilityFormat.gaugeShare(
                parsedPct,
                subOne: isSubOne,
                aboveNinetyNine: isAbove99
            )
            let fitted = LockScreenSmallSlotFit13430.ringValue(
                phase: .current,
                headlineExists: true,
                figure: out.bigText,
                verdict: nil,
                rows: gameRows
            )
            return LockScreenSmallSlotModel13430(
                subjectLabel: out.ownerAbbr,
                cornerLabel: out.ownerAbbr,
                value: fitted,
                gaugeShare: share,
                isGame: true,
                accessibilityText: spokenTextExpandingProbabilitySymbols("\(out.ownerName) \(fitted). \(reading.stateLabel). Open your game in Bain Luck.")
            )
        case .futureForecast:
            guard let homePct = reading.homePercent,
                  (1...99).contains(homePct),
                  let pctText = reading.formattedHomePercent else { return nil }
            let outcome = reading.awayName.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !outcome.isEmpty else { return nil }
            let fitted = LockScreenSmallSlotFit13430.ringValue(
                phase: .current,
                headlineExists: true,
                figure: pctText,
                verdict: nil,
                rows: [LockScreenSmallSlotRow13430(label: outcome, shortLabel: outcome)]
            )
            let share: Double = reading.subOnePercent == true
                ? 0.005
                : (reading.aboveNinetyNinePercent == true ? 0.995 : Double(homePct) / 100.0)
            return LockScreenSmallSlotModel13430(
                subjectLabel: LockScreenSmallSlotFit13430.circularSubjectLabel(
                    outcome,
                    subject: reading.homeName,
                    isGame: false
                ),
                cornerLabel: outcome,
                value: fitted,
                gaugeShare: share,
                isGame: false,
                accessibilityText: spokenTextExpandingProbabilitySymbols("\(reading.homeName). \(outcome) \(fitted). Open in Bain Luck.")
            )
        case .finalResult:
            guard now.timeIntervalSince(reading.observedAt) < WatchMatchupReading217.finalHoldSeconds,
                  let hs = reading.homeScore, let ascore = reading.awayScore,
                  hs >= 0, ascore >= 0 else { return nil }
            let subject: String
            let verdict: String
            let speech: String
            if hs > ascore {
                subject = homeAbbr
                verdict = "Won"
                speech = "Final, \(reading.awayName) \(ascore), \(reading.homeName) \(hs). \(reading.homeName) won."
            } else if ascore > hs {
                subject = awayAbbr
                verdict = "Won"
                speech = "Final, \(reading.awayName) \(ascore), \(reading.homeName) \(hs). \(reading.awayName) won."
            } else {
                subject = "Draw"
                verdict = "Draw"
                speech = "Final draw, \(reading.awayName) \(ascore), \(reading.homeName) \(hs)."
            }
            let fitted = LockScreenSmallSlotFit13430.ringValue(
                phase: .result,
                headlineExists: true,
                figure: nil,
                verdict: verdict,
                rows: gameRows
            )
            return LockScreenSmallSlotModel13430(
                subjectLabel: subject,
                cornerLabel: subject,
                value: fitted,
                gaugeShare: nil,
                isGame: true,
                accessibilityText: "\(speech) Open your game in Bain Luck."
            )
        }
    }

    func isValid(now: Date) -> Bool {
        let observation = observedAt.timeIntervalSinceReferenceDate
        let saved = savedAt.timeIntervalSinceReferenceDate
        let clock = now.timeIntervalSinceReferenceDate
        return version == 1 && eventID > 0
            && !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !detail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && observation.isFinite && saved.isFinite && clock.isFinite
            && observation <= saved && saved <= clock
    }

    /// Never substitutes process-local defaults for an unavailable shared container.
    static func read(from directory: URL?, now: Date = Date()) -> Self? {
        guard let directory, directory.isFileURL else { return nil }
        let file = directory.appendingPathComponent(filename, isDirectory: false)
        do {
            let handle = try FileHandle(forReadingFrom: file)
            defer { try? handle.close() }
            // Bound the read itself, including a file replaced/grown after opening.
            let data = try handle.read(upToCount: maximumBytes + 1) ?? Data()
            guard !data.isEmpty, data.count <= maximumBytes,
                  let value = try? JSONDecoder().decode(Self.self, from: data),
                  value.isValid(now: now) else { return nil }
            return value
        } catch {
            return nil
        }
    }
}

/// The public API's canonical side identity, not a client-generated name abbreviation.
nonisolated struct WatchCompactTeamIdentity: Codable, Sendable, Equatable {
    let teamID: Int
    let abbreviation: String
    private enum CodingKeys: String, CodingKey { case teamID = "team_id", abbreviation }
    var isValid: Bool {
        guard teamID > 0, (1...4).contains(abbreviation.count) else { return false }
        let scalars = Array(abbreviation.unicodeScalars)
        let isAlphaNum: (UnicodeScalar) -> Bool = { (65...90).contains($0.value) || (48...57).contains($0.value) }
        guard let first = scalars.first, let last = scalars.last, isAlphaNum(first), isAlphaNum(last) else {
            return false
        }
        // #13144: allow internal "&" (TA&M, W&M) and "-" (M-OH) in server-supplied short names.
        return scalars.allSatisfy { isAlphaNum($0) || $0.value == 38 || $0.value == 45 }
    }
}

/// Optional v1 extension: old saved readings remain valid and launch honestly.
nonisolated struct WatchCircularReading: Codable, Sendable, Equatable {
    enum Kind: String, Codable, Sendable { case forecast, score, final }
    let version: Int
    let eventID: Int
    let kind: Kind
    let homeName: String
    let awayName: String
    let home: WatchCompactTeamIdentity?
    let away: WatchCompactTeamIdentity?
    let percent: Int?
    let homeScore: Int?
    let awayScore: Int?
    let stateLabel: String
    let observedAt: Date
    let subOnePercent: Bool?
    let aboveNinetyNinePercent: Bool?

    init(
        version: Int,
        eventID: Int,
        kind: Kind,
        homeName: String,
        awayName: String,
        home: WatchCompactTeamIdentity?,
        away: WatchCompactTeamIdentity?,
        percent: Int?,
        homeScore: Int?,
        awayScore: Int?,
        stateLabel: String,
        observedAt: Date,
        subOnePercent: Bool? = nil,
        aboveNinetyNinePercent: Bool? = nil
    ) {
        self.version = version
        self.eventID = eventID
        self.kind = kind
        self.homeName = homeName
        self.awayName = awayName
        self.home = home
        self.away = away
        self.percent = percent
        self.homeScore = homeScore
        self.awayScore = awayScore
        self.stateLabel = stateLabel
        self.observedAt = observedAt
        self.subOnePercent = subOnePercent
        self.aboveNinetyNinePercent = aboveNinetyNinePercent
    }

    func matches(_ snapshot: WatchComplicationSnapshot) -> Bool {
        guard snapshot.isValid(now: snapshot.savedAt), version == 1, eventID == snapshot.eventID, observedAt == snapshot.observedAt,
              !homeName.isEmpty, !awayName.isEmpty else { return false }
        switch kind {
        case .forecast:
            guard home?.isValid == true, let percent, (0...100).contains(percent),
                  homeScore == nil, awayScore == nil,
                  ["Live", "Scheduled", "Upcoming", "Pregame"].contains(stateLabel) else { return false }
            if let away, away.teamID == home?.teamID || away.abbreviation == home?.abbreviation { return false }
            guard let probability = ExternalSurfaceProbabilityFormat.openWholePercent(
                percent,
                subOne: subOnePercent == true,
                aboveNinetyNine: aboveNinetyNinePercent == true
            ) else { return false }
            return snapshot.title == "\(homeName) win" && snapshot.detail == "\(probability) · \(stateLabel)"
        case .score, .final:
            guard home?.isValid == true, away?.isValid == true,
                  home?.teamID != away?.teamID, home?.abbreviation != away?.abbreviation,
                  percent == nil, let homeScore, let awayScore, homeScore >= 0, awayScore >= 0 else { return false }
            if kind == .score {
                return stateLabel == "Live" && snapshot.title == "\(awayName) at \(homeName)"
                    && snapshot.detail == "Score \(awayScore)–\(homeScore) · Live"
            }
            guard stateLabel == "Final" else { return false }
            if homeScore > awayScore { return snapshot.title == "\(homeName) won" && snapshot.detail == "Final · \(homeScore)–\(awayScore)" }
            if awayScore > homeScore { return snapshot.title == "\(awayName) won" && snapshot.detail == "Final · \(awayScore)–\(homeScore)" }
            return snapshot.title == "\(awayName) at \(homeName)" && snapshot.detail == "Final · tied \(homeScore)–\(awayScore)"
        }
    }

    var subject: String {
        switch kind {
        case .forecast:
            guard let home, home.isValid else { return "" }
            return "\(home.abbreviation) win"
        case .score:
            guard let home, let away, home.isValid, away.isValid else { return "" }
            return "\(away.abbreviation)·\(home.abbreviation)"
        case .final:
            guard let home, let away, home.isValid, away.isValid,
                  let homeScore, let awayScore else { return "" }
            if homeScore > awayScore { return "\(home.abbreviation) won" }
            if awayScore > homeScore { return "\(away.abbreviation) won" }
            return "\(away.abbreviation)·\(home.abbreviation)"
        }
    }
    var value: String {
        switch kind {
        case .forecast:
            return ExternalSurfaceProbabilityFormat.openWholePercent(
                percent,
                subOne: subOnePercent == true,
                aboveNinetyNine: aboveNinetyNinePercent == true
            ) ?? ""
        case .score:
            guard let homeScore, let awayScore else { return "" }
            return "Score \(awayScore)–\(homeScore)"
        case .final:
            guard let homeScore, let awayScore else { return "" }
            // The named winner + Final earns the small slot. Full score is spoken/on tap.
            return homeScore == awayScore ? "Final tie" : "Final"
        }
    }
}

/// Structured large-rectangular (`accessoryRectangular`) reading for #4933.
/// Shows live probability (with optional verified live score), scheduled pregame probability
/// (without fake 0–0), and final result (without stale pre-final probability).
/// Games without odds (and not final) are omitted so the slot falls back to the launcher.
nonisolated struct WatchRectangularReading: Codable, Sendable, Equatable {
    enum Kind: String, Codable, Sendable {
        case liveForecast
        case scheduledForecast
        case finalResult
        case futureForecast
    }

    static let maxSingleLineHeaderCharacters = 26
    static let maxSingleLineMetadataCharacters = 28
    static let maxCompactFutureHeaderCharacters = 20
    static let maxCompactFuturePrimaryCharacters = 17
    static let liveAgeThresholdSeconds: TimeInterval = 120

    let version: Int
    let eventID: Int
    let kind: Kind
    let homeName: String
    let awayName: String
    let home: WatchCompactTeamIdentity?
    let away: WatchCompactTeamIdentity?
    let homePercent: Int?
    let homeScore: Int?
    let awayScore: Int?
    let commenceTime: Date?
    let stateLabel: String
    let observedAt: Date
    let scoreObservedAt: Date?
    let subOnePercent: Bool?
    let aboveNinetyNinePercent: Bool?

    init(
        version: Int,
        eventID: Int,
        kind: Kind,
        homeName: String,
        awayName: String,
        home: WatchCompactTeamIdentity?,
        away: WatchCompactTeamIdentity?,
        homePercent: Int?,
        homeScore: Int?,
        awayScore: Int?,
        commenceTime: Date?,
        stateLabel: String,
        observedAt: Date,
        scoreObservedAt: Date?,
        subOnePercent: Bool? = nil,
        aboveNinetyNinePercent: Bool? = nil
    ) {
        self.version = version
        self.eventID = eventID
        self.kind = kind
        self.homeName = homeName
        self.awayName = awayName
        self.home = home
        self.away = away
        self.homePercent = homePercent
        self.homeScore = homeScore
        self.awayScore = awayScore
        self.commenceTime = commenceTime
        self.stateLabel = stateLabel
        self.observedAt = observedAt
        self.scoreObservedAt = scoreObservedAt
        self.subOnePercent = subOnePercent
        self.aboveNinetyNinePercent = aboveNinetyNinePercent
    }

    func matches(_ snapshot: WatchComplicationSnapshot) -> Bool {
        guard snapshot.isValid(now: snapshot.savedAt),
              version == 1,
              eventID == snapshot.eventID,
              observedAt == snapshot.observedAt,
              !homeName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !awayName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        if let home, !home.isValid { return false }
        if let away, !away.isValid { return false }
        if let home, let away, (home.teamID == away.teamID || home.abbreviation == away.abbreviation) {
            return false
        }
        switch kind {
        case .liveForecast:
            guard stateLabel == "Live",
                  let homePercent, (0...100).contains(homePercent),
                  commenceTime == nil else { return false }
            if homeScore != nil || awayScore != nil || scoreObservedAt != nil {
                guard let hs = homeScore, let ascore = awayScore, hs >= 0, ascore >= 0,
                      let sClock = scoreObservedAt,
                      sClock.timeIntervalSinceReferenceDate.isFinite,
                      sClock <= snapshot.savedAt,
                      abs(sClock.timeIntervalSince(observedAt)) <= Self.liveAgeThresholdSeconds else { return false }
            }
            guard let probability = formattedHomePercent else { return false }
            return snapshot.title == "\(homeName) win" && snapshot.detail == "\(probability) · Live"
        case .scheduledForecast:
            guard ["Scheduled", "Upcoming", "Pregame"].contains(stateLabel),
                  let homePercent, (0...100).contains(homePercent),
                  homeScore == nil, awayScore == nil, scoreObservedAt == nil else { return false }
            if let start = commenceTime, !start.timeIntervalSinceReferenceDate.isFinite { return false }
            guard let probability = formattedHomePercent else { return false }
            return snapshot.title == "\(homeName) win" && snapshot.detail == "\(probability) · \(stateLabel)"
        case .finalResult:
            guard stateLabel == "Final",
                  homePercent == nil,
                  commenceTime == nil,
                  let hs = homeScore, let ascore = awayScore, hs >= 0, ascore >= 0,
                  scoreObservedAt == observedAt else { return false }
            if hs > ascore { return snapshot.title == "\(homeName) won" && snapshot.detail == "Final · \(hs)–\(ascore)" }
            if ascore > hs { return snapshot.title == "\(awayName) won" && snapshot.detail == "Final · \(ascore)–\(hs)" }
            return snapshot.title == "\(awayName) at \(homeName)" && snapshot.detail == "Final · tied \(hs)–\(ascore)"
        case .futureForecast:
            guard stateLabel == "Market",
                  let homePercent, (1...99).contains(homePercent),
                  home == nil, away == nil,
                  homeScore == nil, awayScore == nil,
                  commenceTime == nil, scoreObservedAt == nil,
                  !(subOnePercent == true && aboveNinetyNinePercent == true) else { return false }
            guard let pct = formattedHomePercent else { return false }
            return snapshot.title == homeName && snapshot.detail == "\(awayName) \(pct)"
        }
    }

    var formattedHomePercent: String? {
        ExternalSurfaceProbabilityFormat.openWholePercent(
            homePercent,
            subOne: subOnePercent == true,
            aboveNinetyNine: aboveNinetyNinePercent == true
        )
    }

    /// #13339/#14339 — Deterministic short-title rule for futures markets on Watch
    /// rectangular slots so long titles shorten by rule rather than shrinking fonts.
    static func compactFutureHeader(_ rawTitle: String, limit: Int = maxCompactFutureHeaderCharacters) -> String {
        var text = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return "" }
        if text.hasSuffix("?") {
            text = String(text.dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        let prefixes = [
            "Who will win the ", "Who will win ",
            "Which team will win the ", "Which team will win ",
            "Which country will win the ", "Which country will win ",
            "Will the ", "Will ", "Is the ", "Is ", "Does the ", "Does "
        ]
        for prefix in prefixes where text.range(of: prefix, options: [.anchored, .caseInsensitive]) != nil {
            text = String(text.dropFirst(prefix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            break
        }
        if text.count <= limit { return text }

        let tokens = text.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        if tokens.count > 1, let first = tokens.first, first.count == 4, Int(first) != nil {
            let withoutLeadingYear = tokens.dropFirst().joined(separator: " ")
            if !withoutLeadingYear.isEmpty {
                text = withoutLeadingYear
            }
        }
        if text.count <= limit { return text }

        let replacements: [(String, String)] = [
            ("Presidential Election", "President"),
            ("Democratic Nominee", "Dem Nominee"),
            ("Republican Nominee", "Rep Nominee"),
            ("Championship", "Champ"),
            ("Conference", "Conf"),
            ("Eastern ", "East "),
            ("Western ", "West "),
            ("Northern ", "North "),
            ("Southern ", "South ")
        ]
        for (target, replacement) in replacements {
            if text.count <= limit { break }
            text = text.replacingOccurrences(of: target, with: replacement)
        }
        if text.count <= limit { return text }

        for suffix in [" Winner", " winner"] where text.hasSuffix(suffix) {
            let trimmedSuffix = String(text.dropLast(suffix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedSuffix.isEmpty {
                text = trimmedSuffix
                if text.count <= limit { return text }
            }
        }

        // #14365 — Compact redundant linking phrases when over budget so numbers
        // and dates remain intact.
        let compactLinkers: [(String, String)] = [
            (" be above ", " above "),
            (" be below ", " below "),
            (" be over ", " over "),
            (" be under ", " under "),
            (" be at least ", " at least "),
            (" be by ", " by "),
            (" be in ", " in "),
            (" be on ", " on "),
        ]
        for (target, replacement) in compactLinkers {
            if text.count <= limit { break }
            text = text.replacingOccurrences(of: target, with: replacement)
        }
        if text.count <= limit { return text }

        let words = text.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        var kept: [String] = []
        var total = 0
        for word in words {
            let added = kept.isEmpty ? word.count : word.count + 1
            if total + added <= limit {
                kept.append(word)
                total += added
            } else {
                break
            }
        }
        let containsDigit: (String) -> Bool = { $0.contains(where: \.isNumber) }
        if !kept.contains(where: containsDigit),
           let numIdx = words.firstIndex(where: containsDigit),
           let subject = words.first,
           numIdx > 0 {
            let numberToken = words[numIdx]
            let prevWord = numIdx >= 2 ? words[numIdx - 1] : nil
            if let prevWord {
                let withConnector = "\(subject) \(prevWord) \(numberToken)"
                if withConnector.count <= limit {
                    kept = [subject, prevWord, numberToken]
                } else if "\(subject) \(numberToken)".count <= limit {
                    kept = [subject, numberToken]
                }
            } else if "\(subject) \(numberToken)".count <= limit {
                kept = [subject, numberToken]
            }
        }
        // Trim trailing linker/article/verb fragments while preserving a first-word lead
        // (e.g., two-word headers like "Will win" keep their leading word because `kept.count > 1`).
        let hangingWords: Set<String> = [
            "above", "below", "over", "under", "before", "after", "by", "be",
            "the", "a", "an", "of", "to", "win", "for", "in", "on", "at",
            "with", "from", "is", "are", "and", "or", "will", "as",
        ]
        while kept.count > 1 {
            let tail = kept.last!.trimmingCharacters(in: .punctuationCharacters).lowercased()
            if hangingWords.contains(tail) {
                kept.removeLast()
            } else {
                break
            }
        }
        if !kept.isEmpty {
            return kept.joined(separator: " ")
        }
        return String(text.prefix(limit))
    }

    private static let nonPersonBoundaryWords: Set<String> = [
        "party", "before", "after", "no", "yes", "cut", "hold", "above", "below",
        "over", "under", "rate", "rates", "change", "unchanged", "more", "less",
        "none", "other", "tie", "draw", "between", "by", "in", "on", "at", "for",
        "the", "a", "an", "of", "to", "will", "win", "winner", "nominee", "nomination",
        "champion", "title", "recession", "election", "house", "senate", "control",
        "shutdown", "inflation", "tariff", "tariffs", "ceasefire", "deal", "ban",
        "default", "points", "goals", "total", "spread", "index", "price", "market",
        "open", "close", "day", "week", "month", "year", "january", "february",
        "march", "april", "june", "july", "august", "september", "october",
        "november", "december", "q1", "q2", "q3", "q4",
    ]

    private static let middleSurnameParticles: Set<String> = [
        "de", "da", "del", "la", "van", "von",
    ]

    private static func looksLikePersonOrTeamName(_ words: [String]) -> Bool {
        guard (2...4).contains(words.count),
              let first = words.first,
              let last = words.last else {
            return false
        }
        let cleanFirst = first.trimmingCharacters(in: .punctuationCharacters).lowercased()
        let cleanLast = last.trimmingCharacters(in: .punctuationCharacters).lowercased()
        if nonPersonBoundaryWords.contains(cleanFirst) || nonPersonBoundaryWords.contains(cleanLast) {
            return false
        }
        for (index, word) in words.enumerated() {
            if word.contains("$") || word.contains("%") {
                return false
            }
            let isLast = index == words.count - 1
            let isMiddle = index > 0 && index < words.count - 1
            // Digit+letter club names at the end (e.g. "49ers", "76ers") are valid team names;
            // bare numbers, thresholds, or years are not person or team names.
            if word.contains(where: \.isNumber) {
                let startsWithDigit = word.unicodeScalars.first.map { CharacterSet.decimalDigits.contains($0) } ?? false
                let hasLetter = word.unicodeScalars.contains { CharacterSet.letters.contains($0) }
                if isLast && startsWithDigit && hasLetter {
                    continue
                }
                return false
            }
            if isMiddle && middleSurnameParticles.contains(word.lowercased()) {
                continue
            }
            guard let firstScalar = word.unicodeScalars.first(where: { CharacterSet.letters.contains($0) }),
                  CharacterSet.uppercaseLetters.contains(firstScalar) else {
                return false
            }
        }
        return true
    }

    private static func leftKeepWords(_ words: [String], fallback: String, maxLength: Int) -> String {
        var kept: [String] = []
        var total = 0
        for word in words {
            let added = kept.isEmpty ? word.count : word.count + 1
            if total + added <= maxLength {
                kept.append(word)
                total += added
            } else {
                break
            }
        }
        if !kept.isEmpty {
            return kept.joined(separator: " ")
        }
        return String(fallback.prefix(maxLength))
    }

    /// #14339 / #14365 — Shortens long futures outcome names using registered
    /// `TeamShortName` rules and keeps surnames rather than first names for people.
    static func compactFutureOutcome(
        _ rawOutcome: String,
        percentText: String,
        limit: Int = maxCompactFuturePrimaryCharacters
    ) -> String {
        let trimmed = rawOutcome.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        if trimmed.count + 1 + percentText.count <= limit {
            return trimmed
        }
        let maxName = max(1, limit - percentText.count - 1)
        let rawWords = trimmed.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        // Non-person/team phrases (e.g. "Democratic Party", "Before November", "No change", "Rate cut")
        // must keep their distinctive leading words rather than letting `TeamShortName.short` take the last word.
        if rawWords.count > 1 && !Self.looksLikePersonOrTeamName(rawWords) {
            return Self.leftKeepWords(rawWords, fallback: trimmed, maxLength: maxName)
        }
        let short = TeamShortName.short(trimmed).trimmingCharacters(in: .whitespacesAndNewlines)
        let candidate = (!short.isEmpty && short.count <= trimmed.count) ? short : trimmed
        if candidate.count <= maxName {
            return candidate
        }
        let words = candidate.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        if words.count > 1,
           let lastWord = words.last,
           Self.looksLikePersonOrTeamName(words),
           !TeamShortName.isNonDistinctiveToken(lastWord),
           !TeamShortName.isTwoWordPlaceName(candidate) {
            var keptReversed: [String] = []
            var total = 0
            for word in words.reversed() {
                let added = keptReversed.isEmpty ? word.count : word.count + 1
                if total + added <= maxName {
                    keptReversed.append(word)
                    total += added
                } else {
                    break
                }
            }
            if !keptReversed.isEmpty {
                return keptReversed.reversed().joined(separator: " ")
            }
            return String(lastWord.prefix(maxName))
        }
        return Self.leftKeepWords(words, fallback: candidate, maxLength: maxName)
    }

    /// Matchup or market header line (Line 1), appending verified live score when present on a live probability reading.
    func headerLine(preferCompact: Bool = false) -> String {
        if kind == .futureForecast {
            return preferCompact ? Self.compactFutureHeader(homeName) : homeName
        }
        let fullMatchup = "\(awayName) at \(homeName)"
        let compactMatchup: String? = {
            let awayShort = away.flatMap { $0.isValid ? $0.abbreviation : nil }
            let homeShort = home.flatMap { $0.isValid ? $0.abbreviation : nil }
            guard awayShort != nil || homeShort != nil else { return nil }
            return "\(awayShort ?? awayName) at \(homeShort ?? homeName)"
        }()
        let scoreSuffix: String = {
            guard kind == .liveForecast, let ascore = awayScore, let hs = homeScore else { return "" }
            return " · \(ascore)–\(hs)"
        }()
        if preferCompact, let compactMatchup {
            return compactMatchup + scoreSuffix
        }
        let fullCandidate = fullMatchup + scoreSuffix
        if fullCandidate.count > Self.maxSingleLineHeaderCharacters, let compactMatchup {
            return compactMatchup + scoreSuffix
        }
        return fullCandidate
    }

    /// Primary reading line (Line 2): compact side probability ("SF 64%"), market outcome ("Newsom 23%"), or final result ("Final · SF 4, LA 2").
    func primaryLine(preferCompact: Bool = false, at now: Date) -> String {
        switch kind {
        case .liveForecast:
            guard let pct = formattedHomePercent else { return ExternalSurfaceProbabilityFormat.missingProbabilityText }
            let team = home?.abbreviation ?? homeName
            return "\(team) \(pct)"
        case .scheduledForecast:
            guard let pct = formattedHomePercent else {
                let started = commenceTime.map { $0 <= now } ?? true
                return ExternalSurfaceProbabilityFormat.missingProbabilityText(hasStarted: started)
            }
            let team = home?.abbreviation ?? homeName
            return "\(team) \(pct)"
        case .futureForecast:
            guard let pct = formattedHomePercent else { return ExternalSurfaceProbabilityFormat.missingProbabilityText }
            let outcome = preferCompact ? Self.compactFutureOutcome(awayName, percentText: pct) : awayName
            return "\(outcome) \(pct)"
        case .finalResult:
            guard let hs = homeScore, let ascore = awayScore else { return "Final score unavailable" }
            let homeLabel = home?.abbreviation ?? homeName
            let awayLabel = away?.abbreviation ?? awayName
            if hs > ascore {
                return "Final · \(homeLabel) \(hs), \(awayLabel) \(ascore)"
            }
            return "Final · \(awayLabel) \(ascore), \(homeLabel) \(hs)"
        }
    }

    func isAgedLive(at now: Date) -> Bool {
        guard kind == .liveForecast else { return false }
        let elapsed = now.timeIntervalSince(observedAt)
        return elapsed.isFinite && elapsed > Self.liveAgeThresholdSeconds
    }

    func isAgedFuture(at now: Date) -> Bool {
        guard kind == .futureForecast else { return false }
        let elapsed = now.timeIntervalSince(observedAt)
        return elapsed.isFinite && elapsed > Self.liveAgeThresholdSeconds
    }

    static func asOfClock(_ date: Date, timeZone: TimeZone = .current) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        formatter.dateFormat = "h:mm a"
        return formatter.string(from: date)
    }

    /// Upcoming game start slot wording (#12640): "Today 7:15 PM" same day, "Sun 1:25 PM" within 6 days,
    /// or "Nov 23, 5:15 PM" further out.
    static func upcomingStartClock(_ start: Date, now: Date, timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        if calendar.isDate(start, inSameDayAs: now) {
            return "Today \(asOfClock(start, timeZone: timeZone))"
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        let delta = start.timeIntervalSince(now)
        formatter.dateFormat = delta < 6 * 24 * 3600 ? "EEE h:mm a" : "MMM d, h:mm a"
        return formatter.string(from: start)
    }

    /// Status and observation age line (Line 3). Never uses "Saved", "Stale", or "Checked".
    func metadataLine(at now: Date, timeZone: TimeZone = .current) -> String {
        if kind == .scheduledForecast, let start = commenceTime {
            if now >= start {
                return "Open to update"
            }
            return Self.upcomingStartClock(start, now: now, timeZone: timeZone)
        }
        if isAgedLive(at: now) || isAgedFuture(at: now) {
            return "As of \(Self.asOfClock(observedAt, timeZone: timeZone))"
        }
        let age = Self.compactAge(observedAt: observedAt, now: now) ?? "no time"
        if kind == .finalResult || kind == .futureForecast {
            return age
        }
        return "\(stateLabel) · \(age)"
    }

    func accessibilityDescription(at now: Date, timeZone: TimeZone = .current) -> String {
        switch kind {
        case .liveForecast:
            let scorePart: String = {
                guard let ascore = awayScore, let hs = homeScore else { return "" }
                return " Score \(awayName) \(ascore), \(homeName) \(hs)."
            }()
            let pct = formattedHomePercent.map { spokenProbabilityText($0) } ?? "unavailable"
            if isAgedLive(at: now) {
                let clockText = Self.asOfClock(observedAt, timeZone: timeZone)
                return "\(awayName) at \(homeName).\(scorePart) \(homeName) \(pct). As of \(clockText). Open your game in Bain Luck."
            }
            let age = Self.spokenAge(observedAt: observedAt, now: now) ?? "time unavailable"
            return "\(awayName) at \(homeName).\(scorePart) \(homeName) \(pct). Live, \(age). Open your game in Bain Luck."
        case .scheduledForecast:
            let started = commenceTime.map { $0 <= now } ?? true
            let pct = formattedHomePercent.map { spokenProbabilityText($0) }
                ?? ExternalSurfaceProbabilityFormat.missingProbabilityText(hasStarted: started)
            if let start = commenceTime {
                if now >= start {
                    return "\(awayName) at \(homeName). \(homeName) \(pct). Open to update. Open your game in Bain Luck."
                }
                let startText = Self.upcomingStartClock(start, now: now, timeZone: timeZone)
                return "\(awayName) at \(homeName). \(homeName) \(pct). \(startText). Open your game in Bain Luck."
            }
            let age = Self.spokenAge(observedAt: observedAt, now: now) ?? "time unavailable"
            return "\(awayName) at \(homeName). \(homeName) \(pct). \(stateLabel), \(age). Open your game in Bain Luck."
        case .futureForecast:
            let pct = formattedHomePercent.map { spokenProbabilityText($0) } ?? "unavailable"
            if isAgedFuture(at: now) {
                let clockText = Self.asOfClock(observedAt, timeZone: timeZone)
                return "\(homeName). \(awayName) \(pct). As of \(clockText). Open in Bain Luck."
            }
            let age = Self.spokenAge(observedAt: observedAt, now: now) ?? "time unavailable"
            return "\(homeName). \(awayName) \(pct). \(age). Open in Bain Luck."
        case .finalResult:
            let hs = homeScore ?? 0
            let ascore = awayScore ?? 0
            let age = Self.spokenAge(observedAt: observedAt, now: now) ?? "time unavailable"
            if hs > ascore {
                return "\(awayName) at \(homeName). Final, \(homeName) \(hs), \(awayName) \(ascore). \(age). Open your game in Bain Luck."
            }
            return "\(awayName) at \(homeName). Final, \(awayName) \(ascore), \(homeName) \(hs). \(age). Open your game in Bain Luck."
        }
    }

    static func compactAge(observedAt: Date, now: Date) -> String? {
        let raw = now.timeIntervalSince(observedAt)
        guard raw.isFinite, raw >= 0 else { return nil }
        let seconds = Int(raw)
        if seconds < 60 { return "<1m ago" }
        let minutes = seconds / 60
        if minutes < 60 { return "\(minutes)m ago" }
        let hours = minutes / 60
        if hours < 24 { return "\(hours)h ago" }
        return "\(hours / 24)d ago"
    }

    static func spokenAge(observedAt: Date, now: Date) -> String? {
        let raw = now.timeIntervalSince(observedAt)
        guard raw.isFinite, raw >= 0 else { return nil }
        let seconds = Int(raw)
        if seconds < 60 { return "less than 1 minute ago" }
        let minutes = seconds / 60
        if minutes < 60 { return minutes == 1 ? "1 minute ago" : "\(minutes) minutes ago" }
        let hours = minutes / 60
        if hours < 24 { return hours == 1 ? "1 hour ago" : "\(hours) hours ago" }
        let days = hours / 24
        return days == 1 ? "1 day ago" : "\(days) days ago"
    }

    /// WidgetKit renders each entry at its fixed date. Plan the actual text transitions
    /// without pretending that an unchanged producer reading triggers a reload.
    static func timelineDates(for snapshot: WatchComplicationSnapshot?, now: Date) -> [Date] {
        guard now.timeIntervalSinceReferenceDate.isFinite,
              let snapshot, let reading = snapshot.validatedRectangularReading(now: now) else { return [now] }
        var dates = [now]
        let ageSwitch = reading.observedAt.addingTimeInterval(liveAgeThresholdSeconds + 1)
        if (reading.kind == .liveForecast || reading.kind == .futureForecast), ageSwitch > now {
            dates.append(ageSwitch)
        }
        let horizon = now.addingTimeInterval(7 * 24 * 3600)
        if let start = reading.commenceTime,
           reading.kind == .scheduledForecast,
           start > now, start <= horizon { dates.append(start) }
        // Age changes every minute up to one hour, hourly to one day, then daily.
        // Keep the list finite; WidgetKit requests the next timeline at its end.
        var elapsed = max(0, now.timeIntervalSince(reading.observedAt))
        for _ in 0..<128 {
            let nextElapsed: TimeInterval
            if elapsed < 3600 {
                nextElapsed = (floor(elapsed / 60) + 1) * 60
            } else if elapsed < 24 * 3600 {
                nextElapsed = (floor(elapsed / 3600) + 1) * 3600
            } else {
                nextElapsed = (floor(elapsed / 86400) + 1) * 86400
            }
            let boundary = reading.observedAt.addingTimeInterval(nextElapsed)
            guard boundary > now, boundary <= horizon else { break }
            dates.append(boundary)
            elapsed = nextElapsed
        }
        return Array(Set(dates)).sorted()
    }
}

/// #13339 — Plain-English reason why a chosen pin cannot appear as a live matchup/market card on the Watch face.
/// Every copy string avoids "Your game", "Saved", "Stale", "Checked", and "question" so "no game chosen" and
/// "cannot show your game" never look identical.
nonisolated enum WatchFaceUnavailableReason13339: String, Codable, Sendable, Equatable, CaseIterable {
    case finalEnded = "final_ended"
    case noProbabilityYet = "no_probability_yet"
    case noLiveOdds = "no_live_odds"
    case statusUnsupported = "status_unsupported"
    case waitingForUpdate = "waiting_for_update"
    case sharedStorageUnavailable = "shared_storage_unavailable"

    var complicationHeadline: String {
        switch self {
        case .finalEnded: return "Game ended"
        case .noProbabilityYet: return ExternalSurfaceProbabilityFormat.noProbabilityYetText
        case .noLiveOdds: return ExternalSurfaceProbabilityFormat.missingProbabilityText
        case .statusUnsupported: return "Cannot show game"
        case .waitingForUpdate: return "Needs refresh"
        case .sharedStorageUnavailable: return "Cannot show game"
        }
    }

    var complicationDetail: String {
        "Open Bain Luck"
    }

    var appNotice: String {
        switch self {
        case .finalEnded:
            return "Final games stay on your watch face for 3 hours."
        case .noProbabilityYet:
            return "Cannot show on watch face: no probability yet before game start."
        case .noLiveOdds:
            return "Cannot show on watch face: live win odds are unavailable."
        case .statusUnsupported:
            return "Cannot show on watch face in this game state."
        case .waitingForUpdate:
            return "Cannot show on watch face yet. Tap Refresh."
        case .sharedStorageUnavailable:
            return "Cannot show on watch face: shared Watch storage is unavailable."
        }
    }

    func accessibilityDescription(title: String) -> String {
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if cleanTitle.isEmpty {
            return "\(complicationHeadline). \(complicationDetail)."
        }
        return "\(cleanTitle). \(complicationHeadline). \(complicationDetail)."
    }
}

/// #13339 — Explicit Watch face unavailable-status record written alongside selected-game.json
/// when a reader has chosen a game or market that cannot currently be shown on the Watch face.
nonisolated struct WatchFaceStatusPayload13339: Codable, Sendable, Equatable {
    static let filename = "selected-face-status.json"
    static let maximumBytes = 4 * 1024

    let version: Int
    let targetID: Int
    let title: String
    let reason: WatchFaceUnavailableReason13339
    let updatedAt: Date

    init(
        version: Int = 1,
        targetID: Int,
        title: String,
        reason: WatchFaceUnavailableReason13339,
        updatedAt: Date
    ) {
        self.version = version
        self.targetID = targetID
        self.title = title
        self.reason = reason
        self.updatedAt = updatedAt
    }

    var isValid: Bool {
        version == 1
            && targetID > 0
            && !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && updatedAt.timeIntervalSinceReferenceDate.isFinite
    }

    static func read(from directory: URL?) -> Self? {
        guard let directory, directory.isFileURL else { return nil }
        let file = directory.appendingPathComponent(filename, isDirectory: false)
        do {
            let handle = try FileHandle(forReadingFrom: file)
            defer { try? handle.close() }
            let data = try handle.read(upToCount: maximumBytes + 1) ?? Data()
            guard !data.isEmpty, data.count <= maximumBytes,
                  let value = try? JSONDecoder().decode(Self.self, from: data),
                  value.isValid else { return nil }
            return value
        } catch {
            return nil
        }
    }
}
