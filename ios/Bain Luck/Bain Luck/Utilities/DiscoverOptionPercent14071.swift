import Foundation

/// #14071: the whole percent that a Discover card prints for one option, so that it is the number
/// on the market's own page.
///
/// A ladder's rungs, and the rows of a board of dates, come with a chance only. Rounded here a
/// second time it can be another number: 80% on the card, 79% on the page it opens. The percent is
/// in the same answer, in one of two other places: with the option when it is one of the three
/// likeliest, or with its row in `distribution_outcomes`. A one-winner market sends each option's
/// share of 100 on those rows, also below the three likeliest.
///
/// Two options at one price can have two different shares, so an option's own percent comes first.
/// One without its own takes the percent of a likeliest option at the same price, or four dates at
/// 98.5% would read 98, 98, 98 and 99. The website does that too (`servedPercentFor` in
/// `lib/discover/futuresBoard.ts`). Any other option is rounded as the market's page rounds it.
nonisolated enum DiscoverOptionPercent14071 {
    static func of(_ label: String, at probability: Double?, in market: FeedFuturesData) -> Int? {
        guard let probability else { return nil }
        let likeliest = (market.topOutcomes ?? []).filter { $0.probability == probability }
        let rows = (market.discoverCard?.distributionOutcomes ?? []).filter { $0.probability == probability }
        let name = key(label)
        return likeliest.first(where: { key($0.name) == name })?.renderedPercent
            ?? rows.first(where: { key($0.label) == name })?.renderedPercent
            ?? likeliest.compactMap(\.renderedPercent).first
            ?? rounded(probability, in: market)
    }

    /// When each date is a yes-or-no market of its own, its page gives the spare point of a half to
    /// No: 79.5% is 79%. The server says so with the three likeliest dates only. When one of those
    /// is on a half and came with the lower number, the half of another date goes down too.
    private static func rounded(_ probability: Double, in market: FeedFuturesData) -> Int? {
        let nearest = renderedPercent(probability)
        guard market.mutuallyExclusive != true, isOnAHalf(probability) else { return nearest }
        let halvesGoDown = (market.topOutcomes ?? []).contains { option in
            guard let price = option.probability, isOnAHalf(price), let sent = option.renderedPercent else { return false }
            return renderedPercent(price) == sent + 1
        }
        return halvesGoDown ? nearest.map { $0 - 1 } : nearest
    }

    private static func isOnAHalf(_ probability: Double) -> Bool {
        (probability * 1000 / 10).truncatingRemainder(dividingBy: 1) == 0.5
    }

    private static func key(_ label: String) -> String {
        label.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }
}
