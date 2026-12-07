import Foundation

/// The single implementation of ESPN period-string → chart-chip label.
///
/// #1832. This logic existed in THREE places: `OddsChartView`,
/// `ScoreDifferentialChartView`, and web's `lib/periodMarkers.ts`. The two Swift
/// copies had already drifted — the ScoreDifferential copy was missing the
/// plain-ordinal inning branch (`"3rd"`) and all three golf branches (`R1`,
/// `Round 2`, `playoff`) — so the two charts stacked on the SAME event page
/// could label the same period differently, or one could label it and the other
/// fall through to the raw string.
///
/// That is gotcha #128's shape exactly: a rule living in N consumers has N
/// verdicts, and the healthier copy is what hides the broken one. The copies are
/// deleted rather than synchronised; a second implementation that still works is
/// a second implementation that drifts again.
///
/// Web's `lib/periodMarkers.ts` is a THIRD copy and speaks a different
/// vocabulary on purpose-by-accident (`"Top 3rd"` → `T3` there, `3rd` here;
/// it also emits `/Q1` end-forms iOS has never had). Unifying that would change
/// a surface with no reported defect, so it is filed (#1834) rather than done
/// blind here. What IS enforced: exactly one implementation on the iOS side,
/// asserted by `frontend/__tests__/ios/periodLabelSingleSource.test.ts`, which
/// reads the Swift sources.
enum PeriodLabel {
    private static func makeRegex(_ pattern: String, caseInsensitive: Bool = false) -> NSRegularExpression {
        var options: NSRegularExpression.Options = []
        if caseInsensitive {
            options.insert(.caseInsensitive)
        }
        return try! NSRegularExpression(pattern: pattern, options: options)
    }

    private static let monthNamesRegex = makeRegex(
        "January|February|March|April|May|June|July|August|September|October|November|December",
        caseInsensitive: true
    )
    private static let weekdayAtTimeRegex = makeRegex(#"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b.*\bat\b"#, caseInsensitive: true)
    private static let endOrStartOfPrefixRegex = makeRegex(#"^(?:end|start)\s+of\s+"#, caseInsensitive: true)
    private static let numberedOvertimeRegex = makeRegex(#"^(\d+)\w*\s+overtime$"#)
    private static let numberedQuarterRegex = makeRegex(#"^(\d+)\w*\s+[Qq]uarter$"#)
    private static let numberedPeriodRegex = makeRegex(#"^(\d+)\w*\s+[Pp]eriod$"#)
    private static let numberedHalfRegex = makeRegex(#"^(\d+)\w*\s+[Hh]alf$"#)
    private static let inningHalfPrefixRegex = makeRegex(#"^(?:top|bottom|mid|middle|end)\s+(\d+)"#, caseInsensitive: true)
    private static let ordinalRegex = makeRegex(#"^(\d+)(?:st|nd|rd|th)$"#, caseInsensitive: true)
    private static let ordinalInningRegex = makeRegex(#"^(\d+)(?:st|nd|rd|th)\s+inning$"#, caseInsensitive: true)
    private static let roundShortRegex = makeRegex(#"^R\d$"#, caseInsensitive: true)
    private static let roundWordRegex = makeRegex(#"^[Rr]ound\s+(\d+)$"#)
    private static let compactPeriodCodeRegex = makeRegex(#"^(Q\d|P\d|\d+H|OT\d?|HT)$"#, caseInsensitive: true)
    private static let digitsOnlyRegex = makeRegex(#"^\d+$"#)
    private static let columnCompactCodeRegex = makeRegex(#"^(?:Q\d+|P\d+|R\d+|\d+H|OT|OT\d+|\d+OT)$"#, caseInsensitive: true)
    private static let liveInningHalfPrefixRegex = makeRegex(#"^(?:top|bottom|mid|middle|end)\s+\d+"#, caseInsensitive: true)

    private static func firstMatchRange(in string: String, regex: NSRegularExpression) -> Range<String.Index>? {
        let range = NSRange(string.startIndex..., in: string)
        guard let match = regex.firstMatch(in: string, options: [], range: range) else {
            return nil
        }
        return Range(match.range, in: string)
    }

    private struct NormalizeCacheKey: Hashable {
        let stripped: String
        let sport: String?
    }

    private static let cacheLock = NSLock()
    private static let maxCacheEntries = 512
    private static var normalizeCache: [NormalizeCacheKey: String] = [:]
    private static var liveBadgeCache: [String: String] = [:]

    static func resetCachesForTesting() {
        cacheLock.lock()
        normalizeCache.removeAll(keepingCapacity: false)
        liveBadgeCache.removeAll(keepingCapacity: false)
        cacheLock.unlock()
    }

    static var normalizeCacheCountForTesting: Int {
        cacheLock.lock()
        defer { cacheLock.unlock() }
        return normalizeCache.count
    }

    /// Character scan matching `^[\d.:]+\s*-\s*` without compiling or invoking a regex.
    /// Stripping the clock before cache lookup ensures `"11:05 - 1st Quarter"` and
    /// `"11:04 - 1st Quarter"` share one `"1st Quarter"` entry across live game ticks.
    static func strippingLeadingClockPrefix(from trimmed: String) -> String {
        var idx = trimmed.startIndex
        var sawClockChar = false
        while idx < trimmed.endIndex {
            let ch = trimmed[idx]
            if (ch >= "0" && ch <= "9") || ch == "." || ch == ":" || ch.isWholeNumber {
                sawClockChar = true
                idx = trimmed.index(after: idx)
            } else {
                break
            }
        }
        guard sawClockChar else { return trimmed }
        while idx < trimmed.endIndex, trimmed[idx].isWhitespace {
            idx = trimmed.index(after: idx)
        }
        guard idx < trimmed.endIndex, trimmed[idx] == "-" else {
            return trimmed
        }
        idx = trimmed.index(after: idx)
        while idx < trimmed.endIndex, trimmed[idx].isWhitespace {
            idx = trimmed.index(after: idx)
        }
        return String(trimmed[idx...])
    }

    /// Normalize an ESPN period string to a short, self-explaining chip label.
    ///
    /// Returns `""` for anything that is not a period the reader should see —
    /// callers treat empty as "no chip".
    ///
    /// - Parameter sport: the event's sport key (`americanfootball_nfl`, …),
    ///   used for one thing only — completing a BARE period number, which is the
    ///   one input that does not name its own unit. See ``barePeriodUnit``.
    ///   Optional and backward-compatible: without it a bare number renders
    ///   exactly as it did before, so no existing caller changes behaviour by
    ///   not passing one.
    static func normalize(_ raw: String, sport: String? = nil) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        let stripped = strippingLeadingClockPrefix(from: trimmed)
        let key = NormalizeCacheKey(stripped: stripped, sport: sport)
        cacheLock.lock()
        let cached = normalizeCache[key]
        cacheLock.unlock()
        if let cached {
            return cached
        }
        let computed = normalizeStrippedUncached(stripped, sport: sport)
        cacheLock.lock()
        if normalizeCache.count >= maxCacheEntries {
            normalizeCache.removeAll(keepingCapacity: true)
        }
        normalizeCache[key] = computed
        cacheLock.unlock()
        return computed
    }

    static func normalizeUncached(_ raw: String, sport: String? = nil) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        return normalizeStrippedUncached(strippingLeadingClockPrefix(from: trimmed), sport: sport)
    }

    private static func normalizeStrippedUncached(_ stripped: String, sport: String?) -> String {
        var s = stripped

        // Reject pre-game date strings like "Wed, March 25th at 10:00 PM EDT".
        // These leak from ESPN status_detail during game transitions.
        if Self.firstMatchRange(in: s, regex: Self.monthNamesRegex) != nil { return "" }
        if Self.firstMatchRange(in: s, regex: Self.weekdayAtTimeRegex) != nil { return "" }

        // Strip "End of " / "Start of " prefix
        if let prefixRange = Self.firstMatchRange(in: s, regex: Self.endOrStartOfPrefixRegex) {
            s = String(s[prefixRange.upperBound...])
        }

        let lower = s.lowercased()

        // Halftime
        if lower == "halftime" || lower == "half time" || lower == "ht" { return "HT" }

        // Overtime variants
        if lower == "overtime" || lower == "ot" { return "OT" }
        if let match = Self.firstMatchRange(in: lower, regex: Self.numberedOvertimeRegex) {
            return "OT\(s[match].filter(\.isNumber))"
        }

        // Basketball / Football quarters: "1st Quarter" → "Q1"
        if let match = Self.firstMatchRange(in: s, regex: Self.numberedQuarterRegex) {
            return "Q\(s[match].filter(\.isNumber))"
        }
        // Plain ordinals for quarters
        if lower == "1st" { return "Q1" }
        if lower == "2nd" { return "Q2" }
        if lower == "3rd" { return "Q3" }
        if lower == "4th" { return "Q4" }

        // Hockey periods: "1st Period" → "P1"
        if let match = Self.firstMatchRange(in: s, regex: Self.numberedPeriodRegex) {
            return "P\(s[match].filter(\.isNumber))"
        }

        // Soccer halves: "1st Half" → "1H"
        if let match = Self.firstMatchRange(in: s, regex: Self.numberedHalfRegex) {
            return "\(s[match].filter(\.isNumber))H"
        }

        // Baseball innings: "Top 3rd" / "Bottom 3rd" / "Middle 3rd" → "3rd".
        //
        // Ruling 5 (explain or remove): this used to return a BARE DIGIT, so a
        // baseball chart's chip strip read "0 8" — two unlabelled numbers with
        // nothing saying they were innings. An ordinal is one character longer
        // and explains itself.
        if let match = Self.firstMatchRange(in: s, regex: Self.inningHalfPrefixRegex) {
            return inning(s[match].filter(\.isNumber))
        }

        // Plain ordinal inning: "3rd" → "3rd"
        if let match = Self.firstMatchRange(in: s, regex: Self.ordinalRegex) {
            return inning(s[match].filter(\.isNumber))
        }

        // Inning WITH its noun: "4th Inning" → "4th" (#3348, codex 2026-09-22).
        //
        // ESPN's status text says `End of 4th Inning`; the prefix strip above
        // leaves `4th Inning`, which matched nothing here and fell out of the
        // bottom of this function verbatim. So a live MLB chart drew `4th` (from
        // `Top 4th`) AND `4th Inning` as two chips for one inning — read directly
        // off Native297's frame `n297-836-kalshi-t300.png`. The web strips the
        // same noun (`periodMarkers.ts`, the `"End of 8th Inning"` note in #7982).
        // Whole-inning identity is what the chip strip carries; the half is kept
        // for the scrub readout, which reads the raw period string.
        if let match = Self.firstMatchRange(in: s, regex: Self.ordinalInningRegex) {
            return inning(s[match].filter(\.isNumber))
        }

        // Golf round labels: "R1", "R2", "R3", "R4", "PO" (playoff)
        if Self.firstMatchRange(in: s, regex: Self.roundShortRegex) != nil {
            return s.uppercased()
        }
        if let rMatch = Self.firstMatchRange(in: s, regex: Self.roundWordRegex) {
            return "R\(s[rMatch].filter(\.isNumber))"
        }
        if lower == "playoff" { return "PO" }

        // Already short: "Q1", "P2", "1H", "OT", "OT1", etc.
        //
        // The bare-integer arm of this pattern is what let a raw "0" through as
        // a chip reading "0" — a period number of zero is "not started", never
        // something to label. `inning()` drops it.
        if Self.firstMatchRange(in: s, regex: Self.compactPeriodCodeRegex) != nil {
            return s.uppercased()
        }
        if Self.firstMatchRange(in: s, regex: Self.digitsOnlyRegex) != nil {
            return barePeriod(s, sport: sport)
        }

        // Intermission
        if lower.contains("intermission") { return "INT" }

        return s
    }

    /// The label for a **scoreboard column** — `GameSegmentsView`'s "Score by
    /// period" header — as opposed to a chart chip.
    ///
    /// #3273. That card had grown its own parser, which read ESPN's clock PREFIX
    /// as the period number and headed a four-quarter football game
    /// `Q14 · Q8 · Q5 · Q1 ... Q4`. It is expressed here, on top of `normalize`,
    /// so there is still exactly ONE thing that knows how to read a period string;
    /// what differs is only the presentation, and only for two reasons:
    ///
    /// 1. **Innings are digits, not ordinals.** The column is 22pt, sized for two
    ///    digits by UX-P090's geometry — the width that keeps the TOTAL column on
    ///    a 375pt phone. `12th` does not fit where `12` does. A chart chip has the
    ///    room and keeps its self-explaining ordinal.
    /// 2. **A non-period gets no column.** `HT`, `INT`, a golf `PO` and anything
    ///    `normalize` passes through unrecognised (`"Delayed"` reached production
    ///    as a column header) are dropped. A header row is a claim about how the
    ///    game is divided; an unreadable string is not one.
    ///
    /// Deliberately takes no sport key. `basketball_ncaab` plays HALVES and
    /// `basketball_wncaab` plays QUARTERS, so any sport-prefix branch labels one
    /// of them wrong — the noun in the data is the only thing that can be right
    /// for both. Same principle as #3317: gate on what is actually being played.
    ///
    /// Returns `""` for "no column", matching `normalize`'s "no chip" contract.
    static func columnLabel(_ raw: String) -> String {
        let chip = normalize(raw)
        if chip.isEmpty || chip == "HT" || chip == "INT" || chip == "PO" { return "" }

        // "9th" -> "9". The ordinal is the chart's vocabulary, not the column's.
        if let match = Self.firstMatchRange(in: chip, regex: Self.ordinalRegex) {
            return String(chip[match].filter(\.isNumber))
        }

        // Everything a period column may legally say. Anything else is a string
        // `normalize` could not name, and is dropped rather than printed.
        if Self.firstMatchRange(in: chip, regex: Self.columnCompactCodeRegex) != nil {
            return chip
        }
        return ""
    }

    /// The label for the live **status badge** — the red capsule on the event
    /// hero and on every sports feed card.
    ///
    /// #3273, found shooting the live Michigan game while fixing the card below
    /// it: the badge read **"5:11 - 1st Quarter 5:11"**. `StatusBadge` joined the
    /// raw ESPN period to `game_clock`, and the period embeds that same clock —
    /// the third consumer of this string to print it verbatim.
    ///
    /// Differs from `columnLabel` in one deliberate way: **baseball keeps its
    /// half-inning.** "Bottom 7th" tells a reader something "7th" does not, and a
    /// capsule has room for it, where a 22pt scoreboard column does not. That is
    /// also why this is not just `normalize`, which drops the qualifier.
    static func liveBadgeLabel(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        let body = strippingLeadingClockPrefix(from: trimmed)
        cacheLock.lock()
        let cached = liveBadgeCache[body]
        cacheLock.unlock()
        if let cached {
            return cached
        }
        let computed = liveBadgeBodyUncached(body)
        cacheLock.lock()
        if liveBadgeCache.count >= maxCacheEntries {
            liveBadgeCache.removeAll(keepingCapacity: true)
        }
        liveBadgeCache[body] = computed
        cacheLock.unlock()
        return computed
    }

    static func liveBadgeLabelUncached(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        return liveBadgeBodyUncached(strippingLeadingClockPrefix(from: trimmed))
    }

    private static func liveBadgeBodyUncached(_ body: String) -> String {
        // "Bottom 7th" / "End 8th" — kept whole. The `\d` is what keeps
        // "End of 1st Quarter" out of this branch and on the shortening path.
        if Self.firstMatchRange(in: body, regex: Self.liveInningHalfPrefixRegex) != nil {
            return body
        }

        return normalize(body)
    }

    /// The one rule for printing a live period **beside its clock** — the hero
    /// capsule, the nav title, the macOS menu bar, the watch and the widget.
    ///
    /// #4880: on every live soccer match the hero read **`23' 23'`**. ESPN serves
    /// soccer's `period` and `game_clock` as the SAME string (`"25'"` / `"25'"`,
    /// measured on all three live UCL matches, 2026-09-10), and six call sites
    /// joined the pair with a space.
    ///
    /// This is #3273 recurring in the one shape its fix could not cover.
    /// ``liveBadgeLabel`` strips a clock **prefix** (`"5:11 - 1st Quarter"`),
    /// because that is what football sends; soccer's period does not CONTAIN the
    /// clock, it **equals** it, with no separator to find. The old guard tested
    /// for containment-with-a-separator and never for equality.
    ///
    /// Takes both strings because that is the only way to see the collision:
    /// `liveBadgeLabel` alone is handed one string and cannot know what is about
    /// to be printed next to it. Every caller that prints the pair goes through
    /// here, which is what makes the third recurrence unreachable rather than
    /// merely fixed — asserted across all three targets by
    /// `frontend/__tests__/ios/periodLabelSingleSource.test.ts`.
    ///
    /// Returns `nil` for "say nothing about the clock", so each surface keeps its
    /// own fallback (the badge says `LIVE`, the watch says nothing at all).
    static func liveStatusText(period: String?, gameClock: String?) -> String? {
        let label = (period.map(liveBadgeLabel) ?? "")
            .trimmingCharacters(in: .whitespaces)
        var clock = (gameClock ?? "").trimmingCharacters(in: .whitespaces)

        // A clock the reader cannot use. Baseball has none — production serves
        // `game_clock: null` on MLB (measured on 15308638), and ESPN has also
        // sent the literal `"0:00"`, which is what the guard this replaces was
        // written against. Both paths are live, so both are handled here.
        // #11220: basketball's sub-minute clock runs out as `"0.0"`, so a
        // finished NBA game read "Final 0.0". Any clock that is only zeros and
        // separators ("0", "0:00", "0.0", "0:00.0") says nothing.
        if Self.isSpentClock(clock) { clock = "" }
        // #11220 follow-up (#12578): a finished period prints no clock. On
        // event 15344868 production served `period: "Final"` with
        // `game_clock: "12:00"`, and the title read "Final 12:00".
        // A clock that IS the period ("Final" / "FINAL") is the collision rule's
        // below, which prints it once in the clock's own spelling.
        // Read on the RAW period as well as the label: `liveBadgeLabel` turns
        // "End of 4th Quarter" into "Q4", which on its own looks like play
        // (Builder C's review, #12578: "End of 4th Quarter" + "12:00" read "Q4 12:00").
        let raw = (period ?? "").trimmingCharacters(in: .whitespaces)
        if Self.isFinishedPeriod(raw) || Self.isFinishedPeriod(label),
           label.caseInsensitiveCompare(clock) != .orderedSame { clock = "" }

        // THE DEFECT. Drop the LABEL, never the clock: `game_clock` is the field
        // that is always a clock, where `period` is whatever ESPN chose to send.
        let parts = label.caseInsensitiveCompare(clock) == .orderedSame
            ? [clock]
            : [label, clock]

        let text = parts.filter { !$0.isEmpty }.joined(separator: " ")
        return text.isEmpty ? nil : text
    }

    /// #12578 — a period that says the game, or the period, is over: "Final",
    /// "Final/OT", "FT", "Full Time", "AET", "End of 4th Quarter", and the
    /// completed words the server uses (#12585) "Ended" and "Game Over". Whatever
    /// clock is served beside it has nothing left to count.
    static func isFinishedPeriod(_ label: String) -> Bool {
        let text = label.trimmingCharacters(in: .whitespaces).lowercased()
        guard !text.isEmpty else { return false }
        if text.hasPrefix("final") || text.hasPrefix("end of ") { return true }
        return ["ft", "full time", "full-time", "aet", "after extra time", "ended", "game over"].contains(text)
    }

    /// #11220 — a clock that has run out: only zeros, colons and points.
    static func isSpentClock(_ clock: String) -> Bool {
        !clock.isEmpty
            && clock.contains("0")
            && clock.allSatisfy { $0 == "0" || $0 == ":" || $0 == "." }
    }

    // MARK: - A bare period number (#4888)

    /// What a BARE period digit means, by sport, and how far the numbering runs.
    ///
    /// #4888, handed to us by ux/1184 after Alex's 2026-09-09 iPad pass (item 6):
    /// the web's win-probability chart drew dashed rules captioned bare `3` and
    /// `4` and a reader had no way to learn they meant quarters.
    ///
    /// `"3"` alone is genuinely ambiguous — Q3 in football, P3 in hockey, the 3rd
    /// inning in baseball — so the unit cannot be recovered from the string. The
    /// caller knows the sport; this table is what that buys. Everything ELSE
    /// `normalize` handles carries its own noun (`"3rd Quarter"`, `"1st Period"`)
    /// and is read from the noun, never from here — that is why this is the only
    /// place `sport` is consulted, and why `columnLabel`'s "deliberately takes no
    /// sport key" note is untouched by this: its argument is that the noun beats
    /// the sport key wherever a noun exists (`basketball_ncaab` plays halves,
    /// `basketball_wncaab` plays quarters). A bare digit is the one case with no
    /// noun to prefer.
    ///
    /// **`regulation` is not decoration — it is what stops the table lying.**
    /// A sport's numbering runs past its regulation periods into overtime, and
    /// completing those with the regulation unit invents a period that does not
    /// exist: soccer has no `3H`, football no `Q5`. Beyond `regulation` we fall
    /// through to the ordinal, which is vague but true. (The web twin, PR #4916,
    /// has no such bound and can currently emit `3H`; reported to ux, theirs to
    /// take or leave.)
    ///
    /// **Prefix-matched and ORDER-SENSITIVE**, so `basketball_ncaab` — men's
    /// college, which plays two halves — is tested before the `basketball_` row
    /// that gives everyone else quarters. Prefixes, not substrings: as a prefix
    /// `basketball_ncaab` does not match `basketball_wncaab`, which plays
    /// quarters and must keep them.
    ///
    /// **BASEBALL IS DELIBERATELY ABSENT**, and so is every sport nobody has
    /// declared. A bare inning number cannot be completed honestly — `T3` and
    /// `B3` are different moments and the digit does not say which — so baseball
    /// keeps the self-explaining ordinal `inning()` already gives it rather than
    /// gaining a fabricated half. Same rule as `HalvesFromGap.sportPlaysInHalves`
    /// and `SportVocab`: a number in the wrong unit is worse than a vague one
    /// *because it looks sourced*.
    static let barePeriodUnit: [(prefix: String, regulation: Int, label: (Int) -> String)] = [
        ("americanfootball_", 4, { "Q\($0)" }),
        ("icehockey_", 3, { "P\($0)" }),
        ("soccer_", 2, { "\($0)H" }),
        ("basketball_ncaab", 2, { "\($0)H" }),
        ("basketball_", 4, { "Q\($0)" }),
    ]

    /// The sport-aware reading of a bare period number.
    ///
    /// Falls back to ``inning(_:)`` — the behaviour before #4888 — for baseball,
    /// for an unknown or absent sport, and for a number past the sport's
    /// regulation periods. That fallback is the direction worth guarding: a
    /// helper that hardcoded `Q` would pass any test that only checked
    /// `"3"` → `"Q3"`, and would relabel every NHL and MLB chart.
    static func barePeriod<S: StringProtocol>(_ digits: S, sport: String?) -> String {
        let fallback = inning(digits)
        guard let key = sport?.lowercased(), !key.isEmpty,
              let n = Int(digits), n > 0
        else { return fallback }
        for entry in barePeriodUnit where key.hasPrefix(entry.prefix) {
            return n <= entry.regulation ? entry.label(n) : fallback
        }
        return fallback
    }

    /// The header of column `n` (1-based) of a STORED line score — ESPN's
    /// per-period arrays, where the period has no string at all, only a
    /// position (#9067).
    ///
    /// Within regulation the unit comes from ``barePeriodUnit``; baseball is
    /// its inning digit, the column vocabulary ``columnLabel(_:)`` gives it.
    /// Past regulation the first extra period is `OT`, the next `2OT` — the
    /// spelling `columnLabel` already admits. Whether a sport's extras are
    /// overtimes at all is the CALLER's question (`StoredLineScore` refuses
    /// soccer's extra time and an NHL fifth entry); this only names them.
    /// `nil` for a sport nobody has declared.
    static func lineScoreColumn(_ n: Int, sport: String?) -> String? {
        guard n > 0 else { return nil }
        let key = sport?.lowercased() ?? ""
        if key.hasPrefix("baseball_") { return String(n) }
        guard let entry = barePeriodUnit.first(where: { key.hasPrefix($0.prefix) }) else {
            return nil
        }
        if n <= entry.regulation { return entry.label(n) }
        let extra = n - entry.regulation
        return extra == 1 ? "OT" : "\(extra)OT"
    }

    /// Render an inning number as a self-explaining ordinal. A non-positive or
    /// unparseable inning is not a period and yields `""` (no chip).
    static func inning<S: StringProtocol>(_ digits: S) -> String {
        guard let n = Int(digits), n > 0 else { return "" }
        return "\(n)\(ordinalSuffix(n))"
    }

    /// #10549 — a football or basketball chip as VoiceOver should say it
    /// ("Q2" and "1H" are read as letters). Any other chip is spoken as drawn.
    static func spoken(_ chip: String) -> String {
        if chip == "HT" { return "Halftime" }
        if chip.hasSuffix("H"), let n = Int(chip.dropLast()), n > 0 { return "\(n)\(ordinalSuffix(n)) half" }
        if chip == "OT" { return "Overtime" }
        if chip.hasPrefix("OT"), let n = Int(chip.dropFirst(2)), n > 0 { return "\(n)\(ordinalSuffix(n)) overtime" }
        if chip.hasPrefix("Q"), let n = Int(chip.dropFirst()), n > 0 { return "\(n)\(ordinalSuffix(n)) quarter" }
        return chip
    }

    static func ordinalSuffix(_ n: Int) -> String {
        let mod100 = n % 100
        if (11...13).contains(mod100) { return "th" }
        switch n % 10 {
        case 1: return "st"
        case 2: return "nd"
        case 3: return "rd"
        default: return "th"
        }
    }

    // MARK: - Asking what a period IS, rather than what to call it (#7943)

    /// Whether this raw period string is the boundary at the END of the first
    /// half.
    ///
    /// Lives here, and not beside its one caller (``HalfScores``), because this
    /// file is the single source of ESPN period vocabulary — the rule
    /// `periodLabelSingleSource` enforces and the reason stated at the top of
    /// this file. A second file that reads the same clock strings is a second
    /// verdict on them, which is gotcha #128's shape however narrow its
    /// question. The question is genuinely a different one — "is this the
    /// halftime boundary" rather than "what chip do I draw" — so it is its own
    /// section rather than a branch of `normalize`.
    ///
    /// 🔴 `"end of 2nd"` IS NOT A SAFE TEST, and web's `computeHalfScores` uses
    /// exactly that. It matches `"End of 2nd Quarter"` (the halftime boundary,
    /// correct) AND `"End of 2nd Half"` — FULL TIME in the two-half vocabulary
    /// soccer and several others use, which ``columnLabel`` already handles a
    /// few lines up. Under the loose test a finished match hands its FINAL score
    /// back as its first-half score and the second half subtracts to 0–0. So the
    /// quarter form is spelled in full and the half form is refused by name.
    ///
    /// ⚠️ WHICH OF THOSE TWO IS DOING THE WORK, because they are not equal.
    /// **Spelling the quarter form in full is the load-bearing one.** The
    /// refusal line below is belt-and-braces: at HEAD no string containing
    /// `"2nd half"` reaches a `true` even without it, so deleting it changes no
    /// answer (it is an equivalent mutation, and the mutation harness for
    /// #7943 says so rather than claiming a kill it did not get). It earns its
    /// place only against a future edit that shortens the quarter clause — and
    /// the assertion that actually catches that edit is
    /// `"End of 2nd Period"`, a three-period sport's boundary, which this
    /// refusal line CANNOT catch. Do not read the line below as the guard.
    static func isFirstHalfBoundary(_ raw: String) -> Bool {
        let lower = raw.lowercased().trimmingCharacters(in: .whitespaces)
        if lower.contains("2nd half") || lower.contains("second half") { return false }
        if lower == "ht" { return true }
        if lower.contains("halftime") || lower.contains("half time") { return true }
        if lower.contains("end of 2nd quarter") || lower.contains("end of second quarter") { return true }
        if lower.contains("end of 1st half") || lower.contains("end of first half") { return true }
        return false
    }

    /// Whether this raw period string is played after regulation.
    ///
    /// Named for the attribute and not for the word it matches: it is true of a
    /// shootout and of penalties, neither of which is "overtime", and a reader
    /// of the call site should not have to know which nouns the body lists.
    static func isAfterRegulation(_ raw: String) -> Bool {
        let lower = raw.lowercased()
        if lower.contains("overtime") || lower.contains("shootout") || lower.contains("penalt") {
            return true
        }
        // `OT`, `2OT`, `End of 3OT`, `7:12 - OT` — the TOKEN, never a substring
        // of a longer word: a bare `contains("ot")` is true of "promotion",
        // "not started" and "bottom 4th".
        let tokens = lower.split(whereSeparator: { !$0.isLetter && !$0.isNumber })
        return tokens.contains { token in
            token == "ot" || (token.count <= 3 && token.hasSuffix("ot") && token.dropLast(2).allSatisfy(\.isNumber))
        }
    }

    /// Whether a served soccer period string represents in-play regulation
    /// (1st/2nd half, halftime, minute 0–90, or 45+/90+ stoppage) — pinned in
    /// `WidgetsWatchCalibration214A1Tests` to `LiveProjectedFinalAdmission2920.soccerPhase`.
    nonisolated static func isSoccerRegulationPeriod(_ raw: String?) -> Bool {
        let text = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let regPhases: Set<String> = [
            "1st half", "2nd half", "first half", "second half",
            "1h", "2h", "ht", "halftime", "half time", "half-time",
        ]
        if regPhases.contains(text) { return true }
        let chars = Array(text)
        var i = 0
        func digits(max: Int) -> Int? {
            var value = 0, count = 0
            while i < chars.count, count < max,
                  let ascii = chars[i].asciiValue, ascii >= 48, ascii <= 57 {
                value = value * 10 + Int(ascii - 48)
                count += 1
                i += 1
            }
            if i < chars.count, let ascii = chars[i].asciiValue, ascii >= 48, ascii <= 57 {
                return nil
            }
            return count > 0 ? value : nil
        }
        func skipSpace() { while i < chars.count, chars[i].isWhitespace { i += 1 } }

        guard let minute = digits(max: 3) else { return false }
        if i < chars.count, chars[i] == "'" { i += 1 }
        if i == chars.count { return minute <= 90 }
        skipSpace()
        guard i < chars.count, chars[i] == "+" else { return false }
        i += 1
        skipSpace()
        guard digits(max: 2) != nil else { return false }
        if i < chars.count, chars[i] == "'" { i += 1 }
        guard i == chars.count else { return false }
        return minute == 45 || minute == 90
    }
}

// MARK: - Halves inferred from a gap (#3317)

/// The `1H` / `HT` / `2H` markers a pause in the reading stream implies.
///
/// **A GAP SAYS "PLAY STOPPED". IT NEVER SAYS "THIS IS SOCCER."** That confusion
/// is the whole of #3317: `OddsChartView` inserted soccer's halves whenever it
/// held no period data and saw one gap over eight minutes, so a **Major League
/// Baseball** chart drew `1H` and `2H` — photographed on the live Giants–Mets
/// game 15296786, 2026-09-05, `artifacts-native-028/n028-BEFORE-mets.png`.
///
/// The guard that was already here only half worked, and its own comment says
/// why it was added: baseball inning markers are numeric, so soccer's `2H` used
/// to *overwrite* correct innings. Requiring `firstSeen.isEmpty` protected a
/// baseball game that HAS innings and did nothing for one that has none — and
/// empty markers plus a long pause is the ordinary shape of a televised
/// baseball game (between innings, pitching changes, replay reviews).
///
/// **MEASURED, 2026-09-05, on the eight live MLB event rows of the afternoon:**
/// two fire this inference right now (15296785 Cubs–Marlins, 872s and 638s
/// gaps, `has_period = 0`), four carry real period data and are untouched, and
/// two more were early enough not to have met the row floor yet. It is not a
/// corner case.
///
/// **THE INTENDED CASE CURRENTLY HAS NO DATA, AND THAT IS STATED RATHER THAN
/// ASSUMED.** Measured the same day: zero soccer events had any `espn_snapshots`
/// row in seven days, and `espn_history`'s supplement path only reads the `mlb`
/// and `stat_model` win-prob sources, neither of which serves soccer (of seven
/// live soccer matches sampled, one had win-prob rows at all — Kalshi, with no
/// game state). So this branch is dormant for the sport it was written for and
/// fired only on sports it was wrong about. It is GATED rather than deleted so
/// the capability survives the day soccer's stream returns; the soccer arm below
/// is therefore pinned by a fixture, never by production evidence.
///
/// The WEB has never had any of this: `frontend/lib/periodMarkers.ts` derives
/// boundaries from real period data on four sources and invents nothing. This
/// narrows a native-only invention rather than diverging from web.
enum HalvesFromGap {

    /// A pause longer than this is the candidate interval.
    static let minimumGapSeconds: TimeInterval = 480

    /// Below this many readings a single gap is a sync hiccup, not a half-time.
    static let minimumReadings = 5

    /// Whether a sport divides regulation into two halves with an interval —
    /// the only shape `1H`/`HT`/`2H` can be true of.
    ///
    /// **FAILS CLOSED.** An unrecognised or absent sport key returns `false`.
    /// Drawing no chips is an honest absence; drawing another sport's
    /// vocabulary is a number in the wrong unit, which `SportVocab`'s own thesis
    /// calls worse than an absent one *because it looks sourced*.
    ///
    /// Soccer only, deliberately. Every one of the 176 sport keys in the
    /// database that is soccer is `soccer_`-prefixed (measured 2026-09-05: 60 of
    /// them, and no non-soccer key contains `mls`/`epl`/`uefa`/`fifa`), so the
    /// substring is exact rather than approximate. Other halves sports — rugby,
    /// handball, NCAA basketball — are absent on purpose: none of them has ever
    /// reached this code, and adding a sport on a guess is the mistake this
    /// function exists to undo. Adding one when it is measured is one line.
    static func sportPlaysInHalves(_ sportKey: String?) -> Bool {
        guard let key = sportKey?.lowercased(), !key.isEmpty else { return false }
        return key.contains("soccer")
    }

    /// The halves implied by the first qualifying pause, oldest first — or `[]`,
    /// which is the usual and correct answer.
    ///
    /// Pure and total so the rule can be pinned in both directions rather than
    /// inspected through a rendered chart; `dates` need not be sorted.
    static func markers(
        sportKey: String?,
        espnDates: [Date]
    ) -> [(label: String, date: Date)] {
        guard sportPlaysInHalves(sportKey) else { return [] }
        let dates = espnDates.sorted()
        guard dates.count >= minimumReadings, let first = dates.first else { return [] }
        for index in 1..<dates.count {
            let gap = dates[index].timeIntervalSince(dates[index - 1])
            guard gap > minimumGapSeconds else { continue }
            return [
                ("1H", first),
                ("HT", dates[index - 1].addingTimeInterval(gap / 2)),
                ("2H", dates[index]),
            ]
        }
        return []
    }
}
