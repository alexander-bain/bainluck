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
    @Published private var edit: LabelTermsRequest?
    @Published private var sharedEdit: LabelPlanRequest?
    private let saveShared: (LabelPlanRequest) async throws -> LabelTermsResponse
    private let confirmCatch: (LabelCatchRequest) async throws -> LabelTermsResponse
    private var request = 0
    private let owner: Bool
    private let session = DailyLabelingStore14562.shared.sessionGeneration
    private var activeSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    private let saveDraft: (LabelTermsRequest) async throws -> LabelTermsResponse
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
        saveDraft: @escaping (LabelTermsRequest) async throws -> LabelTermsResponse = {
            try await APIClient.shared.saveLabelTermsDraft($0)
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
        self.saveDraft = saveDraft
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
            if editor != nil { edit = nil }
            if let edit, helpers.filter({ $0.termsEditor?.revision == edit.revision }).count != 1 {
                self.edit = nil
                message = "The settings changed or are unavailable. Your edits were not saved."
            }
        } catch {
            guard activeSession, current == request else { return }
            data = nil
            message = "Progress is unavailable. Your answers can still be saved."
        }
    }

    func terms(for row: Receipt) -> LabelTermsOffer? {
        guard activeSession, owner, data?.planEditor == nil, let offer = row.termsEditor, let revision = offer.revision,
              let helpers = data?.helpers, helpers.contains(row),
              helpers.filter({ $0.termsEditor?.revision == revision }).count == 1 else { return nil }
        return offer
    }

    var hasEdits: Bool { activeSession && (edit != nil || sharedEdit != nil) }

    func edits(for row: Receipt) -> LabelTermsValues? {
        guard let edit, terms(for: row)?.revision == edit.revision else { return nil }
        return edit.values
    }

    func canEdit(_ row: Receipt) -> Bool {
        guard !loading, !recording, let offer = terms(for: row) else { return false }
        return edit == nil || edit?.revision == offer.revision
    }

    func updateTerms(_ values: LabelTermsValues, for row: Receipt) {
        guard canEdit(row), let offer = row.termsEditor, let revision = offer.revision else { return }
        edit = values == (offer.values ?? LabelTermsValues()) ? nil : .init(revision: revision, values: values)
    }

    func discardEdits() {
        edit = nil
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

    func saveTerms(_ values: LabelTermsValues, for row: Receipt) async {
        guard canEdit(row), edit == nil || edit?.values == values,
              let offer = row.termsEditor, let revision = offer.revision,
              values.validationMessage == nil, values != offer.values else { return }
        recording = true
        message = nil
        let notice: String
        do {
            let result = try await saveDraft(.init(revision: revision, values: values))
            if result.status == "ok" { discardEdits() }
            notice = result.status == "ok" ? "Draft saved. Earnings are unchanged." :
                "Could not confirm the draft. Review the latest settings."
        } catch APIError.httpError(statusCode: 409, _) {
            discardEdits()
            notice = "These settings changed. Review the latest draft before editing."
        } catch {
            notice = "Could not confirm the draft. Review the latest settings."
        }
        // A lost response may follow a successful update. Read the current revision before another save.
        data = nil
        recording = false
        guard activeSession else { return }
        await refresh()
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
    let owner: Bool
    let savedAnswers: UInt64
    private let local: Bool
    private let answerDetail: LabelEarningDetail?
    @State private var displayedAt: UInt64?
    @Binding var expanded: Bool
    @Environment(\.scenePhase) private var phase
    @StateObject private var model: LabelProgressModel
    @State private var trackedPresentation = false

    static func trackAppearance(local: Bool, tracked: inout Bool) {
        guard !local, !tracked else { return }
        tracked = true
        AnalyticsService.trackScreen(name: "labeling_progress", type: "labeling")
    }

    init(owner: Bool, savedAnswers: UInt64, answerDetail: LabelEarningDetail? = nil, expanded: Binding<Bool>) {
        self.answerDetail = answerDetail
        self.owner = owner
        self.local = false
        self.savedAnswers = savedAnswers
        _expanded = expanded
        _model = StateObject(wrappedValue: LabelProgressModel(owner: owner))
    }

    init(localRead: @escaping () async throws -> LabelReviewProgress, expanded: Binding<Bool>) {
        owner = false
        local = true
        answerDetail = nil
        savedAnswers = 0
        _expanded = expanded
        _model = StateObject(wrappedValue: LabelProgressModel(localRead: localRead))
    }

    var body: some View {
        Button {
            expanded = true
        } label: {
            if !local && !owner {
                LabelEarningStrip(detail: displayedAt == savedAnswers
                    ? (model.data?.personal.earningDetail ?? answerDetail)
                    : (answerDetail ?? model.data?.personal.earningDetail),
                    legacy: model.data?.personal.earnings, loading: model.loading || displayedAt == nil)
                    .padding(.horizontal, 16).padding(.vertical, 8)
                    .background(Color.cardBackground)
                    .overlay { if phase != .active { Color.cardBackground } }
            } else {
                progressRow
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("label-progress")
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
    }

    private var progressRow: some View {
        HStack(spacing: 12) {
            Image(systemName: "chart.bar.xaxis")
                .foregroundStyle(Color.accentColor)
                .imageScale(.large)
            VStack(alignment: .leading, spacing: 3) {
                Text(local ? "View local progress" : "Your progress and helper earnings")
                    .font(.subheadline.weight(.semibold))
                if local {
                    Text("Practice only · No pay")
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
        let accuracy = review.facts.ratio.map { "\($0) fact checks right" } ?? "No assigned checks scored yet"
        return review.pending > 0 ? "\(accuracy) · \(review.pending) pending" : accuracy
    }
}

private struct LabelProgressDetails: View {
    typealias Summary = LabelReviewProgress.Summary
    let owner: Bool
    let local: Bool
    @ObservedObject var model: LabelProgressModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var confirming: Summary?

    var body: some View {
        NavigationStack {
            List {
                if local {
                    Text("Local practice only. Totals cover all tasks in this inbox. Times are Pacific.")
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
                        ForEach(Array(data.helpers.enumerated()), id: \.offset) { _, row in
                            helper(row)
                        }
                    }
                    if !local, let detail = data.personal.earningDetail {
                        Section("Your earnings") {
                            LabelEarningsBreakdown(detail: detail)
                            if let earnings = data.personal.earnings { amounts(earnings, detailed: true) }
                        }
                    }
                    scoreSection(data.personal)
                    effectsSection(data.personal)
                    if let counts = model.trialCounts {
                        Section("Offline ranking or layout tests") {
                            LabeledContent("Kept for further review", value: counts.kept.formatted())
                            LabeledContent("Discarded after testing", value: counts.discarded.formatted())
                            LabeledContent("Still gathering votes", value: counts.waiting.formatted())
                            LabeledContent("Excluded for overlapping examples", value: counts.excluded.formatted())
                        }
                    }
                    if local {
                        Section("Practice") { Text("Practice answers don’t earn pay.") }
                    } else if data.personal.earningDetail == nil, !owner {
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
            .navigationTitle(local ? "Local progress" : "Your progress")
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
            ), presenting: confirming) { row in
                Button("Record as paid") { Task { await model.recordPaid(row) } }
                    .disabled(!model.canRecord(row))
                Button("Cancel", role: .cancel) {}
            } message: { row in
                if let due = row.payable {
                    Text("Confirm that you already paid \(row.label) \(due.amountText) outside the app. Today’s estimate stays open. No money moves.")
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
                    Text("Completed sets of fact checks")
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
            Text(local ? "Inbox checks" : "Checks in assigned reviews")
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
            LabeledContent("Answers awaiting review", value: row.pending.formatted())
            LabeledContent("Answers held out of training", value: row.held.formatted())
        }
    }

    @ViewBuilder
    private func effectsSection(_ row: Summary) -> some View {
        Section("How your assigned reviews helped") { effects(row) }
    }

    @ViewBuilder
    private func effects(_ row: Summary) -> some View {
        if row.effects.isEmpty {
            Text("No updates on assigned reviews yet.").foregroundStyle(DS.textSecondaryReadable)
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
    private func helper(_ row: Summary) -> some View {
        let changed = model.edits(for: row) != nil
        Section(row.label) {
            if let detail = row.earningDetail {
                LabelEarningsBreakdown(detail: detail)
            }
            if let due = row.payable, row.settlementId != nil, due.cents > 0 {
                Button("Record payment of \(due.amountText)") { confirming = row }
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
            LabelCatchList(row: row, model: model)
            if let earnings = row.earnings {
                if row.earningDetail != nil {
                    DisclosureGroup("Earnings history") { amounts(earnings, detailed: true) }
                } else {
                    amounts(earnings)
                }
            } else if row.earningDetail == nil {
                Text("Earnings are unavailable.")
            }
            if owner, !local, let offer = model.terms(for: row), let revision = offer.revision {
                LabelTermsForm(draft: Binding(
                    get: { model.edits(for: row) ?? offer.values ?? LabelTermsValues() },
                    set: { model.updateTerms($0, for: row) }
                ), changed: changed, discard: model.discardEdits) {
                    Task {
                        if let values = model.edits(for: row) { await model.saveTerms(values, for: row) }
                    }
                }
                .id(revision)
                .disabled(!model.canEdit(row))
            }
            DisclosureGroup("Checks in assigned reviews") { scores(row) }
            DisclosureGroup("How these assigned reviews helped") { effects(row) }
        }
    }
}

/// The form belongs to one helper and one revision. It never edits a balance.
private struct LabelTermsForm: View {
    @Binding var draft: LabelTermsValues
    let changed: Bool
    let discard: () -> Void
    let save: () -> Void
    @State private var expanded = false
    @FocusState private var editing: Bool

    var body: some View {
        DisclosureGroup("Private pay settings", isExpanded: $expanded) {
            Text("Draft only. Saving these settings won’t change earnings or record a payment.")
                .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
            field("Rate per label (USD)", text: $draft.rate)
            field("Daily cap (USD)", text: $draft.dailyCap)
            field("Minimum multiplier", text: $draft.minimumMultiplier)
            field("Maximum multiplier", text: $draft.maximumMultiplier)
            field("Catch bonus (USD)", text: $draft.catchBonus)
            if draft.complete, let warning = draft.validationMessage {
                Text(warning).font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
            }
            Button("Save draft") {
                editing = false
                save()
            }
            .disabled(draft.validationMessage != nil || !changed)
            if changed {
                Button("Discard changes", role: .destructive) {
                    editing = false
                    discard()
                }
            }
        }
        .privacySensitive()
        .onChange(of: expanded) { _, open in
            if !open { editing = false }
        }
    }

    private func field(_ title: String, text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.subheadline.weight(.medium))
            TextField(title, text: text)
                .textFieldStyle(.roundedBorder)
                .autocorrectionDisabled()
                .focused($editing)
                #if os(iOS)
                .keyboardType(.decimalPad)
                #endif
                .accessibilityLabel(title)
        }
    }
}
