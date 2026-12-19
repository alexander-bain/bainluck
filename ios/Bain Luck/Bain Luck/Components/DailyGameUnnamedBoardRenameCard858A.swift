import SwiftUI

/// Ruling `858: A`: inline stand-in board rename card shown on Results directly below the rank slot
/// when the player is on the active group board as `"Player XXXX"`, matching website `unnamed-board-rename`.
struct DailyGameUnnamedBoardRenameCard858A: View {
    let standInName: String
    let dayPT: String?
    let isToday: Bool
    @Binding var draft: String
    let isBusy: Bool
    let serverError: String?
    let onClearError: () -> Void
    let onSave: () -> Void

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
        VStack(alignment: .leading, spacing: 8) {
            Text(DailyGameCopy12619.unnamedBoardRenameHeading(standInName))
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("dailyGame15642.unnamedRename.heading")

            Text(DailyGameCopy12619.unnamedBoardRenameSubtitle(dayPT: dayPT, isToday: isToday))
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            HStack(spacing: 8) {
                TextField(DailyGameCopy12619.boardNameFieldPlaceholder, text: $draft)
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
                            onSave()
                        }
                    }
                    .accessibilityLabel(DailyGameCopy12619.boardNameFieldPlaceholder)
                    .accessibilityIdentifier("dailyGame15642.unnamedRename.input")

                Button {
                    onSave()
                } label: {
                    Text(isBusy ? DailyGameCopy12619.boardRenameSavingCTA : DailyGameCopy12619.boardRenameSaveCTA)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(isSaveDisabled ? DS.textSecondaryReadable : DS.textOnAccent)
                        .padding(.horizontal, 16)
                        .frame(minHeight: 44)
                        .background(
                            isSaveDisabled ? DS.trackBg : DS.textPrimary,
                            in: RoundedRectangle(cornerRadius: 12, style: .continuous)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(isSaveDisabled ? DS.border : DS.textPrimary, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .disabled(isSaveDisabled)
                .accessibilityIdentifier("dailyGame15642.unnamedRename.save")
            }

            if let activeError, !activeError.isEmpty {
                Text(activeError)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("dailyGame15642.unnamedRename.error")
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
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dailyGame15642.unnamedRename.card")
    }
}
