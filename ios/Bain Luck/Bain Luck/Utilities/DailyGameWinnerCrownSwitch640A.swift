import Foundation
#if os(iOS)
import UIKit
#endif

/// `640: A` — Metadata & bundle-asset check for the daily-group-winner crown Home Screen icon.
///
/// Built ahead of the owner's final crown artwork drop so the group-board winner flow can switch
/// to `"AppIconCrownWinner"` automatically once `AppIconCrownWinner.appiconset` is added to the
/// asset catalog and `ASSETCATALOG_COMPILER_ALTERNATE_APPICON_NAMES`, while staying a safe no-op
/// until the drawing arrives.
nonisolated enum DailyGameWinnerCrownIcon640A {
    static let alternateIconName = "AppIconCrownWinner"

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

/// Switches the Home Screen icon to `"AppIconCrownWinner"` when the player wins their daily group
/// and restores their prior Settings choice (`Original` / `Winter` / `New Year's Eve`) afterward.
@MainActor
final class DailyGameWinnerCrownSwitch640A {
    enum SyncOutcome: Equatable, Sendable {
        case unsupportedPlatform
        case artworkNotInstalled
        case appliedCrown(dayPT: String)
        case alreadyCrowned(dayPT: String)
        case restoredIcon(String?)
        case noChange
    }

    private enum StorageKey {
        static let crownActive = "dailyGame640A.winnerCrown.active"
        static let crownedDayPT = "dailyGame640A.winnerCrown.dayPT"
        static let hasRestoreTarget = "dailyGame640A.winnerCrown.hasRestoreTarget"
        static let restoreIconName = "dailyGame640A.winnerCrown.restoreIconName"
    }

    static let shared: DailyGameWinnerCrownSwitch640A = {
        #if os(iOS)
        return DailyGameWinnerCrownSwitch640A(
            supportsAlternateIcons: { UIApplication.shared.supportsAlternateIcons },
            // Hold silent auto-switching disabled until Builder C's offer card PR lands.
            isArtworkInstalled: { false },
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

    /// Synchronizes the Home Screen icon with today's group standing.
    ///
    /// - When `isDayGroupWinner == true` and crown artwork is bundled, snapshots the reader's
    ///   current non-crown icon choice and applies `"AppIconCrownWinner"`.
    /// - When `isDayGroupWinner == false` and the crown is currently active, restores the saved
    ///   Settings choice without clobbering any manual change made in Settings.
    @discardableResult
    func syncForGroupStanding(
        dayPT: String,
        isDayGroupWinner: Bool
    ) async throws -> SyncOutcome {
        guard supportsAlternateIcons() else {
            return .unsupportedPlatform
        }
        guard isArtworkInstalled() else {
            return .artworkNotInstalled
        }

        let current = currentIconName()
        let crownName = DailyGameWinnerCrownIcon640A.alternateIconName

        if isDayGroupWinner {
            if current == crownName {
                defaults.set(true, forKey: StorageKey.crownActive)
                defaults.set(dayPT, forKey: StorageKey.crownedDayPT)
                return .alreadyCrowned(dayPT: dayPT)
            }

            let priorIconName = current
            try await setIconName(crownName)

            defaults.set(true, forKey: StorageKey.crownActive)
            defaults.set(dayPT, forKey: StorageKey.crownedDayPT)
            defaults.set(true, forKey: StorageKey.hasRestoreTarget)
            if let priorIconName {
                defaults.set(priorIconName, forKey: StorageKey.restoreIconName)
            } else {
                defaults.removeObject(forKey: StorageKey.restoreIconName)
            }
            return .appliedCrown(dayPT: dayPT)
        }

        guard current == crownName else {
            clearCrownState()
            return .noChange
        }

        let restoreTarget = defaults.bool(forKey: StorageKey.hasRestoreTarget)
            ? defaults.string(forKey: StorageKey.restoreIconName)
            : nil
        try await setIconName(restoreTarget)
        clearCrownState()
        return .restoredIcon(restoreTarget)
    }

    var crownedDayPT: String? {
        guard defaults.bool(forKey: StorageKey.crownActive) else { return nil }
        return defaults.string(forKey: StorageKey.crownedDayPT)
    }

    private func clearCrownState() {
        defaults.removeObject(forKey: StorageKey.crownActive)
        defaults.removeObject(forKey: StorageKey.crownedDayPT)
        defaults.removeObject(forKey: StorageKey.hasRestoreTarget)
        defaults.removeObject(forKey: StorageKey.restoreIconName)
    }
}
