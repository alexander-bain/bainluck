import Foundation

/// Single compile-time kill switch for Showdown on SharePlay (#15250, Call 253).
/// Enabled per 762: A after 1.1 went to Apple.
nonisolated enum ShowdownSharePlayFeature15250 {
    static let isEnabled = true
}

/// Reader-facing copy for Showdown on SharePlay (#15250, Call 253).
nonisolated enum ShowdownSharePlayCopy15250 {
    static let playOnSharePlayButton = "Play on SharePlay"
    static let playOnSharePlaySubtitle = "Everyone guesses on their own phone."
    static let sharePlayTagline = "Ten cards. Each player on their own phone."
    static let yourNameHeading = "Your name"
    static let yourNamePlaceholder = "Your name"
    static let lockInButton = "Lock in"
    static let lockedInStatus = "Locked in"

    static func lockedInCount(locked: Int, total: Int) -> String {
        "\(locked) of \(total) locked in"
    }

    static let waitingForPlayers = "Waiting for everyone to lock in."
    static let localGuessPrompt = "Move your slider, then lock in. No one sees your guess until reveal."
    static let revealNowButton = ShowdownCopy14973.showWorldNumberButton

    static func playersJoinedCount(_ count: Int) -> String {
        count == 1 ? "1 player ready" : "\(count) players ready"
    }

    static let waitingForStarterDeal = "Waiting for the host to deal ten cards."
    static let waitingForStarterNext = "Waiting for the host to move on."
    static let joiningSeatStatus = "Joining the table..."
    static let leaveButton = "Leave SharePlay"
    static let shareSheetTitle = "Invite to Showdown on SharePlay"
    static let lobbyPrivacyNote = "Guesses leave your phone only at the reveal."
    static let startFailedMessage = "Couldn't start SharePlay. Try again."
    static let sendFailedMessage = "Couldn't reach the other phones. Try again."
}
