import Foundation

/// #14228: Discover cards keep their seat, order, and reserved height after
/// first paint until the reader explicitly pulls to refresh.
///
/// Pure policy functions covering:
/// 1. Startup `feedbackAuthState` resolution (`.resolving -> .signedIn` / `.signedOut`)
///    without dropping `resolveGroupedPresentation`'s frozen prefix via spurious
///    `pullEpoch` / `dismissVersion` / `orderingProfileVersion` bumps, while preserving
///    immediate isolation resets on logout or account switch.
/// 2. Deferring background `discover.ownerMachineryPreview` arrivals once main feed
///    cards are already painted, instead of prepending ~9 cards above `pageGrouped`
///    and pushing already-drawn cards down the viewport.
enum DiscoverDeckStabilityPolicy14228 {

    /// Whether a `feedbackAuthState` change should invalidate `orderingProfileVersion`,
    /// `pullEpoch`, and `dismissVersion` in `DiscoverView`.
    ///
    /// Startup session restore starts in `.resolving` with persisted `activeFeedUserId`.
    /// When `restoreSession()` resolves that same account, `feedbackAuthState` transitions
    /// `.resolving -> .signedIn(userId)`; bumping `pullEpoch` / `dismissVersion` there
    /// previously discarded the frozen prefix under the reader. Logout and account switches
    /// (`.signedIn(A)` -> anything else) still reset immediately.
    static func shouldResetPaintedDeckOnAuthChange(
        previous: DiscoverGuestFeedbackGate.AuthState,
        current: DiscoverGuestFeedbackGate.AuthState,
        hasPaintedCards: Bool
    ) -> Bool {
        if !hasPaintedCards { return true }
        if previous == current { return false }
        if case .resolving = previous { return false }
        if case .signedIn(let priorUserId) = previous {
            return current != .signedIn(userId: priorUserId)
        }
        return false
    }

    /// Whether an async `discover.ownerMachineryPreview` load may replace
    /// `machineryPreviewItems` on screen. Once main feed cards are painted,
    /// background loads are staged and only adopted on explicit pull-to-refresh.
    static func shouldAdoptMachineryPreview(
        hasPaintedFeedCards: Bool,
        isExplicitRefresh: Bool,
        currentlyDisplayedCount: Int
    ) -> Bool {
        _ = currentlyDisplayedCount
        if isExplicitRefresh { return true }
        return !hasPaintedFeedCards
    }

    /// Update already-painted machinery preview cards in place without inserting,
    /// removing, or reordering any seat.
    static func updateMachineryPreviewInPlace<Entry>(
        existing: [Entry],
        incoming: [Entry],
        key: (Entry) -> String
    ) -> [Entry] {
        guard !existing.isEmpty, !incoming.isEmpty else { return existing }
        var byKey: [String: Entry] = [:]
        byKey.reserveCapacity(incoming.count)
        for item in incoming {
            let k = key(item)
            if byKey[k] == nil {
                byKey[k] = item
            }
        }
        return existing.map { entry in
            byKey[key(entry)] ?? entry
        }
    }
}
