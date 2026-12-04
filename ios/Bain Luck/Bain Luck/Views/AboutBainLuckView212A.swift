import SwiftUI

/// Worked 64% percentage explainer folded into the top of `AboutView` (`#14343`; formerly standalone `#14225` / `536: A`).
///
/// Legacy `AboutBainLuckView212A` callers now open `AboutView` directly at this first section.
/// Publishes NO unverified calibration outcome counts or error figures (ruling D137 / #7580).
struct AboutBainLuckView212A: View {
    var body: some View {
        AboutView()
    }
}

/// First section of `AboutView` ("What a percentage means", `#14343`), preserving the worked `64%` card verbatim.
struct WhatAPercentageMeansSection: View {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private struct TenGameSlot: Identifiable {
        let id: Int
        let label: String
        let style: SlotStyle
        enum SlotStyle { case favoriteWin, swing, underdogWin }
    }

    private let tenGameStrip: [TenGameSlot] = [
        TenGameSlot(id: 0, label: "W", style: .favoriteWin),
        TenGameSlot(id: 1, label: "W", style: .favoriteWin),
        TenGameSlot(id: 2, label: "W", style: .favoriteWin),
        TenGameSlot(id: 3, label: "W", style: .favoriteWin),
        TenGameSlot(id: 4, label: "W", style: .favoriteWin),
        TenGameSlot(id: 5, label: "W", style: .favoriteWin),
        TenGameSlot(id: 6, label: "W?", style: .swing),
        TenGameSlot(id: 7, label: "L", style: .underdogWin),
        TenGameSlot(id: 8, label: "L", style: .underdogWin),
        TenGameSlot(id: 9, label: "L", style: .underdogWin),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("What a percentage means")
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            workedExampleCard
        }
        .accessibilityIdentifier("about-what-a-percentage-means")
    }

    private var workedExampleCard: some View {
        let headerCopy = VStack(alignment: .leading, spacing: 3) {
            Text("What \(AboutCopy12672.examplePercent) means")
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text("About 2 times out of 3 — not a sure thing.")
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        let headerPercent = Text(AboutCopy12672.examplePercent)
            .font(.title.weight(.heavy).monospacedDigit())
            .foregroundStyle(DS.blueReadable)

        return VStack(alignment: .leading, spacing: 14) {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    headerPercent
                    headerCopy
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    headerCopy
                    Spacer(minLength: 8)
                    headerPercent
                }
            }

            VStack(alignment: .leading, spacing: 10) {
                Text("Across 10 games where a team starts at 64%:")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)

                ViewThatFits(in: .horizontal) {
                    badgeRow(tenGameStrip[...])
                    badgeRows([0..<5, 5..<10])
                    badgeRows([0..<4, 4..<8, 8..<10])
                }

                Text("The 64% favorite wins 6 or 7 times, and the 36% underdog still wins 3 or 4 times. An upset isn\u{2019}t a broken number \u{2014} it\u{2019}s the 36% happening.")
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(14)
            .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1)
        )
    }

    private func badgeRows(_ ranges: [Range<Int>]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(ranges.enumerated()), id: \.offset) { _, range in
                badgeRow(tenGameStrip[range])
            }
        }
    }

    private func badgeRow(_ slots: ArraySlice<TenGameSlot>) -> some View {
        HStack(spacing: 6) {
            ForEach(slots) { slot in
                slotBadge(slot)
            }
        }
    }

    private func slotBadge(_ slot: TenGameSlot) -> some View {
        let fg: Color
        let bg: Color
        switch slot.style {
        case .favoriteWin:
            fg = colorScheme == .dark ? Color(hex: "#0F172A") : .white
            bg = DS.blueReadable
        case .swing:
            fg = DS.blueReadable
            bg = DS.blueReadable.opacity(colorScheme == .dark ? 0.22 : 0.12)
        case .underdogWin:
            fg = DS.textSecondaryReadable
            bg = DS.cardBg
        }

        return Text(slot.label)
            .font(.caption.weight(.bold).monospacedDigit())
            .fixedSize(horizontal: true, vertical: false)
            .foregroundStyle(fg)
            .frame(minWidth: 26, minHeight: 28)
            .padding(.horizontal, 2)
            .background(bg, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .stroke(
                        slot.style == .swing ? DS.blueReadable : DS.border,
                        style: slot.style == .swing ? StrokeStyle(lineWidth: 1.5, dash: [3, 2]) : StrokeStyle(lineWidth: 1)
                    )
            )
    }
}
