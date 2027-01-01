import SwiftUI

/// The card keeps its full warning even when the balance is collapsed.
struct LabelEarningStrip: View {
    let detail: LabelEarningDetail?
    let legacy: LabelReviewProgress.Earnings?
    let loading: Bool
    var compact = false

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
                if compact {
                    Text(detail?.provisional == true ? "Est. \(value)" : value).font(.subheadline.bold())
                    if let detail {
                        Text("· \(detail.counted) counted").font(.subheadline)
                    }
                    Spacer(minLength: 0)
                } else {
                    Text(detail?.provisional == true ? "Since last payment (est.)" : "Since last payment")
                        .font(.subheadline.weight(.medium))
                    Spacer(minLength: 0)
                    Text(value).font(.headline.bold())
                }
                Image(systemName: "chevron.right").font(.caption)
            }
            .fixedSize(horizontal: false, vertical: true)
            if !compact {
                Text(checks).foregroundStyle(DS.textSecondaryReadable)
                Text(explanation).foregroundStyle(DS.textSecondaryReadable)
            }
            if let warning = detail?.limitNotice {
                Label(warning, systemImage: "exclamationmark.circle.fill")
                    .fixedSize(horizontal: false, vertical: true)
                    .font(.caption.weight(.semibold))
                    .accessibilityIdentifier("label-earnings-status")
            } else if !compact {
                Text(detail?.provisional == true
                     ? "Today’s pay is final at midnight Pacific."
                     : "Tap to see how your answers helped.")
                    .foregroundStyle(DS.textSecondaryReadable)
            }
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
            Text(detail.provisional ? "Since last payment, including today’s estimate" : "Since last payment")
                .font(.subheadline)
            Text(detail.sincePayment.amountText).font(.title.bold())
            if detail.provisional {
                Text("Only today’s pay can change. It becomes final at midnight Pacific.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            }
        }
        .accessibilityElement(children: .combine)
        LabeledContent("Already final, through yesterday", value: detail.ready.amountText)
        LabeledContent("Answers counted", value: detail.counted.formatted())
        LabeledContent("Answers saved without pay", value: detail.unpaidAnswers.formatted())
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
    @State private var expanded: Bool
    @State private var confirming = false
    @FocusState private var editing: Bool
    @Environment(\.scenePhase) private var phase

    init(
        values: Binding<LabelPlan>,
        kinds: [LabelPlanOffer.Kind],
        configured: Bool,
        changed: Bool,
        initiallyExpanded: Bool = false,
        discard: @escaping () -> Void,
        save: @escaping () -> Void
    ) {
        _values = values
        self.kinds = kinds
        self.configured = configured
        self.changed = changed
        self.discard = discard
        self.save = save
        _expanded = State(initialValue: initiallyExpanded)
    }

    var body: some View {
        let validationError = values.validationMessage(for: kinds)
        VStack(alignment: .leading, spacing: 8) {
            DisclosureGroup(isExpanded: $expanded) {
                Text("The same settings apply to every helper. Each saved answer counts once. Skips and practice don’t count.")
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                heading("Rate per answer in USD")
                ForEach(kinds) { kind in
                    field(kind.label, placeholder: "0.05", currencyPrefix: true, text: Binding(
                        get: { values.rates[kind.key] ?? "" },
                        set: { values.rates[kind.key] = $0.isEmpty ? nil : $0 }
                    ))
                }
                heading("Daily limit and catches")
                field("Daily limit (optional)", placeholder: "25.00", currencyPrefix: true, text: Binding(
                    get: { values.dailyCap ?? "" },
                    set: { values.dailyCap = $0.isEmpty ? nil : $0 }
                ))
                Text("Leave the limit blank for no limit. Later answers are saved without pay once the limit is reached.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
                field("Bonus for a good catch", placeholder: "0.25", currencyPrefix: true, text: $values.catchBonus)
                Text("Approved notes earn this bonus outside the limit.").font(.footnote).foregroundStyle(DS.textSecondaryReadable)
                heading("Recent fact checks")
                field("Checks before accuracy affects pay", placeholder: "10", text: $values.minimumChecks)
                field("Recent checks to use", placeholder: "20", text: $values.recentChecks)
                field("Score for no pay", placeholder: "50", unitSuffix: "%", text: $values.zeroPercent)
                field("Score for full pay", placeholder: "85", unitSuffix: "%", text: $values.fullPercent)
                Text("The full rate applies until there are enough checks. Only facts affect pay. Each day closes at midnight Pacific.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
                heading("When to start")
                field("Start day in Pacific time", placeholder: "YYYY-MM-DD", text: $values.startDay, date: true)
                Text("Use YYYY-MM-DD. Changes only apply to future answers.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
                if changed, let message = validationError {
                    Label(message, systemImage: "info.circle").font(.footnote)
                }
                Button {
                    editing = false
                    confirming = true
                } label: {
                    Text("Save for everyone")
                        .font(.subheadline.weight(.semibold))
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .disabled(!changed || validationError != nil)
                .padding(.top, 6)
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

            if !expanded && changed {
                VStack(alignment: .leading, spacing: 6) {
                    if let message = validationError {
                        Label(message, systemImage: "info.circle")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    HStack(spacing: 8) {
                        Button {
                            editing = false
                            confirming = true
                        } label: {
                            Text("Save")
                                .font(.subheadline.weight(.semibold))
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(validationError != nil)
                        .accessibilityIdentifier("label-plan-collapsed-save")

                        Button("Discard", role: .destructive) {
                            editing = false
                            discard()
                        }
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("label-plan-collapsed-discard")
                    }
                }
                .padding(.top, 2)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("label-plan-collapsed-actions")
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

    private func field(
        _ title: String,
        placeholder: String,
        currencyPrefix: Bool = false,
        unitSuffix: String? = nil,
        text: Binding<String>,
        date: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.subheadline.weight(.medium))
            HStack(spacing: 6) {
                if currencyPrefix {
                    Text("$")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                TextField(placeholder, text: text)
                    .monospacedDigit()
                    .autocorrectionDisabled()
                    .focused($editing)
                    #if os(iOS)
                    .keyboardType(date ? .numbersAndPunctuation : .decimalPad)
                    #endif
                    .accessibilityLabel(title)
                if let unitSuffix {
                    Text(unitSuffix)
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(Color.pageBackground, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.barTrack.opacity(0.65), lineWidth: 1))
        }
    }
}

struct LabelCatchList: View {
    let row: LabelReviewProgress.Summary
    var displayName: String? = nil
    @ObservedObject var model: LabelProgressModel
    @State private var confirming: LabelCatch?
    @Environment(\.scenePhase) private var phase

    var body: some View {
        let pending = (row.catches ?? []).filter { $0.reviewHeading != nil }
        let resolvedName = displayName ?? LabelProgressPanel.displayHelperName(row.label)
        if !pending.isEmpty {
            DisclosureGroup("Notes to review (\(pending.count))") {
                ForEach(Array(pending.enumerated()), id: \.offset) { _, item in
                    VStack(alignment: .leading, spacing: 8) {
                        if let heading = item.reviewHeading {
                            Text(heading).font(.caption.weight(.medium))
                        }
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
            } message: { _ in Text("This adds a bonus for \(resolvedName) today, outside the daily limit.") }
            .onChange(of: phase) { _, next in if next != .active { confirming = nil } }
        }
    }
}
