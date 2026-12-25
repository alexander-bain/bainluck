import Foundation
import SwiftUI

/// #14337 — Class-level stability primitives for My Stuff.
///
/// Enforces two invariants across cold open, slow network, failures, tab return,
/// and pull-to-refresh:
/// 1. Every section on My Stuff occupies a fixed vertical slot order top-to-bottom.
///    Once content is on screen, NO section above the lowest rendered section may
///    appear afterwards while the reader is viewing this screen.
/// 2. The dedicated `Pinned` section renders synchronously from on-device
///    `PinManager.savedPins` in fixed-height slots so pin content arriving,
///    timing out after 5 seconds, or failing moves content below by `0.0 pt`.

nonisolated enum MyStuffSectionSlot14337: Int, CaseIterable, Comparable, Hashable, Sendable {
    case checklistBanner = 0
    case topStrip = 1
    case pinned = 2
    case loadErrorBanner = 3
    case teamFuturesBanner = 4
    case liveNow = 5
    case nextForYou = 6
    case moved = 7
    case fromDiscover = 8

    static func < (lhs: MyStuffSectionSlot14337, rhs: MyStuffSectionSlot14337) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

/// Class guard preventing any My Stuff section from inserting above content
/// that is already on screen (#14337).
nonisolated struct MyStuffSectionStabilityGuard14337: Equatable, Sendable {
    private(set) var committedSections: Set<MyStuffSectionSlot14337> = []

    var lowestCommittedSection: MyStuffSectionSlot14337? {
        committedSections.max()
    }

    /// True when showing `slot` at its natural vertical position cannot push any
    /// already-rendered section downward.
    func canDisplayAtNaturalPosition(_ slot: MyStuffSectionSlot14337) -> Bool {
        guard let lowest = lowestCommittedSection else {
            return true
        }
        if committedSections.contains(slot) {
            return true
        }
        return slot > lowest
    }

    /// Reserves slots known synchronously on frame 1 (such as `.topStrip` and `.pinned`).
    mutating func reserveInitialSlots(_ slots: Set<MyStuffSectionSlot14337>) {
        guard !slots.isEmpty else { return }
        if committedSections.isEmpty {
            committedSections = slots
        } else {
            _ = admit(slots)
        }
    }

    /// Admits every section in `candidateSections` that either was already
    /// visible on screen or sits strictly below the lowest already-drawn section.
    mutating func admit(_ candidateSections: Set<MyStuffSectionSlot14337>) -> Set<MyStuffSectionSlot14337> {
        if committedSections.isEmpty {
            committedSections = candidateSections
            return candidateSections
        }
        let admitted = Set(candidateSections.filter { canDisplayAtNaturalPosition($0) })
        committedSections.formUnion(admitted)
        return admitted
    }

    /// Clears locked screen slots only on explicit account switch or full navigation reset.
    mutating func resetForFreshPresentation() {
        committedSections.removeAll()
    }
}

/// Deterministic slot geometry so `.loading`, `.event`/`.market`, `.unavailable`,
/// and `.failed` states for a given pin type share the exact same vertical height
/// (`0.0 pt` delta on resolution). Game and market pins take distinct heights from frame 1
/// so neither shows excess empty card space (#14337).
nonisolated enum MyStuffPinnedSlotLayout14337 {
    static let slotSpacing: CGFloat = 10
    private static let superBowlWinnerMarketID = 86832

    static func usesExpandedMarketPreview(for pin: SavedPin) -> Bool {
        pin.type == "future" && pin.value == superBowlWinnerMarketID
    }

    static func slotHeight(for pin: SavedPin, dynamicTypeSize: DynamicTypeSize) -> CGFloat {
        guard usesExpandedMarketPreview(for: pin) else {
            return slotHeight(for: pin.type, dynamicTypeSize: dynamicTypeSize)
        }
        // Reserve the five shared card rows from frame one. At larger sizes the
        // card stacks each team's name above its chance.
        switch dynamicTypeSize {
        case .xSmall, .small, .medium, .large: return 248
        case .xLarge: return 285
        case .xxLarge: return 320
        case .xxxLarge: return 446
        case .accessibility1: return 560
        case .accessibility2: return 660
        case .accessibility3: return 775
        case .accessibility4: return 900
        case .accessibility5: return 1_160
        @unknown default: return 248
        }
    }

    static func slotHeight(for dynamicTypeSize: DynamicTypeSize) -> CGFloat {
        slotHeight(for: "event", dynamicTypeSize: dynamicTypeSize)
    }

    static func slotHeight(for pinType: String, dynamicTypeSize: DynamicTypeSize) -> CGFloat {
        if pinType == "future" {
            // Reserve exact measured room for the tallest pinned market card (2-line title +
            // 3 option rows + card padding) per text size (#13771 / Decision 710: A & 659).
            switch dynamicTypeSize {
            case .xSmall:
                return 140
            case .small:
                return 147
            case .medium:
                return 153
            case .large:
                return 158
            case .xLarge:
                return 170
            case .xxLarge:
                return 182
            case .xxxLarge:
                return 302
            case .accessibility1:
                return 344
            case .accessibility2:
                return 400
            case .accessibility3:
                return 513
            case .accessibility4:
                return 641
            case .accessibility5:
                return 854
            @unknown default:
                return 158
            }
        }

        // For a game this phone hasn't drawn here before (#16702). Measured with a Draw row, before,
        // during and after the game, on phones 375 to 440 points wide. Two short names fit in it too.
        // Long names can need more: see `gameScale`.
        switch dynamicTypeSize {
        case .xSmall, .small, .medium, .large:
            return 184
        case .xLarge:
            return 187
        case .xxLarge, .xxxLarge:
            return 189
        case .accessibility1:
            return 334
        case .accessibility2:
            return 394
        case .accessibility3:
            return 451
        case .accessibility4:
            return 603
        case .accessibility5:
            return 742
        @unknown default:
            return 184
        }
    }

    /// How large a pinned game's card is drawn. Its room holds for the whole visit, so nothing under
    /// Pinned moves. A card that needs more is drawn smaller, and is whole (#16702).
    static func gameScale(needs: CGFloat, room: CGFloat) -> CGFloat {
        needs > room ? room / needs : 1
    }

    /// The least room a game gets, whatever its card needed last time (`PinnedGameRoom16702`): enough
    /// for "Couldn't load this pin" and its two buttons at every text size.
    static func leastGameHeight(for dynamicTypeSize: DynamicTypeSize) -> CGFloat {
        switch dynamicTypeSize {
        case .xSmall, .small, .medium, .large:
            return 132
        case .xLarge:
            return 138
        case .xxLarge:
            return 152
        case .xxxLarge:
            return 168
        case .accessibility1:
            return 220
        case .accessibility2:
            return 246
        case .accessibility3:
            return 272
        case .accessibility4:
            return 300
        case .accessibility5:
            return 340
        @unknown default:
            return 132
        }
    }
}

/// Resolved presentation state for a single saved pin slot inside My Stuff.
nonisolated enum MyStuffPinnedSlotState14337: Sendable {
    case loading
    case event(FeedEventData)
    case market(FeedFuturesData)
    case unavailable
    case failed

    static func resolve(
        pin: SavedPin,
        feed: [FeedItem],
        content: [SavedPin: SavedPinContent]
    ) -> MyStuffPinnedSlotState14337 {
        if case .unavailable = content[pin] {
            return .unavailable
        }
        if pin.type == "future", case .market(let futures) = content[pin] {
            return .market(futures)
        }
        if let feedMatch = feed.first(where: { item in
            if pin.type == "event", item.type == "event", let ev = item.event {
                return ev.id == pin.value
            }
            if pin.type == "future", item.type == "futures", let f = item.futures {
                return f.id == pin.value
            }
            return false
        }) {
            if let ev = feedMatch.event {
                return .event(ev)
            }
            if let futures = feedMatch.futures {
                return .market(futures)
            }
        }
        switch content[pin] {
        case .event(let ev) where pin.type == "event":
            return .event(ev)
        case .market(let futures) where pin.type == "future":
            return .market(futures)
        case .unavailable:
            return .unavailable
        case .failed:
            return .failed
        case .none:
            return .loading
        default:
            return .loading
        }
    }
}
