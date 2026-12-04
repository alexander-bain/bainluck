import Foundation

/// `#14518` (`592: A`): reader-facing `"chance"` label beside the probability figure
/// on the Discover market card hero and the Market Details page hero.
///
/// Active markets keep `<1%` / `>99%` from `formatProbability(_:renderedPercent:)`
/// followed by `"chance"`, while settled markets preserve the resolved `"100%"`
/// figure (`percentNumber(_:renderedPercent:)`) with no trailing `"chance"`.
enum MarketChanceLabel14518 {
    nonisolated static let unitWord = "chance"
    nonisolated static let outcomeColumnHeading = "Chance"

    /// Call 125 (`#14518`): Show `"Chance"` once as a right-aligned column heading
    /// over multi-outcome percentage rows when 2+ outcomes carry an active price.
    nonisolated static func showsOutcomeColumnHeading(
        pricedOutcomeCount: Int,
        isResolved: Bool = false
    ) -> Bool {
        !isResolved && pricedOutcomeCount > 1
    }

    /// Returns the probability string without its trailing `"%"` so the hero can
    /// render the numeral and `"%"` with their tuned typography while appending
    /// `"chance"` beside them.
    nonisolated static func heroPercentNumber(
        probability: Double?,
        renderedPercent: Int?,
        isResolved: Bool = false,
        activeFallback: String? = nil,
        resolvedNumber: String? = nil
    ) -> String {
        if isResolved {
            if let resolvedNumber { return resolvedNumber }
            guard let probability else { return "\(renderedPercent ?? 0)" }
            return percentNumber(probability * 100, renderedPercent: renderedPercent)
        }
        guard let probability else { return activeFallback ?? "\(renderedPercent ?? 0)" }
        let formatted = formatProbability(probability, renderedPercent: renderedPercent)
        if formatted.hasSuffix("%") {
            return String(formatted.dropLast())
        }
        return formatted
    }

    /// Guard string: e.g. `"74% chance"`, `"<1% chance"`, `">99% chance"`,
    /// or `"100%"` when resolved.
    nonisolated static func heroChanceText(
        probability: Double?,
        renderedPercent: Int?,
        isResolved: Bool = false
    ) -> String {
        let num = heroPercentNumber(
            probability: probability,
            renderedPercent: renderedPercent,
            isResolved: isResolved
        )
        if isResolved {
            return "\(num)%"
        }
        return "\(num)% \(unitWord)"
    }

    /// Spoken VoiceOver phrasing: e.g. `"74 percent chance"`,
    /// `"less than 1 percent chance"`, `"more than 99 percent chance"`,
    /// or `"100 percent"` when resolved.
    nonisolated static func heroAccessibilityLabel(
        probability: Double?,
        renderedPercent: Int?,
        isResolved: Bool = false
    ) -> String {
        let num = heroPercentNumber(
            probability: probability,
            renderedPercent: renderedPercent,
            isResolved: isResolved
        )
        let spokenPercent = spokenProbabilityText("\(num)%")
        if isResolved {
            return spokenPercent
        }
        return "\(spokenPercent) \(unitWord)"
    }
}
