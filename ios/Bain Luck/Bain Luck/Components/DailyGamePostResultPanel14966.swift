import SwiftUI

struct DailyGameSignInChoiceButtons14966: View {
    let isSigningIn: Bool
    let authErrorMessage: String?
    let appleIdentifier: String
    let googleIdentifier: String
    let choicesIdentifier: String
    let onClearAuthError: () -> Void
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            SystemAppleSignInButton14822(
                minHeight: 48,
                accessibilityIdentifier: appleIdentifier,
                action: onAppleSignIn
            )
            .disabled(isSigningIn)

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
            .accessibilityIdentifier(googleIdentifier)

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
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(choicesIdentifier)
    }
}

/// #14966 (`679: A` + `692: C` + Call 192 + Call 196) — Post-result panel under today's board
/// on the Daily result screen: offers Rodeo and Showdown in one line each (links in every state)
/// and optional sign-in ask (kept for standalone panels; disabled in DailyGameView since `#15642` Slice 5).
struct DailyGamePostResultPanel14966<RodeoContent: View, ShowdownContent: View>: View {
    let isSignedIn: Bool
    let showsSignInAsk: Bool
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
        showsSignInAsk: Bool = true,
        isSigningIn: Bool = false,
        authErrorMessage: String? = nil,
        onClearAuthError: @escaping () -> Void = {},
        onAppleSignIn: @escaping () -> Void = {},
        onGoogleSignIn: @escaping () -> Void = {},
        @ViewBuilder rodeoDestination: @escaping () -> RodeoContent = { RodeoView14973() },
        @ViewBuilder showdownDestination: @escaping () -> ShowdownContent = { ShowdownView14973() }
    ) {
        self.isSignedIn = isSignedIn
        self.showsSignInAsk = showsSignInAsk
        self.isSigningIn = isSigningIn
        self.authErrorMessage = authErrorMessage
        self.onClearAuthError = onClearAuthError
        self.onAppleSignIn = onAppleSignIn
        self.onGoogleSignIn = onGoogleSignIn
        self.rodeoDestination = rodeoDestination
        self.showdownDestination = showdownDestination
    }

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(DailyGameCopy12619.postResultMoreWaysHeading)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    rodeoLink
                    showdownLink
                }
            } else {
                LazyVGrid(
                    columns: [
                        GridItem(.flexible(), spacing: 8, alignment: .top),
                        GridItem(.flexible(), spacing: 8, alignment: .top),
                    ],
                    alignment: .leading,
                    spacing: 8
                ) {
                    rodeoLink
                    showdownLink
                }
            }

            if showsSignInAsk && !isSignedIn {
                Divider()
                    .overlay(DS.border)

                VStack(alignment: .leading, spacing: 10) {
                    Text(DailyGameCopy12619.postResultAddAnswersProfileLine)
                        .font(.subheadline)
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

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
                .accessibilityElement(children: .contain)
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

    private var rodeoLink: some View {
        NavigationLink {
            rodeoDestination()
        } label: {
            wayCardLabel(
                title: DailyGameCopy12619.postResultRodeoTitle,
                line: DailyGameCopy12619.postResultRodeoLine
            )
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityIdentifier("dailyGame14966.postResult.rodeo")
    }

    private var showdownLink: some View {
        NavigationLink {
            showdownDestination()
        } label: {
            wayCardLabel(
                title: DailyGameCopy12619.postResultShowdownTitle,
                line: DailyGameCopy12619.postResultShowdownLine
            )
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityIdentifier("dailyGame14966.postResult.showdown")
    }

    private func wayCardLabel(title: String, line: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(line)
                .font(.caption)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .multilineTextAlignment(.leading)
        .padding(12)
        .frame(maxWidth: .infinity, minHeight: 84, maxHeight: .infinity, alignment: .topLeading)
        .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
    }

    private var signInChoiceButtons: some View {
        DailyGameSignInChoiceButtons14966(
            isSigningIn: isSigningIn,
            authErrorMessage: authErrorMessage,
            appleIdentifier: "dailyGame14966.postResult.appleSignIn",
            googleIdentifier: "dailyGame14966.postResult.googleSignIn",
            choicesIdentifier: "dailyGame14966.postResult.signInChoices",
            onClearAuthError: onClearAuthError,
            onAppleSignIn: onAppleSignIn,
            onGoogleSignIn: onGoogleSignIn
        )
    }
}
