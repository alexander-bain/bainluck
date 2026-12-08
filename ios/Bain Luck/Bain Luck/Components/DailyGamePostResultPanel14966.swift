import SwiftUI

/// #14966 (`679: A` + `692: C` + Call 192 + Call 196) — Post-result panel under today's board
/// on the Daily result screen: offers Rodeo and Showdown in one line each (links in every state)
/// and one compact sign-in ask when signed out.
struct DailyGamePostResultPanel14966<RodeoContent: View, ShowdownContent: View>: View {
    let isSignedIn: Bool
    let isSigningIn: Bool
    let authErrorMessage: String?
    let onClearAuthError: () -> Void
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void
    @ViewBuilder let rodeoDestination: () -> RodeoContent
    @ViewBuilder let showdownDestination: () -> ShowdownContent

    @Environment(\.colorScheme) private var colorScheme
    @State private var choicesOpen = false

    init(
        isSignedIn: Bool,
        isSigningIn: Bool = false,
        authErrorMessage: String? = nil,
        onClearAuthError: @escaping () -> Void = {},
        onAppleSignIn: @escaping () -> Void = {},
        onGoogleSignIn: @escaping () -> Void = {},
        @ViewBuilder rodeoDestination: @escaping () -> RodeoContent = { RodeoView14973() },
        @ViewBuilder showdownDestination: @escaping () -> ShowdownContent = { ShowdownView14973() }
    ) {
        self.isSignedIn = isSignedIn
        self.isSigningIn = isSigningIn
        self.authErrorMessage = authErrorMessage
        self.onClearAuthError = onClearAuthError
        self.onAppleSignIn = onAppleSignIn
        self.onGoogleSignIn = onGoogleSignIn
        self.rodeoDestination = rodeoDestination
        self.showdownDestination = showdownDestination
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(DailyGameCopy12619.postResultMoreWaysHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            VStack(alignment: .leading, spacing: 8) {
                NavigationLink {
                    rodeoDestination()
                } label: {
                    wayCardLabel(
                        title: PlayDoorCopy14973.rodeoTitle,
                        line: DailyGameCopy12619.postResultRodeoLine
                    )
                }
                .buttonStyle(.plain)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isButton)
                .accessibilityIdentifier("dailyGame14966.postResult.rodeo")

                NavigationLink {
                    showdownDestination()
                } label: {
                    wayCardLabel(
                        title: PlayDoorCopy14973.showdownTitle,
                        line: PlayDoorCopy14973.showdownLine
                    )
                }
                .buttonStyle(.plain)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isButton)
                .accessibilityIdentifier("dailyGame14966.postResult.showdown")
            }

            if !isSignedIn {
                Divider()
                    .overlay(DS.border)

                VStack(alignment: .leading, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(DailyGameCopy12619.postResultSignInPlayFreeLine)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(DailyGameCopy12619.postResultAddAnswersProfileLine)
                            .font(.subheadline)
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if !choicesOpen {
                        Button {
                            choicesOpen = true
                        } label: {
                            Text(DailyGameCopy12619.accountSignInCTA)
                                .font(.headline.weight(.bold))
                                .foregroundStyle(DS.textOnAccent)
                                .frame(maxWidth: .infinity, minHeight: 48)
                                .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("dailyGame14966.postResult.signInButton")
                    } else {
                        signInChoiceButtons
                    }
                }
                .accessibilityIdentifier("dailyGame14966.postResult.signInAsk")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .onChange(of: isSignedIn) { _, signedIn in
            if signedIn {
                choicesOpen = false
            }
        }
    }

    private func wayCardLabel(title: String, line: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(line)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .multilineTextAlignment(.leading)
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
    }

    private var signInChoiceButtons: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button(action: onAppleSignIn) {
                HStack(spacing: 8) {
                    Image(systemName: "apple.logo")
                        .font(.subheadline.weight(.semibold))
                    Text(PlayDoorCopy14973.appleSignInButton)
                        .font(.subheadline.weight(.semibold))
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, minHeight: 48)
                .foregroundStyle(Color.white)
                .background(Color.black, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .strokeBorder(colorScheme == .dark ? Color.white.opacity(0.22) : Color.clear, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(isSigningIn)
            .accessibilityIdentifier("dailyGame14966.postResult.appleSignIn")

            Button(action: onGoogleSignIn) {
                HStack(spacing: 8) {
                    Image(systemName: "g.circle.fill")
                        .font(.subheadline.weight(.semibold))
                    Text(PlayDoorCopy14973.googleSignInButton)
                        .font(.subheadline.weight(.semibold))
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, minHeight: 48)
                .foregroundStyle(DS.textPrimary)
                .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(isSigningIn)
            .accessibilityIdentifier("dailyGame14966.postResult.googleSignIn")

            if let authErrorMessage, !authErrorMessage.isEmpty {
                Text(authErrorMessage)
                    .font(.caption)
                    .foregroundStyle(DS.danger)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity)
                    .onTapGesture {
                        onClearAuthError()
                    }
            }
        }
        .accessibilityIdentifier("dailyGame14966.postResult.signInChoices")
    }
}
