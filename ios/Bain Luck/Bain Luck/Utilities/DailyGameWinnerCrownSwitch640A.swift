import Foundation
#if os(iOS)
import UIKit
#endif

/// `640: A` — Metadata, offer eligibility, and persistent unlock for the daily-group-winner
/// crown Home Screen icon (`"AppIconCrownWinner"`).
///
/// The app never calls `setAlternateIconName` silently — iOS shows a system alert on every
/// icon switch, so a silent switch or silent restore would surprise players. Instead, topping a
/// two-or-more-player group board unlocks the crown permanently in the player's Preferences list
/// and shows an explicit opt-in offer card on the finished screen when crown artwork is bundled.
nonisolated enum DailyGameWinnerCrownIcon640A {
    static let alternateIconName = "AppIconCrownWinner"
    static let displayName = "Crown"
    static let previewAssetName = "AppIconPreviewCrownWinner"

    /// Returns `true` only when `CFBundleIcons -> CFBundleAlternateIcons` declares `alternateIconName`.
    static func isArtworkInstalled(
        bundleInfo: [String: Any]? = Bundle.main.infoDictionary
    ) -> Bool {
        guard let bundleIcons = bundleInfo?["CFBundleIcons"] as? [String: Any],
              let alternates = bundleIcons["CFBundleAlternateIcons"] as? [String: Any] else {
            return false
        }
        return alternates[alternateIconName] != nil
    }
}

/// Option displayed in `Preferences -> App icon` (`AppIconChoice423A` choices plus the earned crown).
nonisolated enum AppIconListOption640A: Hashable, Identifiable, Sendable {
    case standard(AppIconChoice423A)
    case crown

    var id: String {
        switch self {
        case .standard(let choice):
            return choice.id
        case .crown:
            return "crown"
        }
    }

    var displayName: String {
        switch self {
        case .standard(let choice):
            return choice.displayName
        case .crown:
            return DailyGameWinnerCrownIcon640A.displayName
        }
    }

    var alternateIconName: String? {
        switch self {
        case .standard(let choice):
            return choice.alternateIconName
        case .crown:
            return DailyGameWinnerCrownIcon640A.alternateIconName
        }
    }

    var previewAssetName: String {
        switch self {
        case .standard(let choice):
            return choice.previewAssetName
        case .crown:
            return DailyGameWinnerCrownIcon640A.previewAssetName
        }
    }

    static func from(alternateIconName: String?) -> AppIconListOption640A {
        if alternateIconName == DailyGameWinnerCrownIcon640A.alternateIconName {
            return .crown
        }
        return .standard(AppIconChoice423A.from(alternateIconName: alternateIconName))
    }

    /// Returns standard icon choices plus `.crown` whenever the player has earned it (and the
    /// bundle supports alternate crown artwork) or is currently wearing it.
    static func availableOptions(
        crownUnlocked: Bool,
        activeAlternateIconName: String?
    ) -> [AppIconListOption640A] {
        var options = AppIconChoice423A.allCases.map(Self.standard)
        if crownUnlocked || activeAlternateIconName == DailyGameWinnerCrownIcon640A.alternateIconName {
            options.append(.crown)
        }
        return options
    }
}

enum AppIconSwitchResolution15054 {
    @MainActor
    static func apply(
        requestedName: String?,
        currentIconName: () -> String?,
        setIconName: @MainActor (String?) async throws -> Void
    ) async -> (actualName: String?, succeeded: Bool, thrownError: Error?) {
        var thrownError: Error?
        do {
            try await setIconName(requestedName)
        } catch {
            thrownError = error
        }
        let actualName = currentIconName()
        return (actualName, actualName == requestedName, thrownError)
    }
}

/// Manages persistent crown unlock state and user-tapped application of `"AppIconCrownWinner"`.
@MainActor
final class DailyGameWinnerCrownSwitch640A {
    enum StandingOutcome: Equatable, Sendable {
        case unsupportedPlatform
        case artworkNotInstalled
        case eligibleForOffer(dayPT: String)
        case alreadyWearingCrown(dayPT: String)
        case noChange
    }

    enum ApplyOutcome: Equatable, Sendable {
        case unsupportedPlatform
        case artworkNotInstalled
        case appliedCrown
        case alreadyWearingCrown
    }

    private enum StorageKey {
        static let crownEarned = "dailyGame640A.winnerCrown.earned"
        static let earnedDayPT = "dailyGame640A.winnerCrown.earnedDayPT"
        // Legacy keys from before 640: A became a user-tapped offer; read for continuity so
        // players who previously earned the crown stay unlocked.
        static let legacyCrownActive = "dailyGame640A.winnerCrown.active"
        static let legacyCrownedDayPT = "dailyGame640A.winnerCrown.dayPT"
    }

    static let shared: DailyGameWinnerCrownSwitch640A = {
        #if os(iOS)
        return DailyGameWinnerCrownSwitch640A(
            supportsAlternateIcons: { UIApplication.shared.supportsAlternateIcons },
            isArtworkInstalled: { DailyGameWinnerCrownIcon640A.isArtworkInstalled() },
            currentIconName: { UIApplication.shared.alternateIconName },
            setIconName: { iconName in
                try await UIApplication.shared.setAlternateIconName(iconName)
            }
        )
        #else
        return DailyGameWinnerCrownSwitch640A(
            supportsAlternateIcons: { false },
            isArtworkInstalled: { false },
            currentIconName: { nil },
            setIconName: { _ in }
        )
        #endif
    }()

    private let defaults: UserDefaults
    private let supportsAlternateIcons: () -> Bool
    private let isArtworkInstalled: () -> Bool
    private let currentIconName: () -> String?
    private let setIconName: @MainActor (String?) async throws -> Void

    init(
        defaults: UserDefaults = .standard,
        supportsAlternateIcons: @escaping () -> Bool,
        isArtworkInstalled: @escaping () -> Bool,
        currentIconName: @escaping () -> String?,
        setIconName: @escaping @MainActor (String?) async throws -> Void
    ) {
        self.defaults = defaults
        self.supportsAlternateIcons = supportsAlternateIcons
        self.isArtworkInstalled = isArtworkInstalled
        self.currentIconName = currentIconName
        self.setIconName = setIconName
    }

    var isCrownEarned: Bool {
        defaults.bool(forKey: StorageKey.crownEarned)
            || defaults.bool(forKey: StorageKey.legacyCrownActive)
    }

    var earnedDayPT: String? {
        guard isCrownEarned else { return nil }
        return defaults.string(forKey: StorageKey.earnedDayPT)
            ?? defaults.string(forKey: StorageKey.legacyCrownedDayPT)
    }

    var canApplyCrown: Bool {
        supportsAlternateIcons() && isArtworkInstalled()
    }

    var isWearingCrown: Bool {
        currentIconName() == DailyGameWinnerCrownIcon640A.alternateIconName
    }

    /// Records today's group-board standing without silently switching or restoring the icon.
    /// Once earned on a 2+ player board, the crown remains unlocked in `Preferences -> App icon`.
    @discardableResult
    func recordGroupStanding(
        dayPT: String,
        isDayGroupWinner: Bool
    ) -> StandingOutcome {
        guard isDayGroupWinner else {
            return .noChange
        }

        defaults.set(true, forKey: StorageKey.crownEarned)
        defaults.set(dayPT, forKey: StorageKey.earnedDayPT)

        guard supportsAlternateIcons() else {
            return .unsupportedPlatform
        }
        guard isArtworkInstalled() else {
            return .artworkNotInstalled
        }
        if isWearingCrown {
            return .alreadyWearingCrown(dayPT: dayPT)
        }
        return .eligibleForOffer(dayPT: dayPT)
    }

    func shouldOfferCrown(isCurrentDayGroupWinner: Bool) -> Bool {
        isCurrentDayGroupWinner && canApplyCrown && !isWearingCrown
    }

    /// Explicitly switches the Home Screen icon to `"AppIconCrownWinner"` when tapped by the user.
    @discardableResult
    func applyCrownIcon() async throws -> ApplyOutcome {
        guard supportsAlternateIcons() else {
            return .unsupportedPlatform
        }
        guard isArtworkInstalled() else {
            return .artworkNotInstalled
        }
        if isWearingCrown {
            defaults.set(true, forKey: StorageKey.crownEarned)
            return .alreadyWearingCrown
        }

        let outcome = await AppIconSwitchResolution15054.apply(
            requestedName: DailyGameWinnerCrownIcon640A.alternateIconName,
            currentIconName: currentIconName,
            setIconName: setIconName
        )
        if outcome.succeeded {
            defaults.set(true, forKey: StorageKey.crownEarned)
            return .appliedCrown
        }
        if let thrownError = outcome.thrownError {
            throw thrownError
        }
        throw NSError(
            domain: "DailyGameWinnerCrownSwitch640A",
            code: 1,
            userInfo: [NSLocalizedDescriptionKey: "Couldn't switch the app icon right now."]
        )
    }
}
