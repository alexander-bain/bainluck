import Foundation

/// #14244 (Call 75): Category follow support policy.
///
/// Category pages whose Follow brings nothing to My Stuff (either `/api/leagues/<key>`
/// responses with `allGames: []` and no `/api/playoffs/<key>` grid, or umbrella
/// topic keys whose `/api/playoffs/<key>` grid has `championship_market_id: nil`) do not
/// offer a Follow button (`ruling 5` & `295: A`), and any previously saved `.league`
/// entries for those keys are ignored when reading follows without deleting stored data.
enum FollowSupportPolicy14244 {
    /// Category/umbrella keys confirmed against `SportCategoryViewModel.nonSportsCategoryKeys`
    /// and live `/api/leagues/<key>` + `/api/playoffs/<key>` reads to hydrate zero My Stuff
    /// games/movers (`allGames: []` with either `playoffs: 404` — including `boxing`, whose
    /// `sections.matches` futures are not read by `MyStuffLandingViewModel295A` — or
    /// `championship_market_id: nil` on `golf`).
    static let unsupportedCategoryKeys: Set<String> = [
        "economics",
        "politics",
        "entertainment",
        "tech",
        "weather",
        "culture",
        "crypto",
        "tennis",
        "basketball",
        "football",
        "baseball",
        "hockey",
        "soccer",
        "mma",
        "boxing",
        "golf",
    ]

    /// Whether `SportCategoryView` should show the Follow toolbar control and
    /// inline game-alerts slot for `categoryKey`.
    ///
    /// Live tour keys rendered via `SportCategoryView` (`tennis_atp`, `tennis_wta`)
    /// carry real upcoming/recent match schedules on `/api/leagues/<key>` and route back
    /// to `.sportCategory`, so they remain followable. Non-sports categories and umbrella
    /// sport/topic keys do not.
    static func supportsCategoryPageFollow(categoryKey: String) -> Bool {
        let normalized = categoryKey.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !normalized.isEmpty else { return false }
        if SportCategoryViewModel.usesCategoryFeed(for: normalized) {
            return false
        }
        return !unsupportedCategoryKeys.contains(normalized)
    }

    /// Whether a saved `FollowedSubject295A` can populate My Stuff and open a valid route.
    ///
    /// Already-saved unsupported `.league` category entries stay preserved in `UserDefaults`
    /// untouched, while being ignored by `FollowManager295A.subjects`, `MyStuffLandingRule295A`,
    /// the My Stuff chip strip, and My Stuff hydration.
    static func isSupportedForMyStuff(_ subject: FollowedSubject295A) -> Bool {
        guard subject.kind == .league else { return true }
        let normalizedSlug = FollowedSubject295A.normalizeSlug(subject.slug)
        let normalizedSport = subject.sportKey?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        let key = (normalizedSport?.isEmpty == false ? normalizedSport : normalizedSlug) ?? normalizedSlug
        return !unsupportedCategoryKeys.contains(normalizedSlug) && !unsupportedCategoryKeys.contains(key)
    }
}
