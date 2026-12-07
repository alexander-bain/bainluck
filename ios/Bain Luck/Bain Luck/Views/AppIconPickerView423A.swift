#if os(iOS)
import SwiftUI

/// Rounded preview thumbnail of an icon choice (`AppIconPreview*`).
/// Original artwork supplied by Alex.
struct AppIconPreviewBadge423A: View {
    let assetName: String
    var size: CGFloat

    init(choice: AppIconChoice423A, size: CGFloat) {
        self.assetName = choice.previewAssetName
        self.size = size
    }

    init(option: AppIconListOption640A, size: CGFloat) {
        self.assetName = option.previewAssetName
        self.size = size
    }

    init(assetName: String, size: CGFloat) {
        self.assetName = assetName
        self.size = size
    }

    var body: some View {
        let cornerRadius = size * 0.225
        Image(assetName)
            .resizable()
            .interpolation(.high)
            .aspectRatio(1, contentMode: .fill)
            .frame(width: size, height: size)
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .stroke(Color.barTrack.opacity(0.6), lineWidth: 0.5)
            )
            .accessibilityHidden(true)
    }
}

/// Settings -> App icon picker list (#13767, ruling 423: A; crown option unlocked by 640: A).
struct AppIconPickerView423A: View {
    private let switcher: AppIconSwitcher423A
    private let crownStore: DailyGameWinnerCrownSwitch640A
    private let onSelectChoice: ((AppIconChoice423A) -> Void)?
    private let onSelectOption: ((AppIconListOption640A) -> Void)?

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var selectedOption: AppIconListOption640A
    @State private var applyingOption: AppIconListOption640A?
    @State private var errorMessage: String?

    init(
        switcher: AppIconSwitcher423A = .live,
        crownStore: DailyGameWinnerCrownSwitch640A = .shared,
        onSelectChoice: ((AppIconChoice423A) -> Void)? = nil,
        onSelectOption: ((AppIconListOption640A) -> Void)? = nil
    ) {
        self.switcher = switcher
        self.crownStore = crownStore
        self.onSelectChoice = onSelectChoice
        self.onSelectOption = onSelectOption
        _selectedOption = State(
            initialValue: AppIconListOption640A.from(alternateIconName: switcher.currentIconName())
        )
    }

    private var availableOptions: [AppIconListOption640A] {
        AppIconListOption640A.availableOptions(
            crownUnlocked: crownStore.isCrownEarned && crownStore.canApplyCrown,
            activeAlternateIconName: switcher.currentIconName()
        )
    }

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                ForEach(availableOptions) { option in
                    optionRow(option)
                }

                if let errorMessage {
                    Text(errorMessage)
                        .font(.footnote)
                        .foregroundStyle(.red)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 4)
                        .accessibilityIdentifier("appIconPicker.error")
                }
            }
            .padding()
            .frame(maxWidth: PreferencesView.readableDetailMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .background(Color.groupedBackground)
        .navigationTitle("App icon")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .onAppear {
            selectedOption = AppIconListOption640A.from(alternateIconName: switcher.currentIconName())
        }
    }

    private func optionRow(_ option: AppIconListOption640A) -> some View {
        let isSelected = selectedOption == option
        let isApplying = applyingOption == option

        return Button {
            select(option)
        } label: {
            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            AppIconPreviewBadge423A(option: option, size: 52)
                            Spacer(minLength: 8)
                            selectionIndicator(isSelected: isSelected, isApplying: isApplying)
                        }
                        Text(option.displayName)
                            .font(.body.weight(.medium))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)
                    }
                } else {
                    HStack(spacing: 14) {
                        AppIconPreviewBadge423A(option: option, size: 48)

                        Text(option.displayName)
                            .font(.body.weight(.medium))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                            .multilineTextAlignment(.leading)

                        Spacer(minLength: 8)

                        selectionIndicator(isSelected: isSelected, isApplying: isApplying)
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(
                RoundedRectangle(cornerRadius: 14)
                    .stroke(
                        isSelected ? Color.accentColor.opacity(0.45) : Color.barTrack.opacity(0.4),
                        lineWidth: isSelected ? 1 : 0.5
                    )
            )
            .shadow(color: .black.opacity(0.03), radius: 4, x: 0, y: 2)
        }
        .buttonStyle(.plain)
        .disabled(applyingOption != nil)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(option.displayName)
        .accessibilityValue(isApplying ? "Updating app icon" : "")
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier("appIconPicker.option.\(option.id)")
    }

    @ViewBuilder
    private func selectionIndicator(isSelected: Bool, isApplying: Bool) -> some View {
        if isApplying {
            ProgressView()
                .controlSize(.small)
        } else if isSelected {
            Image(systemName: "checkmark.circle.fill")
                .font(.title3)
                .foregroundStyle(Color.accentColor)
                .accessibilityHidden(true)
        }
    }

    private func select(_ option: AppIconListOption640A) {
        guard applyingOption == nil else { return }
        let currentName = switcher.currentIconName()
        guard currentName != option.alternateIconName, switcher.supportsAlternateIcons() else {
            selectedOption = AppIconListOption640A.from(alternateIconName: currentName)
            return
        }
        applyingOption = option
        errorMessage = nil
        Task { @MainActor in
            do {
                try await switcher.setIconName(option.alternateIconName)
                let confirmed = AppIconListOption640A.from(alternateIconName: switcher.currentIconName())
                selectedOption = confirmed
                onSelectOption?(confirmed)
                if case .standard(let choice) = confirmed {
                    onSelectChoice?(choice)
                }
            } catch {
                selectedOption = AppIconListOption640A.from(alternateIconName: switcher.currentIconName())
                errorMessage = "Couldn't switch the app icon right now."
            }
            applyingOption = nil
        }
    }
}
#endif
