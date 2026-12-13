import SwiftUI

/// Fixed four poses for Pure Luck's clover mascot (#15177, Ruling 716: A).
/// Final artwork swaps directly into `Assets.xcassets/pure-luck-<pose>.imageset`.
nonisolated enum PureLuckPose716A: String, CaseIterable, Sendable {
    case idle
    case picking
    case right
    case wrong

    var assetName: String {
        "pure-luck-\(rawValue)"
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
        }
    }
}

/// Renders one of the four static Pure Luck clover faces (minimum 22 pt, never cropped or animated).
struct PureLuckFaceView716A: View {
    static let minimumSize: CGFloat = 22

    let pose: PureLuckPose716A
    var size: CGFloat = 24
    var decorative: Bool = false

    private var clampedSize: CGFloat {
        max(Self.minimumSize, size)
    }

    var body: some View {
        let base = Color.clear
            .frame(width: clampedSize, height: clampedSize)
            .overlay {
                Image(pose.assetName)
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
