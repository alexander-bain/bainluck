import Foundation

nonisolated let bainLuckFallbackURL = URL(string: "https://www.bainluck.com") ?? URL(fileURLWithPath: "/")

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
}

private let outgoingShareReservedQueryKeys14758: Set<String> = [
    "utm_source", "utm_medium", "utm_campaign", "content_type", "item_id",
]

/// #14758 — THE ONE OUTGOING SHARE-LINK BUILDER FOR THE APP (and `#15351` Messages extension links).
///
/// Matches `buildOutgoingShareUrl` in `frontend/lib/share.ts`, stamping:
/// - `utm_source` (default `"share"`)
/// - `utm_medium` (default `"native"`)
/// - `utm_campaign` (default `surface.rawValue`)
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
    fragment: String? = nil,
    utmSource: String = "share",
    utmMedium: String = "native",
    utmCampaign: String? = nil
) -> URL {
    let trimmedPath = path.trimmingCharacters(in: .whitespacesAndNewlines)
    let normalizedPath = trimmedPath.hasPrefix("/") ? trimmedPath : "/\(trimmedPath)"
    var components = URLComponents(string: "https://www.bainluck.com\(normalizedPath)")
        ?? URLComponents(string: "https://www.bainluck.com")!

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
    mergedItems.append(URLQueryItem(name: "utm_source", value: utmSource))
    mergedItems.append(URLQueryItem(name: "utm_medium", value: utmMedium))
    mergedItems.append(URLQueryItem(name: "utm_campaign", value: utmCampaign ?? surface.rawValue))
    mergedItems.append(URLQueryItem(name: "content_type", value: contentType.rawValue))
    mergedItems.append(URLQueryItem(name: "item_id", value: normalizedItemId))
    components.queryItems = mergedItems

    if let rawFragment = fragment?.trimmingCharacters(in: .whitespacesAndNewlines),
       !rawFragment.isEmpty {
        components.fragment = rawFragment.hasPrefix("#") ? String(rawFragment.dropFirst()) : rawFragment
    }

    return components.url ?? bainLuckFallbackURL
}

/// Validates and parses `/guess/showdown/r/<roundCode>` URLs (#15350 & #15351).
nonisolated enum ShowdownLinkURL15350 {
    enum MessagesPhaseCampaign: String, Sendable {
        case invite = "showdown_invite"
        case reply = "showdown_reply"
    }

    static func isValidRoundCode(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 32 else { return false }
        return trimmed.unicodeScalars.allSatisfy { scalar in
            ("A"..."Z").contains(scalar) ||
            ("a"..."z").contains(scalar) ||
            ("0"..."9").contains(scalar) ||
            scalar == "-" ||
            scalar == "_"
        }
    }

    /// Returns the Showdown round code for `https://[www.]bainluck.com/guess/showdown/r/<roundCode>`
    /// or `bainluck://guess/showdown/r/<roundCode>`.
    static func roundCode(from url: URL) -> String? {
        let components: [String]
        let loweredScheme = url.scheme?.lowercased()
        let loweredHost = url.host?.lowercased()
        if loweredScheme == "bainluck" {
            var list = [url.host].compactMap { $0 }
            list += url.pathComponents.filter { $0 != "/" }
            components = list
        } else if loweredHost == "bainluck.com" || loweredHost == "www.bainluck.com" {
            components = url.pathComponents.filter { $0 != "/" }
        } else {
            return nil
        }

        guard components.count == 4,
              components[0] == "guess",
              components[1] == "showdown",
              components[2] == "r",
              isValidRoundCode(components[3]) else {
            return nil
        }
        return components[3]
    }

    static func shareURL(roundCode: String, sharePath: String? = nil) -> URL {
        let trimmedCode = roundCode.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isValidRoundCode(trimmedCode) else { return bainLuckFallbackURL }
        let path = canonicalPath(roundCode: trimmedCode, sharePath: sharePath)
        return buildOutgoingShareURL14758(
            path: path,
            surface: .game,
            contentType: .game,
            itemId: "showdown"
        )
    }

    /// Bubble & composer web URL for the Messages Showdown extension (`#15351` review change 1 + `#15553`):
    /// `round_code` appears ONLY in `/guess/showdown/r/<round_code>`, and `item_id` stays `"showdown"`.
    static func messagesShareURL(
        roundCode: String,
        sharePath: String? = nil,
        phase: MessagesPhaseCampaign
    ) -> URL {
        let trimmedCode = roundCode.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isValidRoundCode(trimmedCode) else { return bainLuckFallbackURL }
        let path = canonicalPath(roundCode: trimmedCode, sharePath: sharePath)
        return buildOutgoingShareURL14758(
            path: path,
            surface: .game,
            contentType: .game,
            itemId: "showdown",
            utmSource: "messages",
            utmMedium: "imessage_ext",
            utmCampaign: phase.rawValue
        )
    }

    private static func canonicalPath(roundCode: String, sharePath: String?) -> String {
        let expected = "/guess/showdown/r/\(roundCode)"
        guard let sharePath else { return expected }
        let trimmedPath = sharePath.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmedPath == expected ? trimmedPath : expected
    }
}
