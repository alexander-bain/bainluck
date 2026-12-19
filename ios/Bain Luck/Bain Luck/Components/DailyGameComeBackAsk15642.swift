import SwiftUI

/// Persists `"No thanks"` dismissal of the Slice 3 come-back reminder card for 3 days.
final class DailyGameComeBackDismissStore15642: @unchecked Sendable {
    static let shared = DailyGameComeBackDismissStore15642()
    static let dismissedUntilStorageName = "com.bainluck.daily.dismissedUntil"
    static let cooldownDurationSeconds: TimeInterval = 3 * 24 * 60 * 60

    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func isDismissed(now: Date = Date()) -> Bool {
        lock.lock()
        let until = defaults.double(forKey: Self.dismissedUntilStorageName)
        lock.unlock()
        guard until > 0 else { return false }
        return now.timeIntervalSince1970 < until
    }

    func dismissForThreeDays(now: Date = Date()) {
        let until = now.addingTimeInterval(Self.cooldownDurationSeconds).timeIntervalSince1970
        lock.lock()
        defaults.set(until, forKey: Self.dismissedUntilStorageName)
        lock.unlock()
    }

    func clearDismissal() {
        lock.lock()
        defaults.removeObject(forKey: Self.dismissedUntilStorageName)
        lock.unlock()
    }
}

/// `#15642` Slice 3: native come-back reminder ask with 3 true app reasons,
/// `"Remind me at 9:00 AM"` notification opt-in, and 3-day `"No thanks"` hide.
struct DailyGameComeBackReminderCard15642: View {
    let isBusy: Bool
    let isAccepted: Bool
    let statusNote: String?
    let onRemind: () -> Void
    let onNoThanks: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 8) {
                if isAccepted {
                    Image(systemName: "checkmark.circle.fill")
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.greenReadable)
                        .accessibilityHidden(true)
                }
                Text(DailyGameCopy12619.comeBackReminderHeading)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            VStack(alignment: .leading, spacing: 6) {
                ForEach(DailyGameCopy12619.comeBackReminderReasons, id: \.self) { reason in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "checkmark")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.greenReadable)
                            .padding(.top, 2)
                            .accessibilityHidden(true)
                        Text(reason)
                            .font(.subheadline)
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            if isAccepted {
                Text(DailyGameCopy12619.comeBackReminderDoneNote)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.greenReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame15642.comeBackAsk.doneNote")
            } else {
                VStack(spacing: 6) {
                    Button {
                        onRemind()
                    } label: {
                        Text(DailyGameCopy12619.comeBackReminderCTA)
                            .font(.headline.weight(.bold))
                            .foregroundStyle(DS.textOnAccent)
                            .frame(maxWidth: .infinity, minHeight: 48)
                            .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .disabled(isBusy)
                    .accessibilityIdentifier("dailyGame15642.comeBackAsk.remind")

                    Button {
                        onNoThanks()
                    } label: {
                        Text(DailyGameCopy12619.comeBackReminderNoThanks)
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .underline()
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("dailyGame15642.comeBackAsk.noThanks")
                }
            }

            if let statusNote, !statusNote.isEmpty, !isAccepted {
                Text(statusNote)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame15642.comeBackAsk.statusNote")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.comeBackAskCard")
    }
}

/// `#15642` Slice 3: plain explanation card linking to the Discover feed.
struct DailyGameWhatBainLuckIsCard15642: View {
    let onExploreDiscover: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(DailyGameCopy12619.whatBainLuckIsHeading)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text(DailyGameCopy12619.whatBainLuckIsBody)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Button {
                onExploreDiscover()
            } label: {
                Text(DailyGameCopy12619.whatBainLuckIsExploreCTA)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.blueReadable)
                    .underline()
                    .frame(minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("dailyGame15642.whatBainLuckIs.discover")
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.whatBainLuckIsCard")
    }
}
