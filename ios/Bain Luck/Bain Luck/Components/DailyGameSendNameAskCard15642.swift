import SwiftUI

/// `#15642` Slice 4 (`Call 186` + `Call 312` item 2): inline name prompt shown once
/// when an unnamed player taps `Send challenge`, offering one-tap `"Save and send"`
/// (prefilled with signed-in given name on tap only) or `"Skip"`.
struct DailyGameSendNameAskCard15642: View {
    @Binding var draft: String
    let isBusy: Bool
    let serverError: String?
    let dayPT: String?
    let isToday: Bool
    let onClearError: () -> Void
    let onSaveAndSend: () -> Void
    let onSkip: () -> Void

    init(
        draft: Binding<String>,
        isBusy: Bool,
        serverError: String?,
        dayPT: String? = nil,
        isToday: Bool = true,
        onClearError: @escaping () -> Void,
        onSaveAndSend: @escaping () -> Void,
        onSkip: @escaping () -> Void
    ) {
        self._draft = draft
        self.isBusy = isBusy
        self.serverError = serverError
        self.dayPT = dayPT
        self.isToday = isToday
        self.onClearError = onClearError
        self.onSaveAndSend = onSaveAndSend
        self.onSkip = onSkip
    }

    private var cleanedName: String? {
        DailyGameChallengeLink639A.cleanNickname(draft)
    }

    private var hasDisallowedChars: Bool {
        !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && (!DailyGameChallengeLink639A.isAllowedNicknameChars(draft) || cleanedName?.lowercased() == "you")
    }

    private var isSaveDisabled: Bool {
        isBusy || cleanedName == nil || hasDisallowedChars
    }

    private var activeError: String? {
        if hasDisallowedChars {
            return DailyGameCopy12619.sendNameInvalidError
        }
        return serverError
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(DailyGameCopy12619.sendNameHeading)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15642.sendName.heading")

            Text(DailyGameCopy12619.sendNameBody(dayPT: dayPT, isToday: isToday))
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            TextField(DailyGameCopy12619.sendNamePlaceholder, text: $draft)
                .textFieldStyle(.roundedBorder)
                #if os(iOS)
                .textInputAutocapitalization(.words)
                #endif
                .autocorrectionDisabled()
                .onChange(of: draft) { _, newValue in
                    let scalars = newValue.unicodeScalars
                    if scalars.count > 12 {
                        draft = String(String.UnicodeScalarView(scalars.prefix(12)))
                    }
                    onClearError()
                }
                .onSubmit {
                    if !isSaveDisabled {
                        onSaveAndSend()
                    }
                }
                .accessibilityLabel(DailyGameCopy12619.sendNamePlaceholder)
                .accessibilityIdentifier("dailyGame15642.sendName.input")

            if let activeError, !activeError.isEmpty {
                Text(activeError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame15642.sendName.error")
            }

            HStack(spacing: 8) {
                Button {
                    onSaveAndSend()
                } label: {
                    Text(isBusy ? DailyGameCopy12619.sendNameSavingCTA : DailyGameCopy12619.sendNameSaveCTA)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(isSaveDisabled ? DS.textSecondaryReadable : DS.textOnAccent)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(
                            isSaveDisabled ? DS.trackBg : DS.blueReadable,
                            in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(isSaveDisabled ? DS.border : DS.blueReadable, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .disabled(isSaveDisabled)
                .accessibilityIdentifier("dailyGame15642.sendName.save")

                Button {
                    onSkip()
                } label: {
                    Text(DailyGameCopy12619.sendNameSkipCTA)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .padding(.horizontal, 16)
                        .frame(minHeight: 44)
                        .background(DS.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(DS.border, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("dailyGame15642.sendName.skip")
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.sendName.ask")
    }
}
