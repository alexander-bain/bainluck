import Combine
import Foundation

/// #14536 (`590: A` + Call 139): Moments when an account unlocks obvious
/// extra value without ever blocking the user action that triggered them.
enum AccountPitchMomentKind14536: String, CaseIterable, Equatable, Sendable {
    case firstFollow
    case firstFinishedGame
    case tenthSwipe
}

struct AccountPitchMoment14536: Identifiable, Equatable, Sendable {
    let kind: AccountPitchMomentKind14536
    let subjectName: String?

    var id: String { kind.rawValue }

    /// First follow leads with what the reader just put at risk:
    /// keeping teams and markets synced across devices.
    var leadWithTeamsAndMarkets: Bool {
        kind == .firstFollow
    }

    var confirmationBannerText: String {
        switch kind {
        case .firstFollow:
            let trimmed = subjectName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !trimmed.isEmpty {
                return "Following \(trimmed) — added to My Stuff"
            }
            return "Followed — added to My Stuff"
        case .firstFinishedGame:
            return "Game finished — saved on this iPhone"
        case .tenthSwipe:
            return "10 swipes in — Discover learns what you like"
        }
    }
}

/// Manages Place 1 of the #14536 "Make Bain Luck yours" card:
/// - Triggers at three natural moments for signed-out readers:
///   1. First follow (`recordFirstFollow`)
///   2. First finished game (`recordFirstFinishedGame`)
///   3. Tenth Discover swipe (`recordGuestSwipe`)
/// - "Not now · keep on this iPhone" is persisted *per moment* (`done-when 1`),
///   so dismissing one moment does not suppress the other two, and records the
///   decline against the existing 608: A "account yes or no" funnel metric.
/// - Defers presentation while another root sheet (such as Game Alerts opt-in)
///   is active so two SwiftUI sheets never collide.
@MainActor
final class AccountPitchMomentController14536: ObservableObject {
    static let shared = AccountPitchMomentController14536()
    static let guestSwipeThreshold = 10

    @Published private(set) var activeMoment: AccountPitchMoment14536?

    private let defaults: UserDefaults
    private let onAccountDeclined: @MainActor () -> Void
    private var pendingMoment: AccountPitchMoment14536?
    private var isDeferredByOtherSheet = false

    private static let guestSwipeCountStorageName = "bl_14536_guest_swipe_count"
    private static func dismissedStorageName(for kind: AccountPitchMomentKind14536) -> String {
        "bl_14536_moment_dismissed_\(kind.rawValue)"
    }

    init(
        defaults: UserDefaults = .standard,
        onAccountDeclined: (@MainActor () -> Void)? = nil
    ) {
        self.defaults = defaults
        self.onAccountDeclined = onAccountDeclined ?? {
            AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: false)
        }
    }

    func isDismissed(_ kind: AccountPitchMomentKind14536) -> Bool {
        defaults.bool(forKey: Self.dismissedStorageName(for: kind))
    }

    var guestSwipeCount: Int {
        defaults.integer(forKey: Self.guestSwipeCountStorageName)
    }

    func recordFirstFollow(subjectName: String?, isAuthenticated: Bool) {
        guard !isAuthenticated else { return }
        triggerIfEligible(AccountPitchMoment14536(kind: .firstFollow, subjectName: subjectName))
    }

    func recordFirstFinishedGame(isAuthenticated: Bool) {
        guard !isAuthenticated else { return }
        triggerIfEligible(AccountPitchMoment14536(kind: .firstFinishedGame, subjectName: nil))
    }

    func recordGuestSwipe(isAuthenticated: Bool) {
        guard !isAuthenticated, !isDismissed(.tenthSwipe) else { return }
        let nextCount = guestSwipeCount + 1
        defaults.set(nextCount, forKey: Self.guestSwipeCountStorageName)
        if nextCount >= Self.guestSwipeThreshold {
            triggerIfEligible(AccountPitchMoment14536(kind: .tenthSwipe, subjectName: nil))
        }
    }

    func setOtherSheetPresented(_ presented: Bool) {
        isDeferredByOtherSheet = presented
        guard !presented else { return }
        promotePendingIfPossible()
    }

    func dismissActiveMoment(recordDecline: Bool = true) {
        guard let current = activeMoment else { return }
        defaults.set(true, forKey: Self.dismissedStorageName(for: current.kind))
        activeMoment = nil
        if recordDecline {
            onAccountDeclined()
        }
        promotePendingIfPossible()
    }

    func handleSignInSuccess() {
        activeMoment = nil
        pendingMoment = nil
    }

    private func triggerIfEligible(_ moment: AccountPitchMoment14536) {
        guard !isDismissed(moment.kind) else { return }
        if isDeferredByOtherSheet || activeMoment != nil {
            if activeMoment?.kind != moment.kind && pendingMoment?.kind != moment.kind {
                pendingMoment = moment
            }
            return
        }
        activeMoment = moment
    }

    private func promotePendingIfPossible() {
        guard !isDeferredByOtherSheet, activeMoment == nil, let next = pendingMoment else { return }
        pendingMoment = nil
        guard !isDismissed(next.kind) else {
            promotePendingIfPossible()
            return
        }
        activeMoment = next
    }

    func resetForTesting() {
        for kind in AccountPitchMomentKind14536.allCases {
            defaults.removeObject(forKey: Self.dismissedStorageName(for: kind))
        }
        defaults.removeObject(forKey: Self.guestSwipeCountStorageName)
        activeMoment = nil
        pendingMoment = nil
        isDeferredByOtherSheet = false
    }
}
