import SwiftUI

/// How tall each pinned game's card was when it was last on this phone (#16702).
///
/// The room under Pinned is made before the card arrives, and nothing below may move when it does (#14337).
/// A game's card has no one height: a Draw row, a name that wraps and the reader's text size all add to it.
/// So a game gets the room its card needed last time. My Stuff reads these when it opens and again when the
/// reader leaves, never while they look.
enum PinnedGameRoom16702 {
    private static let key = "bainluck_pins.gameRoom"

    static func name(_ pin: SavedPin, _ size: DynamicTypeSize) -> String { "\(pin.value)|\(size)" }

    static func all(_ defaults: UserDefaults = .standard) -> [String: Double] {
        defaults.dictionary(forKey: key) as? [String: Double] ?? [:]
    }

    static func keep(_ height: CGFloat, for pin: SavedPin, at size: DynamicTypeSize, in defaults: UserDefaults = .standard) {
        var rooms = all(defaults)
        guard height > 0, rooms[name(pin, size)] != Double(height) else { return }
        // Six games can be pinned at once. A long list is games that were unpinned long ago.
        if rooms.count >= 60 { rooms = [:] }
        rooms[name(pin, size)] = Double(height)
        defaults.set(rooms, forKey: key)
    }
}

private struct PinnedGameRoomsKey16702: EnvironmentKey {
    static let defaultValue: [String: Double] = [:]
}

extension EnvironmentValues {
    /// The rooms as they stood when this visit to My Stuff began.
    var pinnedGameRooms16702: [String: Double] {
        get { self[PinnedGameRoomsKey16702.self] }
        set { self[PinnedGameRoomsKey16702.self] = newValue }
    }
}
