import Combine
import Foundation
import SwiftUI

/// #13774 (Decision 712: A / Decision 720 pending):
/// One-time inline confirmation note shown under Pin (or Follow once ruled)
/// on the reader's first tap, once per person (or once per device while signed out).
enum FirstTapActionKind13774: String, Sendable {
    case pin
    case follow
}

@MainActor
final class FirstTapActionNoteStore13774: ObservableObject {
    static let shared = FirstTapActionNoteStore13774()

    static let pinMessage = "Pinned: it stays at the top of My Stuff."

    /// Decision 720 is ruled A (#13774): Follow wording shown once per person/device.
    static let productionFollowMessage: String? = "Following: always in My Stuff from now on."

    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    static func normalizedScope(userID: String?, isAuthenticated: Bool) -> String {
        if isAuthenticated, let trimmed = userID?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty {
            return "user.\(trimmed)"
        }
        return "guest"
    }

    private static func storageKey(kind: FirstTapActionKind13774, scope: String) -> String {
        "bainluck.firstTapNote13774.v1.\(scope).\(kind.rawValue)"
    }

    func hasShown(kind: FirstTapActionKind13774, userID: String?, isAuthenticated: Bool) -> Bool {
        let scope = Self.normalizedScope(userID: userID, isAuthenticated: isAuthenticated)
        return defaults.bool(forKey: Self.storageKey(kind: kind, scope: scope))
    }

    /// Consumes the one-time note for `(kind, scope)` and returns the message to display,
    /// or `nil` if the note is currently held (`nil`) or has already been shown for this person/device.
    func consumeIfEligible(
        kind: FirstTapActionKind13774,
        userID: String?,
        isAuthenticated: Bool,
        followMessageOverride: String? = nil
    ) -> String? {
        let resolvedMessage: String? = {
            switch kind {
            case .pin:
                return Self.pinMessage
            case .follow:
                return followMessageOverride ?? Self.productionFollowMessage
            }
        }()
        guard let message = resolvedMessage, !message.isEmpty else {
            return nil
        }

        let scope = Self.normalizedScope(userID: userID, isAuthenticated: isAuthenticated)
        let key = Self.storageKey(kind: kind, scope: scope)
        guard !defaults.bool(forKey: key) else {
            return nil
        }
        defaults.set(true, forKey: key)
        return message
    }
}

/// Overlay-only one-time note placed beneath the control's own bounds so showing
/// or hiding it adds 0 pt to any enclosing card or row layout (#13774).
struct FirstTapActionNoteOverlayModifier13774: ViewModifier {
    let message: String?
    let yOffset: CGFloat
    let alignment: Alignment
    let accessibilityId: String

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    func body(content: Content) -> some View {
        let bubbleWidth: CGFloat = dynamicTypeSize.isAccessibilitySize ? 290 : 255
        return content.overlay(alignment: alignment) {
            if let message, !message.isEmpty {
                Text(message)
                    .font(dynamicTypeSize.isAccessibilitySize ? .subheadline.weight(.medium) : .caption.weight(.medium))
                    .foregroundStyle(.primary)
                    .multilineTextAlignment(.leading)
                    .frame(width: bubbleWidth - 20, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(colorScheme == .dark ? Color(hex: "#1E222B") : .white)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .stroke(Color.primary.opacity(colorScheme == .dark ? 0.22 : 0.14), lineWidth: 0.75)
                    )
                    .shadow(color: .black.opacity(colorScheme == .dark ? 0.35 : 0.12), radius: 8, x: 0, y: 3)
                    .fixedSize(horizontal: true, vertical: true)
                    .offset(y: yOffset)
                    .allowsHitTesting(false)
                    .accessibilityIdentifier(accessibilityId)
                    .transition(.opacity)
            }
        }
    }
}

extension View {
    func firstTapActionNote13774(
        _ message: String?,
        yOffset: CGFloat,
        alignment: Alignment = .topTrailing,
        accessibilityId: String
    ) -> some View {
        modifier(
            FirstTapActionNoteOverlayModifier13774(
                message: message,
                yOffset: yOffset,
                alignment: alignment,
                accessibilityId: accessibilityId
            )
        )
    }
}
