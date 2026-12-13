import Foundation

/// Player entry used by group/table-aware Daily Game result lines (`frontend/lib/guess/roast.ts`, ruling 429: A).
nonisolated struct DailyGameRoastPlayer14803: Equatable, Sendable {
    let name: String
    let guesses: [Int?]

    init(name: String, guesses: [Int?]) {
        self.name = name
        self.guesses = guesses
    }
}

/// #14803 Row 1 + #14822 (ruling 429: A) — fills server-authored Daily Game roast templates matching `frontend/lib/guess/roast.ts`.
///
/// Server `chance` cards carry templates with `{g}`, `{w}`, `{d}`, `{n}`, and grammar helpers
/// (`{has}`, `{is}`, `{was}`, `{s}`). Any line that still holds an unfilled `{...}` token after
/// substitution fails closed (`nil`) rather than showing raw braces to a player.
nonisolated enum DailyGameRoast14803 {

    static let coinName = "Pure Luck"
    private static let placeholderPattern = try? NSRegularExpression(pattern: "\\{(\\w+)\\}")
    private static let generatedPlayerNamePattern = try? NSRegularExpression(
        pattern: "^Player\\s+[0-9]+$",
        options: [.caseInsensitive]
    )

    /// Matches `spokenNames` in `frontend/lib/guess/engine.ts`:
    /// uses each player's first word, except made-up `"Player <number>"` names which stay whole,
    /// unless any two players share a spoken form (case-insensitively), in which case everyone keeps
    /// their full name.
    static func spokenNames(_ names: [String]) -> [String: String] {
        let firstWords = names.map { raw -> String in
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if isGeneratedPlayerName(trimmed) {
                return trimmed
            }
            return trimmed.split(whereSeparator: { $0 == " " }).first.map(String.init) ?? trimmed
        }
        let hasClash = Set(firstWords.map { $0.lowercased() }).count != firstWords.count
        var resolved: [String: String] = [:]
        for (index, name) in names.enumerated() {
            resolved[name] = hasClash ? name : firstWords[index]
        }
        return resolved
    }

    private static func isGeneratedPlayerName(_ trimmed: String) -> Bool {
        guard let pattern = generatedPlayerNamePattern else { return false }
        let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
        return pattern.firstMatch(in: trimmed, range: range) != nil
    }

    /// Matches `sayNames` in `frontend/lib/guess/roast.ts`.
    static func sayNames(_ names: [String], everyone: Bool = false) -> String {
        let effective = names.isEmpty ? ["You"] : names
        if everyone && effective.count >= 3 {
            return "all of you"
        }
        if effective.count > 3 {
            return "\(effective[0]), \(effective[1]) and \(effective.count - 2) others"
        }
        switch effective.count {
        case 1:
            return effective[0]
        case 2:
            return "\(effective[0]) and \(effective[1])"
        default:
            return "\(effective[0]), \(effective[1]) and \(effective[2])"
        }
    }

    /// Mirrors `fillLine` in `frontend/lib/guess/roast.ts` (`roastFor`), returning `nil` if any
    /// unknown or malformed `{...}` token remains after substitution.
    static func fillLine(
        _ template: String,
        names: [String],
        values: [String: String] = [:],
        everyone: Bool = false
    ) -> String? {
        let effectiveNames = names.isEmpty ? ["You"] : names
        let said = sayNames(effectiveNames, everyone: everyone)
        let usesPluralVerb = effectiveNames.count > 1
            || (effectiveNames.count == 1 && said.lowercased() == "you")

        var substitutions: [String: String] = [
            "s": usesPluralVerb ? "" : "s",
            "has": usesPluralVerb ? "have" : "has",
            "is": usesPluralVerb ? "are" : "is",
            "was": usesPluralVerb ? "were" : "was",
        ]
        for (key, value) in values {
            substitutions[key] = value
        }

        guard let placeholderPattern else {
            return (template.contains("{") || template.contains("}")) ? nil : template
        }

        let nsTemplate = template as NSString
        let matches = placeholderPattern.matches(
            in: template,
            range: NSRange(location: 0, length: nsTemplate.length)
        )

        var output = ""
        var cursor = 0
        for match in matches {
            let fullRange = match.range(at: 0)
            let keyRange = match.range(at: 1)
            output += nsTemplate.substring(with: NSRange(location: cursor, length: fullRange.location - cursor))

            let key = nsTemplate.substring(with: keyRange)
            if key == "n" {
                let before = nsTemplate.substring(with: NSRange(location: 0, length: fullRange.location))
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let opensSentence = before.isEmpty || [".", "!", "?"].contains(before.last!)
                if said.lowercased() == "you" {
                    output += opensSentence ? "You" : "you"
                } else if opensSentence, let first = said.first {
                    output += String(first).uppercased() + said.dropFirst()
                } else {
                    output += said
                }
            } else if let replacement = substitutions[key] {
                output += replacement
            } else {
                // Unknown token — fail closed so raw braces never reach a player.
                return nil
            }

            cursor = fullRange.location + fullRange.length
        }
        output += nsTemplate.substring(from: cursor)

        // Malformed or unmatched braces (`{`, `}`) also fail closed.
        if output.contains("{") || output.contains("}") {
            return nil
        }
        let trimmed = output.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    static let duoEarnedMiss = 40
    static let howlerMissThreshold = 30

    private static let exactTemplates: [String] = [
        "{n} said {g}. The world says {w}. Either {n} {is} a genius or {n} {is} the world.",
        "Dead on at {g}. {n} {has} clearly played this before.",
        "{n} matched the world to the point. Check {n} for notes.",
    ]

    private static func shownValue(for card: DailyGameCard12619, value: Int) -> String {
        card.kind == .count ? "\(value)" : "\(value)%"
    }

    /// Mirrors `earnsLine` in `frontend/lib/guess/roast.ts` for single-slider cards (`chance` and `count`):
    /// a line is earned only when the guess scores 0 points. Tap cards never earn a line.
    private static func singleSliderEarnsLine(card: DailyGameCard12619, guess: Int) -> Bool {
        (card.kind == .chance || card.kind == .count)
            && DailyGameScoring12619.pointsFor(card, guess: guess) == 0
    }

    /// Renders a two-slider `.duo` card's result line matching `frontend/lib/guess/roast.ts` (`earnsLine` + `farLine`):
    /// - Earned when `pointsFor == 0` OR either slider missed by `>= 40` (`duoEarnedMiss`).
    /// - Emits `roastFlip` when non-tied guess and answers point in opposite directions (`(a > b) != (wa > wb)`).
    /// - Otherwise emits `roastFar` naming `{part}`, `{g}` (`%`), `{w}` (`%`), and `{d}` for the worse slider.
    static func renderDuoLine(
        for card: DailyGameCard12619,
        guess: Int,
        names: [String],
        everyone: Bool = false
    ) -> String? {
        guard card.kind == .duo,
              card.parts.count >= 2,
              DailyGameScoring12619.isValidGuess(card, guess: guess) else {
            return nil
        }

        let worstMiss = DailyGameScoring12619.missFor(card, guess: guess)
        let points = DailyGameScoring12619.pointsFor(card, guess: guess)
        guard points == 0 || worstMiss >= duoEarnedMiss else {
            return nil
        }

        let (a, b) = DailyGameScoring12619.duoParts(guess)
        let wa = card.parts[0].answer ?? card.parts[0].percent ?? 0
        let wb = card.parts[1].answer ?? card.parts[1].percent ?? 0
        let flipped = a != b && wa != wb && (a > b) != (wa > wb)

        if flipped,
           let rawFlip = card.roastFlip?.trimmingCharacters(in: .whitespacesAndNewlines),
           !rawFlip.isEmpty {
            return fillLine(
                rawFlip,
                names: names,
                values: ["d": "\(worstMiss)"],
                everyone: everyone
            )
        }

        let second = abs(b - wb) > abs(a - wa)
        let part = card.parts[second ? 1 : 0]
        let trimmedShort = part.short?.trimmingCharacters(in: .whitespacesAndNewlines)
        let partShort = (trimmedShort?.isEmpty == false) ? trimmedShort! : part.label
        let partAnswer = second ? wb : wa
        let partGuess = second ? b : a

        guard let rawFar = card.roastFar?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawFar.isEmpty else {
            return nil
        }

        return fillLine(
            rawFar,
            names: names,
            values: [
                "part": partShort,
                "g": "\(partGuess)%",
                "w": "\(partAnswer)%",
                "d": "\(worstMiss)",
            ],
            everyone: everyone
        )
    }

    /// Selects and fills a slider (`chance`, `count`, or `duo`) card's result line matching
    /// `frontend/lib/guess/roast.ts` (`exactLine` -> `farLine`).
    static func renderLine(
        for card: DailyGameCard12619,
        cardIndex: Int = 0,
        guess: Int?,
        playerName: String?
    ) -> String? {
        let resolvedName = DailyGameChallengeLink639A.cleanNickname(playerName) ?? "You"
        if card.kind == .duo {
            guard let guess else { return nil }
            return renderDuoLine(for: card, guess: guess, names: [resolvedName], everyone: true)
        }
        guard let guess,
              card.kind == .chance || card.kind == .count,
              let answer = card.answer,
              DailyGameScoring12619.isValidGuess(card, guess: guess) else {
            return nil
        }

        if guess == answer {
            let safeIndex = ((cardIndex % exactTemplates.count) + exactTemplates.count) % exactTemplates.count
            let shown = shownValue(for: card, value: answer)
            return fillLine(
                exactTemplates[safeIndex],
                names: [resolvedName],
                values: ["g": shown, "w": shown],
                everyone: true
            )
        }

        guard singleSliderEarnsLine(card: card, guess: guess) else {
            return nil
        }

        let miss = abs(guess - answer)
        let template = guess > answer ? card.roastHigh : card.roastLow
        guard let rawTemplate = template?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawTemplate.isEmpty else {
            return nil
        }

        return fillLine(
            rawTemplate,
            names: [resolvedName],
            values: [
                "g": "\(guess)",
                "w": "\(answer)",
                "d": "\(miss)",
            ],
            everyone: true
        )
    }

    /// Multi-player group/shared-guess line matching `roastFor` (`exactLine` -> `farLine`) in
    /// `frontend/lib/guess/roast.ts` (ruling 429: A):
    /// - Supports both `.chance` and `.count` cards with `spokenNames` first words (full names on clash).
    /// - Emits `EXACT_LINES[cardIndex % 3]` for exact hitters unless another `.chance` player missed by `>= 30`.
    /// - Otherwise emits the worst zero-point miss's server line, naming everyone tied on that guess.
    static func renderLine(
        for card: DailyGameCard12619,
        cardIndex: Int,
        players: [DailyGameRoastPlayer14803]
    ) -> String? {
        guard cardIndex >= 0 else { return nil }
        let humans = players.filter {
            $0.name.trimmingCharacters(in: .whitespacesAndNewlines).caseInsensitiveCompare(coinName) != .orderedSame
        }
        guard !humans.isEmpty else { return nil }

        let cleanedNames = humans.map { DailyGameChallengeLink639A.cleanNickname($0.name) ?? "You" }
        let spoken = spokenNames(cleanedNames)

        struct Slot {
            let said: String
            let guess: Int
            let miss: Int
        }

        if card.kind == .duo {
            var duoSlots: [Slot] = []
            for (index, player) in humans.enumerated() {
                guard cardIndex < player.guesses.count,
                      let guess = player.guesses[cardIndex],
                      DailyGameScoring12619.isValidGuess(card, guess: guess) else {
                    continue
                }
                let cleanName = cleanedNames[index]
                let saidName = spoken[cleanName] ?? cleanName
                duoSlots.append(Slot(said: saidName, guess: guess, miss: DailyGameScoring12619.missFor(card, guess: guess)))
            }
            guard !duoSlots.isEmpty,
                  let worstMiss = duoSlots.map(\.miss).max(),
                  let firstWorst = duoSlots.first(where: { $0.miss == worstMiss }) else {
                return nil
            }
            let sameGuessGroup = duoSlots.filter { $0.guess == firstWorst.guess }
            return renderDuoLine(
                for: card,
                guess: firstWorst.guess,
                names: sameGuessGroup.map(\.said),
                everyone: sameGuessGroup.count == duoSlots.count
            )
        }

        guard card.kind == .chance || card.kind == .count,
              let answer = card.answer else {
            return nil
        }

        var slots: [Slot] = []
        for (index, player) in humans.enumerated() {
            guard cardIndex < player.guesses.count,
                  let guess = player.guesses[cardIndex],
                  DailyGameScoring12619.isValidGuess(card, guess: guess) else {
                continue
            }
            let cleanName = cleanedNames[index]
            let saidName = spoken[cleanName] ?? cleanName
            slots.append(Slot(said: saidName, guess: guess, miss: abs(guess - answer)))
        }
        guard !slots.isEmpty, let worstMiss = slots.map(\.miss).max() else {
            return nil
        }

        if !(card.kind == .chance && worstMiss >= howlerMissThreshold) {
            let exactGroup = slots.filter { $0.guess == answer }
            if !exactGroup.isEmpty {
                let safeIndex = ((cardIndex % exactTemplates.count) + exactTemplates.count) % exactTemplates.count
                let shown = shownValue(for: card, value: answer)
                return fillLine(
                    exactTemplates[safeIndex],
                    names: exactGroup.map(\.said),
                    values: ["g": shown, "w": shown],
                    everyone: exactGroup.count == slots.count
                )
            }
        }

        guard let firstWorst = slots.first(where: { $0.miss == worstMiss }),
              singleSliderEarnsLine(card: card, guess: firstWorst.guess) else {
            return nil
        }

        let template = firstWorst.guess > answer ? card.roastHigh : card.roastLow
        guard let rawTemplate = template?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawTemplate.isEmpty else {
            return nil
        }

        let sameGuessGroup = slots.filter { $0.guess == firstWorst.guess }
        let saidNames = sameGuessGroup.map(\.said)
        let everyone = sameGuessGroup.count == slots.count

        return fillLine(
            rawTemplate,
            names: saidNames,
            values: [
                "g": "\(firstWorst.guess)",
                "w": "\(answer)",
                "d": "\(worstMiss)",
            ],
            everyone: everyone
        )
    }
}
