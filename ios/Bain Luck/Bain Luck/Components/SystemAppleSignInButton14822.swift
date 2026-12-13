import AuthenticationServices
import SwiftUI

/// System-provided "Continue with Apple" control (`ASAuthorizationAppleIDButton`)
/// wired to the app's existing sign-in action closure (#14822 Row 10).
struct SystemAppleSignInButton14822: View {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.isEnabled) private var isEnabled

    let minHeight: CGFloat
    let cornerRadius: CGFloat
    let accessibilityIdentifier: String
    let action: () -> Void

    init(
        minHeight: CGFloat = 50,
        cornerRadius: CGFloat = 12,
        accessibilityIdentifier: String,
        action: @escaping () -> Void
    ) {
        self.minHeight = minHeight
        self.cornerRadius = cornerRadius
        self.accessibilityIdentifier = accessibilityIdentifier
        self.action = action
    }

    var body: some View {
        SystemAppleIDButtonRepresentable14822(
            cornerRadius: cornerRadius,
            accessibilityIdentifier: accessibilityIdentifier,
            isEnabled: isEnabled,
            action: action
        )
        .frame(maxWidth: .infinity, minHeight: minHeight, maxHeight: minHeight)
        .background(
            Color.black,
            in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .strokeBorder(colorScheme == .dark ? Color.white.opacity(0.22) : Color.clear, lineWidth: 1)
        )
        .opacity(isEnabled ? 1.0 : 0.6)
        .accessibilityIdentifier(accessibilityIdentifier)
    }
}

#if canImport(UIKit)
import UIKit

private final class ActionAppleIDButton14822: ASAuthorizationAppleIDButton {
    var onActivate: (() -> Void)?

    override func accessibilityActivate() -> Bool {
        guard isEnabled else { return false }
        if let onActivate {
            onActivate()
            return true
        }
        return super.accessibilityActivate()
    }
}

private struct SystemAppleIDButtonRepresentable14822: UIViewRepresentable {
    let cornerRadius: CGFloat
    let accessibilityIdentifier: String
    let isEnabled: Bool
    let action: () -> Void

    final class Coordinator: NSObject {
        var action: () -> Void

        init(action: @escaping () -> Void) {
            self.action = action
        }

        @objc func handleTap() {
            action()
        }
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(action: action)
    }

    func makeUIView(context: Context) -> ActionAppleIDButton14822 {
        let button = ActionAppleIDButton14822(type: .continue, style: .black)
        button.cornerRadius = cornerRadius
        button.accessibilityIdentifier = accessibilityIdentifier
        if button.accessibilityLabel?.isEmpty ?? true {
            button.accessibilityLabel = "Continue with Apple"
        }
        button.isEnabled = isEnabled
        button.onActivate = { context.coordinator.handleTap() }
        button.addTarget(context.coordinator, action: #selector(Coordinator.handleTap), for: .touchUpInside)
        return button
    }

    func updateUIView(_ uiView: ActionAppleIDButton14822, context: Context) {
        context.coordinator.action = action
        uiView.cornerRadius = cornerRadius
        uiView.accessibilityIdentifier = accessibilityIdentifier
        uiView.isEnabled = isEnabled
        uiView.onActivate = { context.coordinator.handleTap() }
    }
}
#elseif canImport(AppKit)
import AppKit

private struct SystemAppleIDButtonRepresentable14822: NSViewRepresentable {
    let cornerRadius: CGFloat
    let accessibilityIdentifier: String
    let isEnabled: Bool
    let action: () -> Void

    final class Coordinator: NSObject {
        var action: () -> Void

        init(action: @escaping () -> Void) {
            self.action = action
        }

        @objc func handleTap() {
            action()
        }
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(action: action)
    }

    func makeNSView(context: Context) -> ASAuthorizationAppleIDButton {
        let button = ASAuthorizationAppleIDButton(authorizationButtonType: .continue, authorizationButtonStyle: .black)
        button.cornerRadius = cornerRadius
        button.setAccessibilityIdentifier(accessibilityIdentifier)
        button.isEnabled = isEnabled
        button.target = context.coordinator
        button.action = #selector(Coordinator.handleTap)
        return button
    }

    func updateNSView(_ nsView: ASAuthorizationAppleIDButton, context: Context) {
        context.coordinator.action = action
        nsView.cornerRadius = cornerRadius
        nsView.setAccessibilityIdentifier(accessibilityIdentifier)
        nsView.isEnabled = isEnabled
    }
}
#endif
