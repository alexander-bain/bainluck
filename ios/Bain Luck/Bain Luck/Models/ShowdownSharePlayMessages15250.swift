import CoreTransferable
import Foundation
import GroupActivities

/// SharePlay activity for multi-device Oddly Fun Showdown (#15250, Call 253).
nonisolated struct ShowdownSharePlayActivity15250: GroupActivity, Transferable, Sendable {
    static let activityIdentifier = "com.bainluck.Bain-Luck.showdown"

    var metadata: GroupActivityMetadata {
        var meta = GroupActivityMetadata()
        meta.title = ShowdownCopy14973.navigationTitle
        meta.subtitle = ShowdownSharePlayCopy15250.playOnSharePlaySubtitle
        meta.type = .generic
        meta.fallbackURL = URL(string: "https://bainluck.com/guess/showdown")
        return meta
    }

    static var transferRepresentation: some TransferRepresentation {
        GroupActivityTransferRepresentation { activity in
            activity
        }
    }
}

/// Serialized seat state shared over `GroupSessionMessenger` (#15250).
nonisolated struct ShowdownSharePlaySeatState15250: Codable, Equatable, Sendable, Identifiable {
    let id: String
    let name: String
    var misses: [Int]
    let isLuck: Bool
    var hasLeft: Bool

    var asSeat14919: ShowdownSeat14919 {
        ShowdownSeat14919(name: name, misses: misses, isLuck: isLuck)
    }
}

/// Phase inside a SharePlay Showdown session (#15250).
nonisolated enum ShowdownSharePlayPhase15250: String, Codable, Equatable, Sendable {
    case lobby
    case guess
    case reveal
    case final
}

/// Full session snapshot sent to late joiners or after host-authoritative transitions (#15250).
/// `revealedGuessesByPlayerID` is always empty outside `.reveal` so pre-reveal guesses stay secret.
nonisolated struct ShowdownSharePlaySnapshot15250: Codable, Equatable, Sendable {
    let roundID: String
    let starterID: String
    let cardIDs: [String]
    let currentIndex: Int
    let phase: ShowdownSharePlayPhase15250
    let seats: [ShowdownSharePlaySeatState15250]
    let lockedPlayerIDs: [String]
    let revealedGuessesByPlayerID: [String: Int]
    let history: [[Double]]
}

/// Wire messages for Showdown on SharePlay (#15250, Call 253).
/// Notice `.lockedIn` carries no guess value; guesses leave a phone only in `.guessReveal`.
nonisolated enum ShowdownSharePlayMessage15250: Codable, Equatable, Sendable {
    case seatJoin(playerID: String, nickname: String)
    case roundDealt(
        roundID: String,
        starterID: String,
        cardIDs: [String],
        seats: [ShowdownSharePlaySeatState15250],
        initialHistory: [[Double]]
    )
    case lockedIn(roundID: String, cardIndex: Int, playerID: String)
    case revealRequested(roundID: String, cardIndex: Int)
    case guessReveal(roundID: String, cardIndex: Int, playerID: String, guess: Int)
    case advanceCard(roundID: String, nextCardIndex: Int)
    case stateSnapshot(ShowdownSharePlaySnapshot15250)
    case playerLeft(playerID: String)
}
