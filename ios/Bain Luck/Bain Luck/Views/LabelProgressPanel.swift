import Combine
import SwiftUI

/// View-scoped, with no on-device storage. The enclosing session is keyed by account and role.
@MainActor
final class LabelProgressModel: ObservableObject {
    typealias Receipt = LabelReviewProgress.Summary

    @Published private(set) var data: LabelReviewProgress?
    @Published private(set) var loading = false
    @Published private(set) var recording = false
    @Published private(set) var message: String?
    // Only changed values live here, never in a list row or on disk.
    @Published private var sharedEdit: LabelPlanRequest?
    private let saveShared: (LabelPlanRequest) async throws -> LabelTermsResponse
    private let confirmCatch: (LabelCatchRequest) async throws -> LabelTermsResponse
    private var request = 0
    private let owner: Bool
    private let session = DailyLabelingStore14562.shared.sessionGeneration
    private var activeSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    private let read: () async throws -> LabelReviewProgress
    private let record: (LabelSettlementRequest) async throws -> LabelSettlementResponse

    init(
        owner: Bool,
        read: @escaping () async throws -> LabelReviewProgress = {
            try await APIClient.shared.fetchLabelReviewProgress()
        },
        record: @escaping (LabelSettlementRequest) async throws -> LabelSettlementResponse = {
            try await APIClient.shared.recordLabelBalancePaid($0)
        },
        saveShared: @escaping (LabelPlanRequest) async throws -> LabelTermsResponse = {
            try await APIClient.shared.saveLabelPlan($0)
        },
        confirmCatch: @escaping (LabelCatchRequest) async throws -> LabelTermsResponse = {
            try await APIClient.shared.confirmLabelCatch($0)
        }
    ) {
        self.owner = owner
        self.read = read
        self.record = record
        self.saveShared = saveShared
        self.confirmCatch = confirmCatch
    }

    convenience init(localRead: @escaping () async throws -> LabelReviewProgress) {
        self.init(owner: false, read: { try await localRead().personalOnly }, record: { _ in
            throw URLError(.unsupportedURL)
        })
    }

    func dismissLocalProgress() {
        guard !owner else { return }
        request &+= 1
        loading = false
        message = nil
        data = nil
    }

    func refresh() async {
        guard activeSession, !recording else { return }
        request &+= 1
        let current = request
        loading = true
        message = nil
        defer { if request == current { loading = false } }
        do {
            let response = try await read()
            guard activeSession, current == request else { return }
            let helpers = owner ? response.helpers : []
            guard response.personal.isValid, helpers.allSatisfy(\.isValid) else {
                throw URLError(.cannotParseResponse)
            }
            let editor = owner ? response.planEditor : nil
            data = LabelReviewProgress(personal: response.personalOnly.personal, helpers: helpers, planEditor: editor)
            if let sharedEdit, sharedEdit.revision != editor?.revision {
                self.sharedEdit = nil
                message = "The settings changed. Your edits were not saved."
            }
        } catch {
            guard activeSession, current == request else { return }
            data = nil
            message = "Progress is unavailable. Your answers can still be saved."
        }
    }

    var hasEdits: Bool { activeSession && sharedEdit != nil }

    func discardEdits() {
        sharedEdit = nil
    }

    var trialCounts: LabelReviewProgress.TrialCounts.Values? {
        owner ? data?.personal.trialCounts?.values : nil
    }

    var sharedPlan: LabelPlanOffer? { activeSession && owner ? data?.planEditor : nil }

    func values(for offer: LabelPlanOffer) -> LabelPlan {
        guard sharedPlan == offer else { return LabelPlan() }
        return sharedEdit?.values ?? offer.values ?? LabelPlan()
    }

    func editPlan(_ next: LabelPlan, for offer: LabelPlanOffer) {
        guard !loading, !recording, sharedPlan == offer else { return }
        sharedEdit = next == (offer.values ?? LabelPlan()) ? nil : .init(revision: offer.revision, values: next)
    }

    func savePlan(_ offer: LabelPlanOffer) async {
        guard !loading, !recording, sharedPlan == offer, let change = sharedEdit,
              change.revision == offer.revision, change.values.validationMessage(for: offer.kinds) == nil else { return }
        await submitUpdate(success: "Settings saved for everyone. Earlier answers keep their rates.",
                           conflict: "Settings changed. Review the latest settings before editing again.",
                           savingPlan: true) {
            try await self.saveShared(change)
        }
    }

    func canConfirm(_ item: LabelCatch, for row: Receipt) -> Bool {
        guard activeSession, owner, !loading, !recording, !hasEdits, item.valid,
              let helpers = data?.helpers, helpers.contains(row), row.catches?.contains(item) == true else { return false }
        return helpers.flatMap { $0.catches ?? [] }.filter { $0.receipt == item.receipt }.count == 1
    }

    func markCatch(_ item: LabelCatch, for row: Receipt) async {
        guard canConfirm(item, for: row) else { return }
        await submitUpdate(success: "Good catch recorded. The bonus counts today, outside the daily limit.",
                           conflict: "This note changed or was already reviewed. Check the updated list.") {
            try await self.confirmCatch(.init(receipt: item.receipt))
        }
    }

    private func submitUpdate(success: String, conflict: String, savingPlan: Bool = false,
                              send: () async throws -> LabelTermsResponse) async {
        recording = true
        message = nil
        var notice = "Could not confirm the change. Check the latest details before trying again."
        do {
            let response = try await send()
            if response.status == "ok" {
                if savingPlan { discardEdits() }
                notice = success
            }
        } catch APIError.httpError(statusCode: 409, _) {
            if savingPlan { discardEdits() }
            notice = conflict
        } catch APIError.httpError(statusCode: 422, _) {
            notice = "The settings were not saved. Check all fields and the start day."
        } catch {
            // A lost reply may follow a successful write. Refresh without replaying it.
        }
        recording = false
        guard activeSession else { return }
        await refresh()
        guard activeSession else { return }
        message = [notice, message].compactMap { $0 }.joined(separator: " ")
    }

    func canRecord(_ row: Receipt) -> Bool {
        guard activeSession, owner, !loading, !recording, !hasEdits,
              let id = row.settlementId, !id.isEmpty, row.earningDetail == nil || LabelPlanOffer.validToken(id),
              let helpers = data?.helpers,
              let due = row.payable, due.cents > 0, helpers.contains(row) else { return false }
        return helpers.filter { $0.settlementId == id }.count == 1
    }

    func recordPaid(_ row: Receipt) async {
        guard canRecord(row), let id = row.settlementId else { return }
        recording = true
        message = nil
        // Never calculate a new balance here or retry a write whose response was lost.
        let notice: String
        do {
            let response = try await record(LabelSettlementRequest(settlementId: id))
            notice = response.status == "ok" ? "Payment recorded. No money moved." :
                "Could not confirm the record. Check the updated balance."
        } catch APIError.httpError(statusCode: 409, _) {
            notice = "The balance changed. Review the new amount before confirming."
        } catch {
            notice = "Could not confirm the record. Check the updated balance."
        }
        data = nil
        recording = false
        guard activeSession else { return }
        await refresh()
        message = [notice, message].compactMap { $0 }.joined(separator: " ")
    }
}

struct LabelProgressPanel: View {
    static let practiceNotice = "Practice on this device is unpaid. Your answers stay here."

    let owner: Bool
    let savedAnswers: UInt64
    private let local: Bool
    private let compact: Bool
    private let answerDetail: LabelEarningDetail?
    @State private var displayedAt: UInt64?
    @Binding var expanded: Bool
    @Environment(\.scenePhase) private var phase
    @StateObject private var model: LabelProgressModel
    @State private var trackedPresentation = false
    @State private var tasteArenaOpen = false

    static func trackAppearance(local: Bool, tracked: inout Bool) {
        guard !local, !tracked else { return }
        tracked = true
        AnalyticsService.trackScreen(name: "labeling_progress", type: "labeling")
    }

    init(owner: Bool, savedAnswers: UInt64, answerDetail: LabelEarningDetail? = nil, compact: Bool = false, expanded: Binding<Bool>) {
        self.compact = compact
        self.answerDetail = answerDetail
        self.owner = owner
        self.local = false
        self.savedAnswers = savedAnswers
        _expanded = expanded
        _model = StateObject(wrappedValue: LabelProgressModel(owner: owner))
    }

    init(localRead: @escaping () async throws -> LabelReviewProgress, expanded: Binding<Bool>) {
        owner = false
        compact = false
        local = true
        answerDetail = nil
        savedAnswers = 0
        _expanded = expanded
        _model = StateObject(wrappedValue: LabelProgressModel(localRead: localRead))
    }

    var body: some View {
        VStack(spacing: 8) {
            tasteArenaEntryButton
            Button {
                expanded = true
            } label: {
            if !local && !owner {
                LabelEarningStrip(detail: displayedAt == savedAnswers
                    ? (model.data?.personal.earningDetail ?? answerDetail)
                    : (answerDetail ?? model.data?.personal.earningDetail),
                    legacy: model.data?.personal.earnings, loading: model.loading || displayedAt == nil, compact: compact)
                    .padding(.horizontal, 16).padding(.vertical, compact ? 2 : 8)
                    .frame(minHeight: 44)
                    .background(Color.cardBackground)
                    .overlay { if phase != .active { Color.cardBackground } }
            } else {
                progressRow
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("label-progress")
        }
        .task(id: savedAnswers) {
            guard !local else { return }
            await model.refresh()
            if !Task.isCancelled { displayedAt = savedAnswers }
        }
        .onChange(of: phase) { _, next in
            if next == .active && (!local || expanded) { Task { await model.refresh() } }
        }
        .sheet(isPresented: $expanded, onDismiss: {
            trackedPresentation = false
            model.discardEdits()
            if local { model.dismissLocalProgress() }
        }) {
            LabelProgressDetails(owner: owner, local: local, model: model)
                .onAppear { Self.trackAppearance(local: local, tracked: &trackedPresentation) }
        }
        .sheet(isPresented: $tasteArenaOpen) {
            TasteArenaView()
        }
    }

    @ViewBuilder
    private var tasteArenaEntryButton: some View {
        if !local {
            Button {
                tasteArenaOpen = true
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "sparkles")
                        .foregroundStyle(DS.emerald)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Play Taste Arena")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                        Text("Play & judge duels with Clover")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    Spacer(minLength: 4)
                    Image(systemName: "chevron.right")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .padding(12)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.emerald.opacity(0.45), lineWidth: 1))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("play-taste-arena")
        }
    }

    private var progressRow: some View {
        HStack(spacing: 12) {
            Image(systemName: "chart.bar.xaxis")
                .foregroundStyle(Color.accentColor)
                .imageScale(.large)
            VStack(alignment: .leading, spacing: 3) {
                Text(local ? "View practice progress" : "Your progress and helper earnings")
                    .font(.subheadline.weight(.semibold))
                if local {
                    Text(Self.practiceNotice)
                        .fixedSize(horizontal: false, vertical: true)
                        .font(.caption).foregroundStyle(DS.textSecondaryReadable)
                } else if let progress = model.data?.personal {
                    Text(Self.summary(progress))
                        .font(.caption)
                        .monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                        .foregroundStyle(DS.textSecondaryReadable)
                } else {
                    Text(model.message == nil ? "Accuracy, impact and earnings" : "Tap to retry")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }
            Spacer(minLength: 4)
            Image(systemName: "chevron.right")
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textSecondaryReadable)
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Color.barTrack.opacity(0.45)))
    }

    static func summary(_ review: LabelReviewProgress.Summary) -> String {
        let accuracy = review.facts.ratio.map { "\($0) fact checks right" } ?? "No checks yet"
        return review.pending > 0 ? "\(accuracy) · \(review.pending) pending" : accuracy
    }

    /// Strips internal numeric user IDs from helper labels (`"<Display Name> · <id>"` -> `"<Display Name>"`,
    /// `"Reviewer <id>"` -> `"Helper"`, blank -> `"Helper"`) while keeping display numbers that aren't trailing ID suffixes.
    static func displayHelperName(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if let range = trimmed.range(of: #"\s*·\s*[0-9]+$"#, options: .regularExpression) {
            let stripped = String(trimmed[..<range.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            return stripped.isEmpty ? "Helper" : stripped
        }
        if trimmed.range(of: #"^Reviewer\s+[0-9]+$"#, options: .regularExpression) != nil {
            return "Helper"
        }
        if trimmed.isEmpty || trimmed == "·" {
            return "Helper"
        }
        return trimmed
    }

    /// Produces stable, strictly distinct, privacy-safe display names for a helper list
    /// without exposing raw internal numeric user IDs. Unique names stay clean; colliding or
    /// blank names receive deterministic ordinal suffixes (`"Maya Lin (1)"`, `"Helper 1"`, etc.).
    static func displayHelperNames(for helpers: [LabelReviewProgress.Summary]) -> [String] {
        let baseNames = helpers.map { displayHelperName($0.label) }
        var counts: [String: Int] = [:]
        for name in baseNames {
            counts[name, default: 0] += 1
        }
        var nextOrdinal: [String: Int] = [:]
        var used = Set<String>()
        return baseNames.map { name in
            if (counts[name] ?? 1) == 1 && !used.contains(name) {
                used.insert(name)
                return name
            }
            var idx = nextOrdinal[name] ?? 1
            while true {
                let candidate = name == "Helper" ? "Helper \(idx)" : "\(name) (\(idx))"
                idx += 1
                if !used.contains(candidate) {
                    nextOrdinal[name] = idx
                    used.insert(candidate)
                    return candidate
                }
            }
        }
    }

    static func navigationTitle(owner: Bool, local: Bool) -> String {
        if local { return "Practice progress" }
        return owner ? "Helper progress" : "Your progress"
    }
}

struct LabelProgressDetails: View {
    typealias Summary = LabelReviewProgress.Summary
    let owner: Bool
    let local: Bool
    @ObservedObject var model: LabelProgressModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    private struct ConfirmingPayment {
        let row: Summary
        let displayName: String
    }

    @State private var confirming: ConfirmingPayment?

    var body: some View {
        NavigationStack {
            List {
                if local {
                    Text(LabelProgressPanel.practiceNotice)
                        .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
                }
                if let message = model.message {
                    Section {
                        Text(message).font(.subheadline)
                        if model.data == nil && model.hasEdits {
                            Text("Refresh to resume your edits or discard them to close.")
                            Button("Discard changes", role: .destructive) { model.discardEdits() }
                        }
                        Button("Refresh progress") { Task { await model.refresh() } }
                            .disabled(model.loading || model.recording)
                    }
                }
                if let data = model.data {
                    if owner, !local {
                        let ratesMissing = model.sharedPlan != nil && model.sharedPlan?.values == nil
                        let allHelperEarningsMissing = !data.helpers.isEmpty
                            && data.helpers.allSatisfy { $0.earningDetail == nil && $0.earnings == nil }
                        let showUnconfiguredBanner = ratesMissing || allHelperEarningsMissing
                        if showUnconfiguredBanner {
                            Section {
                                Label {
                                    Text(ratesMissing
                                         ? "Set rates below to start tracking helper earnings."
                                         : "Earnings are unavailable right now.")
                                        .font(.subheadline.weight(.medium))
                                        .foregroundStyle(DS.textPrimary)
                                } icon: {
                                    Image(systemName: "info.circle.fill")
                                        .foregroundStyle(DS.amber)
                                }
                                .accessibilityIdentifier("label-rates-unconfigured-banner")
                            }
                        }
                        if let offer = model.sharedPlan {
                            Section("Shared settings") {
                                LabelPlanForm(values: Binding(
                                    get: { model.values(for: offer) },
                                    set: { model.editPlan($0, for: offer) }
                                ), kinds: offer.kinds, configured: offer.values != nil,
                                   changed: model.hasEdits, discard: model.discardEdits) {
                                    Task { await model.savePlan(offer) }
                                }
                                .id(offer.revision)
                                .disabled(model.loading || model.recording)
                            }
                        }
                        let helperNames = LabelProgressPanel.displayHelperNames(for: data.helpers)
                        ForEach(Array(zip(data.helpers, helperNames).enumerated()), id: \.offset) { _, pair in
                            helper(pair.0, displayName: pair.1, ratesUnconfigured: showUnconfiguredBanner)
                        }
                    }
                    if !local, !owner, let detail = data.personal.earningDetail {
                        Section("Your earnings") {
                            LabelEarningsBreakdown(detail: detail)
                            if let earnings = data.personal.earnings { amounts(earnings, detailed: true) }
                        }
                    }
                    scoreSection(data.personal)
                    effectsSection(data.personal)
                    if let counts = model.trialCounts {
                        Section("Tests of card order and layout") {
                            LabeledContent("Worth another look", value: counts.kept.formatted())
                            LabeledContent("Ruled out by the test", value: counts.discarded.formatted())
                            LabeledContent("Need more votes", value: counts.waiting.formatted())
                            LabeledContent("Skipped because examples repeated", value: counts.excluded.formatted())
                        }
                    }
                    if !local, data.personal.earningDetail == nil, !owner {
                        Section("Your earnings") {
                            if let earnings = data.personal.earnings {
                                amounts(earnings)
                            } else {
                                Text("Earnings are unavailable.").foregroundStyle(DS.textSecondaryReadable)
                            }
                        }
                    }
                } else if model.loading {
                    ProgressView("Refreshing progress")
                }
            }
            #if os(iOS)
            .scrollDismissesKeyboard(.immediately)
            #endif
            .navigationTitle(LabelProgressPanel.navigationTitle(owner: owner, local: local))
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }.disabled(model.recording || model.hasEdits)
                }
                #if os(iOS)
                if owner, !local {
                    ToolbarItemGroup(placement: .keyboard) {
                        Spacer()
                        Button("Done") {
                            UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
                        }
                        .fontWeight(.semibold)
                        .accessibilityIdentifier("label-terms-keyboard-done")
                    }
                }
                #endif
            }
            .refreshable { await model.refresh() }
            .task { if !model.loading { await model.refresh() } }
            .alert("Record this payment?", isPresented: Binding(
                get: { confirming != nil }, set: { if !$0 { confirming = nil } }
            ), presenting: confirming) { item in
                Button("Record as paid") { Task { await model.recordPaid(item.row) } }
                    .disabled(!model.canRecord(item.row))
                Button("Cancel", role: .cancel) {}
            } message: { item in
                if let due = item.row.payable {
                    Text("Confirm that you already paid \(item.displayName) \(due.amountText) outside the app. Today’s estimate stays open. No money moves.")
                }
            }
        }
        .privacySensitive()
        .interactiveDismissDisabled(model.recording || model.hasEdits)
        .onChange(of: phase) { _, state in if state != .active { confirming = nil } }
        .overlay { if phase != .active { Color.pageBackground.ignoresSafeArea() } }
    }

    @ViewBuilder
    private func scoreSection(_ row: Summary) -> some View {
        Section {
            scores(row)
            if let comparison = row.factComparison {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Your last two sets of 10 checks")
                        .font(.caption).foregroundStyle(DS.textSecondaryReadable)
                    Text(comparison).font(.subheadline).monospacedDigit()
                        .fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityElement(children: .combine)
            }
            if row.facts.misses != nil {
                Text("Check the names, dates and numbers. If you can’t tell, skip the card.")
                    .font(.subheadline)
            }
        } header: {
            Text(local ? "Inbox checks" : "How many you got right")
        } footer: {
            Text("Only facts have a right answer. Giving the same answer twice does not change what you earn.")
        }
    }

    @ViewBuilder
    private func scores(_ row: Summary) -> some View {
        LabeledContent("Facts correct", value: row.facts.score ?? "Waiting for checks")
        if let misses = row.facts.misses {
            Text(misses).font(.caption.weight(.medium)).foregroundStyle(DS.textSecondaryReadable)
        }
        LabeledContent("Same answer when asked twice", value: row.consistency.score ?? "No repeats yet")
        if owner {
            if row.pending > 0 { LabeledContent("Waiting for a second look", value: row.pending.formatted()) }
            if row.held > 0 { LabeledContent("Answers set aside for testing", value: row.held.formatted()) }
        }
    }

    @ViewBuilder
    private func effectsSection(_ row: Summary) -> some View {
        Section("What happened after you answered") { effects(row) }
    }

    @ViewBuilder
    private func effects(_ row: Summary) -> some View {
        if row.effects.isEmpty {
            Text("No changes to show yet.").foregroundStyle(DS.textSecondaryReadable)
        }
        if owner, let status = row.reviewLine {
            Text(status).font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
        }
        ForEach(Array((row.verified + row.proposed).enumerated()), id: \.offset) { _, effect in
            let confirmed = effect.stage == "verified"
            VStack(alignment: .leading, spacing: 5) {
                Label(confirmed ? "Tested" : "Suggested",
                      systemImage: confirmed ? "checkmark.seal.fill" : "clock")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(confirmed ? Color.accentColor : DS.textSecondaryReadable)
                Text(effect.text).font(.subheadline)
            }
            .accessibilityElement(children: .combine)
        }
    }

    @ViewBuilder
    private func amounts(_ earnings: LabelReviewProgress.Earnings, detailed: Bool = false) -> some View {
        if !detailed {
            VStack(alignment: .leading, spacing: 4) {
                Text("Unpaid balance")
                    .font(.subheadline)
                Text(earnings.unpaid.amountText)
                    .font(.title.bold()).monospacedDigit()
            }
            .padding(.vertical, 4)
            .accessibilityElement(children: .combine)
        }
        LabeledContent("Last payment", value: earnings.paidDate)
        if !detailed && earnings.hasRecordedPayment {
            amountRow("Since last payment", earnings.sincePayment)
        }
        amountRow("Today", earnings.today)
        amountRow("This week", earnings.week)
        amountRow("All time", earnings.allTime)
        if !earnings.byKind.isEmpty {
            DisclosureGroup("By task") {
                ForEach(Array(earnings.byKind.enumerated()), id: \.offset) { _, kind in
                    VStack(alignment: .leading, spacing: 4) {
                        amountRow(kind.kind, kind.amount)
                        Text(detailed ? "\(kind.count) answers" : "\(kind.useful) of \(kind.count) used")
                            .font(.caption).foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }
        }
    }

    private func amountRow(_ title: String, _ amount: LabelReviewProgress.Amount) -> some View {
        LabeledContent(title) {
            Text(amount.amountText).fontWeight(.semibold).monospacedDigit()
        }
    }

    @ViewBuilder
    private func helperStatsRow(_ row: Summary) -> some View {
        let totalFromKinds = row.earnings?.byKind.reduce(0) { $0 + $1.count } ?? 0
        let answeredCount = row.earningDetail?.counted ?? (totalFromKinds > 0 ? totalFromKinds : nil)
        let checksText = row.facts.score ?? "No checks yet"
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("Checks right")
                        .font(.caption2)
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text(checksText)
                        .font(.subheadline.weight(.semibold))
                        .monospacedDigit()
                }
                if let answeredCount {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Counted")
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(answeredCount.formatted())
                            .font(.subheadline.weight(.semibold))
                            .monospacedDigit()
                    }
                }
                if row.pending > 0 {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Pending")
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(row.pending.formatted())
                            .font(.subheadline.weight(.semibold))
                            .monospacedDigit()
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 2)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func helper(_ row: Summary, displayName: String, ratesUnconfigured: Bool) -> some View {
        Section(displayName) {
            helperStatsRow(row)
            if let detail = row.earningDetail {
                LabelEarningsBreakdown(detail: detail)
            }
            if let due = row.payable, row.settlementId != nil, due.cents > 0 {
                Button("Record payment of \(due.amountText)") {
                    confirming = ConfirmingPayment(row: row, displayName: displayName)
                }
                    .disabled(!model.canRecord(row))
                    .accessibilityIdentifier("label-record-payment")
                Text(model.hasEdits ? "Save or discard settings first." :
                     "Only record a payment you already made. No money moves here.")
                    .font(.footnote).foregroundStyle(DS.textSecondaryReadable)
            }
            if let hourly = row.hourly, !hourly.isEmpty {
                DisclosureGroup("Earnings per hour by card") {
                    ForEach(Array(hourly.enumerated()), id: \.offset) { _, entry in
                        if LabelDisplay.hasText(entry.kind) {
                            LabeledContent(entry.kind, value: entry.perHour.flatMap { $0.isValid ? $0.amountText : nil } ?? "No timed answers")
                        }
                    }
                }
            }
            LabelCatchList(row: row, displayName: displayName, model: model)
            if let earnings = row.earnings {
                if row.earningDetail != nil {
                    DisclosureGroup("Earnings history") { amounts(earnings, detailed: true) }
                } else {
                    amounts(earnings)
                }
            } else if row.earningDetail == nil && !ratesUnconfigured {
                Text("Earnings not available yet.")
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            DisclosureGroup("How many you got right") { scores(row) }
            DisclosureGroup("What happened after these answers") { effects(row) }
        }
    }
}
