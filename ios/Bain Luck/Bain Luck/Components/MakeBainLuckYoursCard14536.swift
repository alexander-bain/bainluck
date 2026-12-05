import SwiftUI

enum AccountPitchBulletIcon14536: Equatable, Sendable {
    case starGreen
    case sparklesBlue
    case trophyAmber
    case clockSecondary
}

struct AccountPitchBullet14536: Equatable, Identifiable, Sendable {
    let text: String
    let icon: AccountPitchBulletIcon14536
    let isComing: Bool

    var id: String { text }
}

/// Owner-approved copy & ordering for the #14536 (`590: A` + Call 139) iPhone pitch card.
enum AccountPitchCopy14536 {
    static let headline = "Make Bain Luck yours"
    static let discoverBullet = "A Discover feed that learns from every swipe."
    static let syncBullet = "Your teams and markets, one tap away on every device."
    static let comingBullet = "Coming: how you do by category, and against friends."

    static let appleButtonTitle = "Continue with Apple"
    static let googleButtonTitle = "Continue with Google"
    static let exitButtonTitle = "Not now · keep on this iPhone"

    static let emptyMyStuffHeadline = "Follow a team or a market and it lands here."
    static let emptyMyStuffHelper = "Tap Follow on any team or league — no account needed."

    static func bullets(leadWithTeamsAndMarkets: Bool) -> [AccountPitchBullet14536] {
        let discover = AccountPitchBullet14536(
            text: discoverBullet,
            icon: .sparklesBlue,
            isComing: false
        )
        let sync = AccountPitchBullet14536(
            text: syncBullet,
            icon: .starGreen,
            isComing: false
        )
        var list = leadWithTeamsAndMarkets ? [sync, discover] : [discover, sync]
        // #6501 / Call 139: Keep "Your game record, kept." gated behind
        // `ReleaseSurfaces.predictionsExperienceEnabled` rather than deleted.
        if ReleaseSurfaces.predictionsExperienceEnabled {
            list.append(
                AccountPitchBullet14536(
                    text: "Your game record, kept.",
                    icon: .trophyAmber,
                    isComing: false
                )
            )
        }
        list.append(
            AccountPitchBullet14536(
                text: comingBullet,
                icon: .clockSecondary,
                isComing: true
            )
        )
        return list
    }
}

/// Non-blocking account pitch card used across all 3 #14536 iPhone places:
/// - Place 1: First-follow / first-finished-game / tenth-swipe moment sheet
/// - Place 2: Empty `My Stuff` (signed out) below the Follow explanation
/// - Place 3: `My Stuff` with followed teams/markets or pins (signed out)
struct MakeBainLuckYoursCard14536: View {
    @Environment(\.colorScheme) private var colorScheme
    @ScaledMetric(relativeTo: .subheadline) private var bulletIconWidth: CGFloat = 22

    var leadWithTeamsAndMarkets: Bool = false
    var confirmationBanner: String? = nil
    var isSigningIn: Bool = false
    var errorMessage: String? = nil
    var onClearError: (() -> Void)? = nil
    let onAppleSignIn: () -> Void
    let onGoogleSignIn: () -> Void
    let onDismissLocalOnly: () -> Void

    private var bullets: [AccountPitchBullet14536] {
        AccountPitchCopy14536.bullets(leadWithTeamsAndMarkets: leadWithTeamsAndMarkets)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let confirmationBanner, !confirmationBanner.isEmpty {
                confirmationBannerView(confirmationBanner)
            }

            VStack(alignment: .leading, spacing: 16) {
                Text(AccountPitchCopy14536.headline)
                    .font(.title3.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                VStack(alignment: .leading, spacing: 12) {
                    ForEach(bullets) { bullet in
                        bulletRow(bullet)
                    }
                }

                VStack(spacing: 10) {
                    Button(action: onAppleSignIn) {
                        HStack(spacing: 8) {
                            Image(systemName: "apple.logo")
                                .font(.subheadline.weight(.semibold))
                            Text(AccountPitchCopy14536.appleButtonTitle)
                                .font(.subheadline.weight(.semibold))
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 14)
                        .frame(maxWidth: .infinity, minHeight: 50)
                        .foregroundStyle(Color.white)
                        .background(
                            Color.black,
                            in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .strokeBorder(colorScheme == .dark ? Color.white.opacity(0.22) : Color.clear, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                    .disabled(isSigningIn)
                    .accessibilityIdentifier("earnedSignIn212A.apple")

                    Button(action: onGoogleSignIn) {
                        HStack(spacing: 8) {
                            Image(systemName: "g.circle.fill")
                                .font(.subheadline.weight(.semibold))
                            Text(AccountPitchCopy14536.googleButtonTitle)
                                .font(.subheadline.weight(.semibold))
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 14)
                        .frame(maxWidth: .infinity, minHeight: 50)
                        .foregroundStyle(DS.textPrimary)
                        .background(
                            DS.trackBg,
                            in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(DS.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                    .disabled(isSigningIn)
                    .accessibilityIdentifier("earnedSignIn212A.google")

                    if let errorMessage, !errorMessage.isEmpty {
                        Text(errorMessage)
                            .font(.caption)
                            .foregroundStyle(DS.danger)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity)
                            .onTapGesture {
                                onClearError?()
                            }
                    }

                    Button(action: onDismissLocalOnly) {
                        Text(AccountPitchCopy14536.exitButtonTitle)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.blueReadable)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.vertical, 6)
                            .frame(maxWidth: .infinity, minHeight: 44)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("earnedSignIn212A.keepOnIphone")
                }
            }
            .padding(18)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                DS.cardBg,
                in: RoundedRectangle(cornerRadius: 16, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(DS.blueReadable.opacity(colorScheme == .dark ? 0.40 : 0.25), lineWidth: 1)
            )
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("earnedSignInCard212A")
        }
    }

    private func confirmationBannerView(_ text: String) -> some View {
        HStack(alignment: .center, spacing: 12) {
            Image(systemName: "checkmark.circle.fill")
                .font(.title3)
                .foregroundStyle(DS.greenReadable)
                .accessibilityHidden(true)

            Text(text)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            DS.cardBg,
            in: RoundedRectangle(cornerRadius: 14, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("accountPitch14536.confirmationBanner")
    }

    private func bulletRow(_ bullet: AccountPitchBullet14536) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: iconName(for: bullet.icon))
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(iconColor(for: bullet.icon))
                .frame(minWidth: bulletIconWidth, alignment: .center)
                .padding(.top, 2)
                .accessibilityHidden(true)

            Text(bullet.text)
                .font(.subheadline)
                .foregroundStyle(bullet.isComing ? DS.textSecondaryReadable : DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func iconName(for icon: AccountPitchBulletIcon14536) -> String {
        switch icon {
        case .starGreen: return "star.fill"
        case .sparklesBlue: return "sparkles"
        case .trophyAmber: return "trophy.fill"
        case .clockSecondary: return "clock"
        }
    }

    private func iconColor(for icon: AccountPitchBulletIcon14536) -> Color {
        switch icon {
        case .starGreen: return DS.greenReadable
        case .sparklesBlue: return DS.blueReadable
        case .trophyAmber: return DS.amber
        case .clockSecondary: return DS.textSecondaryReadable
        }
    }
}

/// Place 2 top card for signed-out `My Stuff` before any follow/pin is added.
struct MyStuffEmptyFollowCard14536: View {
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: "star")
                .font(.title2.weight(.semibold))
                .foregroundStyle(DS.blueReadable)
                .accessibilityHidden(true)

            Text(AccountPitchCopy14536.emptyMyStuffHeadline)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            Text(AccountPitchCopy14536.emptyMyStuffHelper)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 20)
        .frame(maxWidth: .infinity, alignment: .center)
        .background(
            DS.cardBg,
            in: RoundedRectangle(cornerRadius: 16, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("myStuffEmptyFollowCard14536")
    }
}
