import Foundation

nonisolated let bainLuckFallbackURL = URL(string: "https://bainluck.com") ?? URL(fileURLWithPath: "/")

/// Outgoing share surface (`utm_campaign`), matching `OutgoingShareSurface` in `frontend/lib/types.ts` (#14758).
nonisolated enum OutgoingShareSurface14758: String, CaseIterable, Sendable {
    case card = "card"
    case page = "page"
    case game = "game"
    case myStuff = "my_stuff"
    case menu = "menu"
}

/// Outgoing share content type (`content_type`), matching `OutgoingShareContentType` in `frontend/lib/types.ts` (#14758).
nonisolated enum OutgoingShareContentType14758: String, CaseIterable, Sendable {
    case event = "event"
    case futures = "futures"
    case grid = "grid"
    case collection = "collection"
    case game = "game"
    case scorecard = "scorecard"
    case myOdds = "my_odds"
    case challenge = "challenge"
}

private let outgoingShareReservedQueryKeys14758: Set<String> = [
    "utm_source", "utm_medium", "utm_campaign", "content_type", "item_id",
]

/// #14758 — THE ONE OUTGOING SHARE-LINK BUILDER FOR THE APP.
///
/// Matches `buildOutgoingShareUrl` in `frontend/lib/share.ts`, stamping
/// `utm_medium=native`:
/// - `utm_source=share`
/// - `utm_medium=native`
/// - `utm_campaign=<surface>` (`card` | `page` | `game` | `my_stuff` | `menu`)
/// - `content_type`
/// - `item_id`
///
/// Existing path query parameters, extra `params`, and `fragment` are preserved,
/// while the five attribution parameters are written last so no caller or
/// path query string can override or omit them.
nonisolated func buildOutgoingShareURL14758(
    path: String,
    surface: OutgoingShareSurface14758,
    contentType: OutgoingShareContentType14758,
    itemId: String,
    params: [(String, String?)] = [],
    fragment: String? = nil
) -> URL {
    let trimmedPath = path.trimmingCharacters(in: .whitespacesAndNewlines)
    let normalizedPath = trimmedPath.hasPrefix("/") ? trimmedPath : "/\(trimmedPath)"
    var components = URLComponents(string: "https://bainluck.com\(normalizedPath)")
        ?? URLComponents(string: "https://bainluck.com")!

    var mergedItems: [URLQueryItem] = (components.queryItems ?? []).filter {
        !outgoingShareReservedQueryKeys14758.contains($0.name)
    }
    for (key, rawValue) in params {
        guard !outgoingShareReservedQueryKeys14758.contains(key),
              let rawValue,
              !rawValue.isEmpty else {
            continue
        }
        if let existingIndex = mergedItems.firstIndex(where: { $0.name == key }) {
            mergedItems[existingIndex] = URLQueryItem(name: key, value: rawValue)
        } else {
            mergedItems.append(URLQueryItem(name: key, value: rawValue))
        }
    }

    let normalizedItemId = itemId.trimmingCharacters(in: .whitespacesAndNewlines)
    mergedItems.append(URLQueryItem(name: "utm_source", value: "share"))
    mergedItems.append(URLQueryItem(name: "utm_medium", value: "native"))
    mergedItems.append(URLQueryItem(name: "utm_campaign", value: surface.rawValue))
    mergedItems.append(URLQueryItem(name: "content_type", value: contentType.rawValue))
    mergedItems.append(URLQueryItem(name: "item_id", value: normalizedItemId))
    components.queryItems = mergedItems

    if let rawFragment = fragment?.trimmingCharacters(in: .whitespacesAndNewlines),
       !rawFragment.isEmpty {
        components.fragment = rawFragment.hasPrefix("#") ? String(rawFragment.dropFirst()) : rawFragment
    }

    return components.url ?? bainLuckFallbackURL
}

nonisolated func eventShareURL(_ eventID: Int, surface: OutgoingShareSurface14758 = .card) -> String {
    buildOutgoingShareURL14758(
        path: "/events/\(eventID)",
        surface: surface,
        contentType: .event,
        itemId: String(eventID)
    ).absoluteString
}

/// Share sheet / analytics item name for a matchup event (`<away> vs <home>`), centralized so
/// callers that render `TeamLogoView` do not touch both team-name properties in the same view file.
nonisolated func eventShareDisplayTitle14758(_ event: FeedEventData) -> String {
    "\(event.awayTeam) vs \(event.homeTeam)"
}

/// The sentence a shared game card carries: both sides named, each beside its
/// own percent.
///
/// #4306 — this used to read `"<away> vs <home> — <home>% on Bain Luck"`. The
/// number was the home side's while the first name was the away side's, so a
/// message that left the app and went to other people stated the opposite of
/// the market, and did so with nothing on it to say whose number it was.
///
/// Both sides are named rather than one, because the card being shared draws
/// both (`DiscoverEventCard` prints the away and home percents either side of
/// "Win Probability"). A share that quotes one number a reader cannot attribute
/// is the defect again in a shorter sentence; a share that mirrors the card is
/// checkable against the thing it came from. The percents must therefore be the
/// pair `duelPercents` decided for that card and not a fresh rounding — pass
/// `duel[0]` and `duel[1]` straight in.
///
/// Falls back to the bare fixture when either percent is missing: "no price" is
/// not a price, and half a duel is not a duel.
func eventShareMessage(
    away: String,
    home: String,
    awayPercent: Int?,
    homePercent: Int?
) -> String {
    guard let awayPercent, let homePercent else {
        return "\(away) vs \(home) on Bain Luck"
    }
    return "\(away) \(awayPercent)% vs \(home) \(homePercent)% on Bain Luck"
}

nonisolated func futuresShareURL(_ marketID: Int, surface: OutgoingShareSurface14758 = .card) -> String {
    buildOutgoingShareURL14758(
        path: "/futures/\(marketID)",
        surface: surface,
        contentType: .futures,
        itemId: String(marketID)
    ).absoluteString
}

/// Canonical share URL for a set / collection (`bainluck.com/collections/<slug>`, #13103 / #14758).
nonisolated func collectionShareURL(_ slug: String, surface: OutgoingShareSurface14758 = .card) -> String {
    let trimmed = slug.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "https://bainluck.com" }
    let segmentAllowed = CharacterSet.urlPathAllowed.subtracting(CharacterSet(charactersIn: "/"))
    let encoded = trimmed.addingPercentEncoding(withAllowedCharacters: segmentAllowed) ?? trimmed
    return buildOutgoingShareURL14758(
        path: "/collections/\(encoded)",
        surface: surface,
        contentType: .collection,
        itemId: trimmed
    ).absoluteString
}
