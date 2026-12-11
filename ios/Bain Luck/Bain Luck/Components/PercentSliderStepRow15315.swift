import SwiftUI

/// Slider paired with `-1` / `+1` step buttons so players can land on exact percentages (#15315, Call 269).
struct PercentSliderStepRow15315: View {
    let value: Int
    let range: ClosedRange<Int>
    let sliderLabel: String?
    let stepSubjectLabel: String?
    let sliderIdentifier: String
    let stepDownIdentifier: String
    let stepUpIdentifier: String
    let onChange: (Int) -> Void

    init(
        value: Int,
        range: ClosedRange<Int> = 1...99,
        sliderLabel: String? = nil,
        stepSubjectLabel: String? = nil,
        sliderIdentifier: String,
        stepDownIdentifier: String,
        stepUpIdentifier: String,
        onChange: @escaping (Int) -> Void
    ) {
        self.value = value
        self.range = range
        self.sliderLabel = sliderLabel
        self.stepSubjectLabel = stepSubjectLabel
        self.sliderIdentifier = sliderIdentifier
        self.stepDownIdentifier = stepDownIdentifier
        self.stepUpIdentifier = stepUpIdentifier
        self.onChange = onChange
    }

    var body: some View {
        HStack(spacing: 8) {
            stepButton(
                title: "−1",
                accessibilityLabel: stepAccessibilityLabel("Down 1"),
                identifier: stepDownIdentifier,
                disabled: value <= range.lowerBound
            ) {
                onChange(max(range.lowerBound, value - 1))
            }

            sliderControl

            stepButton(
                title: "+1",
                accessibilityLabel: stepAccessibilityLabel("Up 1"),
                identifier: stepUpIdentifier,
                disabled: value >= range.upperBound
            ) {
                onChange(min(range.upperBound, value + 1))
            }
        }
    }

    private func stepAccessibilityLabel(_ base: String) -> String {
        guard let trimmed = stepSubjectLabel?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return base
        }
        return "\(base), \(trimmed)"
    }

    @ViewBuilder
    private var sliderControl: some View {
        let slider = Slider(
            value: Binding(
                get: { Double(value) },
                set: { onChange(Int($0.rounded())) }
            ),
            in: Double(range.lowerBound)...Double(range.upperBound),
            step: 1
        )
        .tint(DS.blueReadable)
        .accessibilityIdentifier(sliderIdentifier)

        if let sliderLabel {
            slider.accessibilityLabel(sliderLabel)
        } else {
            slider
        }
    }

    private func stepButton(
        title: String,
        accessibilityLabel: String,
        identifier: String,
        disabled: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.heavy).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .frame(minWidth: 44, minHeight: 44)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(DS.border, lineWidth: 1.5)
                )
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.45 : 1.0)
        .accessibilityLabel(accessibilityLabel)
        .accessibilityIdentifier(identifier)
    }
}
