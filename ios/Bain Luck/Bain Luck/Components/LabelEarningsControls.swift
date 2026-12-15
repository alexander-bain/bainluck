import SwiftUI

/// Keep the same slots while progress loads and when the next answer reaches the limit.
struct LabelEarningStrip: View {
    let detail: LabelEarningDetail?
    let legacy: LabelReviewProgress.Earnings?
    let loading: Bool
    @Environment(\.dynamicTypeSize) private var typeSize

    private var value: String {
        if let amount = detail?.sincePayment ?? legacy?.sincePayment { return amount.amountText }
        return loading ? "Checking…" : "Unavailable"
    }

    private var checks: String {
        guard let detail else { return loading ? "Checking recent answers…" : "Open progress for your fact checks." }
        return "\(detail.counted) counted · \(detail.checkLine)"
    }

    private var explanation: String {
        guard let detail else { return "Tap for progress and feedback." }
        let status = detail.accuracyApplies ? "Checks affect pay" : "Full rate for now"
        return "\(status) · \(detail.catchLine)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(detail?.provisional == true ? "Since last payment (est.)" : "Since last payment")
                    .font(.subheadline.weight(.medium))
                Spacer(minLength: 0)
                Text(value)
                    .font(.headline.bold())
                Image(systemName: "chevron.right").font(.caption)
            }
            .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
            .minimumScaleFactor(0.8)
            Text(checks).foregroundStyle(DS.textSecondaryReadable)
            Text(explanation).foregroundStyle(DS.textSecondaryReadable)
            Label {
                let status = detail?.limitNotice ?? (detail?.provisional == true
                    ? "Estimate. Today’s earnings settle at midnight Pacific."
                    : "Tap to see how your answers helped.")
                if typeSize.isAccessibilitySize {
                    Text(status).lineLimit(nil)
                } else {
                    Text(status).lineLimit(2, reservesSpace: true)
                }
            } icon: {
                Image(systemName: detail?.limitReached == true ? "exclamationmark.circle.fill" : "info.circle")
                    .foregroundStyle(detail?.limitReached == true ? Color.orange : DS.textSecondaryReadable)
            }
            .font(.caption.weight(.semibold))
            .foregroundStyle(detail?.limitReached == true ? Color.primary : DS.textSecondaryReadable)
            .accessibilityIdentifier("label-earnings-status")
        }
        .font(.caption)
        .monospacedDigit()
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .privacySensitive()
    }
}

struct LabelEarningsBreakdown: View {
    let detail: LabelEarningDetail

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(detail.provisional ? "Since last payment · Estimate" : "Since last payment")
                .font(.subheadline)
            Text(detail.sincePayment.amountText).font(.title.bold())
            if detail.provisional {
                Text("Today’s estimate settles at midnight Pacific. Only finished days can be recorded as paid.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            }
        }
        .accessibilityElement(children: .combine)
        LabeledContent("Ready to record", value: detail.ready.amountText)
        LabeledContent("Answers counted", value: detail.counted.formatted())
        LabeledContent("Answers past the limit", value: detail.unpaidAnswers.formatted())
        if let warning = detail.limitNotice { Label(warning, systemImage: "exclamationmark.circle") }
        VStack(alignment: .leading, spacing: 4) {
            Text(detail.checkLine)
            Text(detail.accuracyApplies
                 ? "For some cards we already know the answer. How many you get right sets what each answer earns. Your opinions never affect the rate."
                 : "For some cards we already know the answer. You earn the full rate until you’ve answered enough of those checks.")
                .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
        }
        VStack(alignment: .leading, spacing: 4) {
            Text(detail.catchLine)
            Text("An approved Fix or Drop note adds a bonus on the day it’s approved, even past the limit.")
                .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
        }
    }
}

/// One shared, revision-bound edit. Text stays in this view's session.
struct LabelPlanForm: View {
    @Binding var values: LabelPlan
    let kinds: [LabelPlanOffer.Kind]
    let configured: Bool
    let changed: Bool
    let discard: () -> Void
    let save: () -> Void
    @State private var expanded = false
    @State private var confirming = false
    @FocusState private var editing: Bool
    @Environment(\.scenePhase) private var phase

    var body: some View {
        DisclosureGroup(isExpanded: $expanded) {
            Text("The same settings apply to every helper. Each saved answer counts once. Skips and practice don’t count.")
                .font(.footnote)
            heading("Rate per answer in USD")
            ForEach(kinds) { kind in
                field(kind.label, text: Binding(
                    get: { values.rates[kind.key] ?? "" },
                    set: { values.rates[kind.key] = $0.isEmpty ? nil : $0 }
                ))
            }
            heading("Daily limit and catches")
            field("Daily limit in USD (optional)", text: Binding(
                get: { values.dailyCap ?? "" },
                set: { values.dailyCap = $0.isEmpty ? nil : $0 }
            ))
            Text("Leave the limit blank for no limit. Later answers are saved without pay once the limit is reached.")
                .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            field("Bonus for a good catch in USD", text: $values.catchBonus)
            Text("Approved notes earn this bonus outside the limit.").font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            heading("Recent fact checks")
            field("Checks before accuracy affects pay", text: $values.minimumChecks)
            field("Recent checks to use", text: $values.recentChecks)
            field("Score for no pay (%)", text: $values.zeroPercent)
            field("Score for full pay (%)", text: $values.fullPercent)
            Text("The full rate applies until there are enough checks. Only facts affect pay. Each day closes at midnight Pacific.")
                .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            heading("When to start")
            field("Start day in Pacific time", text: $values.startDay, date: true)
            Text("Use YYYY-MM-DD. Changes only apply to future answers.")
                .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            if changed, let message = values.validationMessage(for: kinds) {
                Label(message, systemImage: "info.circle").font(.footnote)
            }
            Button("Save for everyone") {
                editing = false
                confirming = true
            }
            .disabled(!changed || values.validationMessage(for: kinds) != nil)
            .accessibilityIdentifier("label-plan-save")
            if changed {
                Button("Discard changes", role: .destructive) {
                    editing = false
                    discard()
                }
            }
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                Label(configured ? "Earnings settings" : "Set rates for everyone", systemImage: "slider.horizontal.3")
                    .font(.headline)
                Text(changed ? "Unsaved changes" : configured ? "Shared by all helpers" : "Earnings start only after setup.")
                    .font(.caption).foregroundStyle(DS.textSecondaryReadable)
            }
        }
        .privacySensitive()
        .alert("Save these settings for everyone?", isPresented: $confirming) {
            Button("Save settings", action: save)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Only future answers will use these settings. Earlier answers keep their rates.")
        }
        .onChange(of: phase) { _, next in if next != .active { confirming = false } }
        .onChange(of: expanded) { _, open in if !open { editing = false } }
    }

    private func heading(_ title: String) -> some View {
        Text(title).font(.subheadline.bold()).padding(.top, 8)
    }

    private func field(_ title: String, text: Binding<String>, date: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.subheadline.weight(.medium))
            TextField(title, text: text)
                .textFieldStyle(.roundedBorder)
                .autocorrectionDisabled()
                .focused($editing)
                #if os(iOS)
                .keyboardType(date ? .numbersAndPunctuation : .decimalPad)
                #endif
                .accessibilityLabel(title)
        }
    }
}

struct LabelCatchList: View {
    let row: LabelReviewProgress.Summary
    @ObservedObject var model: LabelProgressModel
    @State private var confirming: LabelCatch?
    @Environment(\.scenePhase) private var phase

    var body: some View {
        let pending = (row.catches ?? []).filter(\.valid)
        if !pending.isEmpty {
            DisclosureGroup("Notes to review (\(pending.count))") {
                ForEach(Array(pending.enumerated()), id: \.offset) { _, item in
                    VStack(alignment: .leading, spacing: 8) {
                        Text([item.kind, item.answer.capitalized, LabelDisplay.calendarDay(item.day) ?? item.day]
                            .joined(separator: " · ")).font(.caption.weight(.medium))
                        Text(verbatim: item.note).font(.body).fixedSize(horizontal: false, vertical: true)
                        Button("Mark as a good catch") { confirming = item }
                            .disabled(!model.canConfirm(item, for: row))
                            .buttonStyle(.bordered)
                    }
                    .padding(.vertical, 6)
                }
            }
            .privacySensitive()
            .alert("Mark this as a good catch?", isPresented: Binding(
                get: { confirming != nil }, set: { if !$0 { confirming = nil } }
            ), presenting: confirming) { item in
                Button("Approve catch") { Task { await model.markCatch(item, for: row) } }
                    .disabled(!model.canConfirm(item, for: row))
                Button("Cancel", role: .cancel) {}
            } message: { _ in Text("This adds a bonus for \(row.label) today, outside the daily limit.") }
            .onChange(of: phase) { _, next in if next != .active { confirming = nil } }
        }
    }
}
