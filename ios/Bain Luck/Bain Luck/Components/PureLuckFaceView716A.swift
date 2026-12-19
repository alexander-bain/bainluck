import SwiftUI

/// Six poses for Pure Luck's clover mascot (#15177, Ruling 716: A, Call 404, Ruling 845: A).
/// Full-figure artwork (`pure-luck-<pose>.png`, 1024 px) lives in `Assets.xcassets/pure-luck-<pose>.imageset`
/// for slots >= 44 pt; leaves-only head artwork (512 px) lives in `pure-luck-<pose>-head.imageset`
/// for slots under 44 pt.
nonisolated enum PureLuckPose716A: String, CaseIterable, Sendable {
    case idle
    case picking
    case right
    case wrong
    case grumpy
    case ooh

    var assetName: String {
        "pure-luck-\(rawValue)"
    }

    var headAssetName: String {
        "pure-luck-\(rawValue)-head"
    }

    var accessibilityLabel: String {
        switch self {
        case .idle:
            return "Pure Luck"
        case .picking:
            return "Pure Luck, picking with its eyes shut"
        case .right:
            return "Pure Luck got it right"
        case .wrong:
            return "Pure Luck missed"
        case .grumpy:
            return "Pure Luck, grumpy that you beat it"
        case .ooh:
            return "Pure Luck, surprised it won"
        }
    }

    /// Ruling `845: A` final-result face whenever the player's score sits beside Pure Luck's.
    static func finalResultPose(playerScore: Int, pureLuckScore: Int) -> PureLuckPose716A {
        if playerScore > pureLuckScore { return .grumpy }
        if pureLuckScore > playerScore { return .ooh }
        return .idle
    }

    /// Ruling `845: A` final-result face for Showdown standings (most cards won, smaller total miss tiebreak).
    static func showdownFinalResultPose(
        playerCardsWon: Int,
        playerTotalMiss: Int,
        pureLuckCardsWon: Int,
        pureLuckTotalMiss: Int
    ) -> PureLuckPose716A {
        if playerCardsWon != pureLuckCardsWon {
            return playerCardsWon > pureLuckCardsWon ? .grumpy : .ooh
        }
        if playerTotalMiss != pureLuckTotalMiss {
            return playerTotalMiss < pureLuckTotalMiss ? .grumpy : .ooh
        }
        return .idle
    }
}

/// Renders one of the six static Pure Luck clover faces (minimum 22 pt, never cropped or animated).
/// Uses the `-head` 512 px artwork below 44 pt and the full 1024 px figure at 44 pt and up (Call 404).
struct PureLuckFaceView716A: View {
    static let minimumSize: CGFloat = 22
    static let fullFigureThreshold: CGFloat = 44

    let pose: PureLuckPose716A
    var size: CGFloat = 24
    var decorative: Bool = false

    private var clampedSize: CGFloat {
        max(Self.minimumSize, size)
    }

    var resolvedAssetName: String {
        clampedSize < Self.fullFigureThreshold ? pose.headAssetName : pose.assetName
    }

    var body: some View {
        let base = Color.clear
            .frame(width: clampedSize, height: clampedSize)
            .overlay {
                Image(resolvedAssetName)
                    .resizable()
                    .scaledToFit()
                    .frame(width: clampedSize, height: clampedSize)
            }
            .accessibilityElement(children: .ignore)

        if decorative {
            base.accessibilityHidden(true)
        } else {
            base.accessibilityLabel(pose.accessibilityLabel)
        }
    }
}
