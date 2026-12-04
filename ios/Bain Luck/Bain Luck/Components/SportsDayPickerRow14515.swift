import SwiftUI

/// Horizontal row of day pills rendered above the league pills on the Sports tab
/// (`#14515`, Rulings 584: B & 593).
struct SportsDayPickerRow14515: View {
    let pills: [SportsDayPill14515]
    @Binding var selectedDayID: String
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion

    var body: some View {
        ZStack(alignment: .trailing) {
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(pills) { pill in
                            dayButton(pill)
                                .id(pill.id)
                        }
                        Spacer().frame(width: 20)
                    }
                    .padding(.horizontal)
                }
                .onAppear {
                    if !selectedDayID.isEmpty {
                        proxy.scrollTo(selectedDayID, anchor: .center)
                    }
                }
                .onChange(of: selectedDayID) { _, newID in
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                        proxy.scrollTo(newID, anchor: .center)
                    }
                }
            }

            LinearGradient(
                colors: [
                    Color.groupedBackground.opacity(0),
                    Color.groupedBackground,
                ],
                startPoint: .leading,
                endPoint: .trailing
            )
            .frame(width: 32)
            .allowsHitTesting(false)
        }
    }

    private func dayButton(_ pill: SportsDayPill14515) -> some View {
        let isSelected = selectedDayID == pill.id
        return Button {
            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) {
                selectedDayID = pill.id
            }
        } label: {
            Text(pill.shortLabel)
                .font(.caption)
                .fontWeight(isSelected ? .semibold : .regular)
                .lineLimit(1)
                .padding(.horizontal, 14)
                .padding(.vertical, 7)
                .background(isSelected ? Color.blue.opacity(0.15) : Color.secondary.opacity(0.08))
                .foregroundStyle(isSelected ? .blue : .primary)
                .clipShape(Capsule())
                .frame(minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(pill.accessibilityLabel)
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier("sports.dayPill.\(pill.dayISO)")
    }
}
