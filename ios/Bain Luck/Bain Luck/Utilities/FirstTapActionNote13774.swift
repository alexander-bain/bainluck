import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

/// #13774 (Decision 712: A / Decision 720: A):
/// One-time inline confirmation note shown in a fixed spot just above the tab bar
/// on a reader's first Pin or first Follow, once per person (or once per guest device
/// while signed out), never covering card content and causing 0 pt layout shift.
enum FirstTapActionKind13774: String, Sendable {
    case pin
    case follow
}

struct FirstTapActionBanner13774: Identifiable, Equatable, Sendable {
    let id: UUID
    let kind: FirstTapActionKind13774
    let message: String
}

@MainActor
final class FirstTapActionNoteStore13774: ObservableObject {
    static let shared = FirstTapActionNoteStore13774()

    static let pinMessage = "Pinned: it stays at the top of My Stuff."

    /// Decision 720 is ruled A (#13774): Follow wording shown once per person/device.
    static let productionFollowMessage: String? = "Following: always in My Stuff from now on."

    @Published private(set) var activeBanner: FirstTapActionBanner13774?

    private let defaults: UserDefaults
    private let announceVoiceOver: @MainActor (String) -> Void
    private var dismissTask: Task<Void, Never>?

    @MainActor
    static func postVoiceOverAnnouncement(_ message: String) {
        #if canImport(UIKit)
        UIAccessibility.post(notification: .announcement, argument: message)
        #elseif canImport(AppKit)
        AccessibilityNotification.Announcement(message).post()
        #endif
    }

    init(
        defaults: UserDefaults = .standard,
        announceVoiceOver: (@MainActor (String) -> Void)? = nil
    ) {
        self.defaults = defaults
        self.announceVoiceOver = announceVoiceOver ?? Self.postVoiceOverAnnouncement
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

    /// Consumes and presents the one-time note in the shared bottom banner above the tab bar
    /// for up to `displayDurationSeconds`. Returns `true` when presented.
    @discardableResult
    func presentIfEligible(
        kind: FirstTapActionKind13774,
        userID: String?,
        isAuthenticated: Bool,
        followMessageOverride: String? = nil,
        displayDurationSeconds: Double = 4.0
    ) -> Bool {
        guard let message = consumeIfEligible(
            kind: kind,
            userID: userID,
            isAuthenticated: isAuthenticated,
            followMessageOverride: followMessageOverride
        ) else {
            return false
        }

        let banner = FirstTapActionBanner13774(id: UUID(), kind: kind, message: message)
        dismissTask?.cancel()
        activeBanner = banner
        announceVoiceOver(message)
        dismissTask = Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(displayDurationSeconds))
            guard !Task.isCancelled, let self else { return }
            if self.activeBanner?.id == banner.id {
                self.activeBanner = nil
            }
        }
        return true
    }

    func dismissBanner(id: UUID? = nil) {
        if let id, activeBanner?.id != id { return }
        dismissTask?.cancel()
        activeBanner = nil
    }
}

/// Solid 100%-opaque pill rendered in one fixed spot above the tab bar so it never
/// covers card titles, percentages, or controls, and never lets underlying text show through (#13774).
struct FirstTapActionNoteBannerView13774: View {
    let banner: FirstTapActionBanner13774

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: banner.kind == .pin ? "bookmark.fill" : "checkmark.circle.fill")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(banner.kind == .pin ? .orange : (colorScheme == .dark ? DS.emerald : DS.greenReadable))

            Text(banner.message)
                .font(dynamicTypeSize.isAccessibilitySize ? .footnote.weight(.semibold) : .subheadline.weight(.medium))
                .foregroundStyle(.primary)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(colorScheme == .dark ? Color(hex: "#161B22") : .white)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(Color.primary.opacity(colorScheme == .dark ? 0.24 : 0.16), lineWidth: 1)
        )
        .shadow(color: .black.opacity(colorScheme == .dark ? 0.40 : 0.14), radius: 10, x: 0, y: 4)
        .allowsHitTesting(false)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(banner.message)
        .accessibilityIdentifier(banner.kind == .pin ? "pin.firstTapNote" : "follow.firstTapNote")
    }
}

struct FirstTapActionNoteToastHost13774: View {
    @ObservedObject var store: FirstTapActionNoteStore13774 = .shared
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    var body: some View {
        VStack {
            Spacer(minLength: 0)
            if let banner = store.activeBanner {
                FirstTapActionNoteBannerView13774(banner: banner)
                    .padding(.horizontal, 16)
                    .padding(.bottom, PinFeedbackToast.bottomClearance(horizontalSizeClass: horizontalSizeClass))
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .allowsHitTesting(false)
    }
}
