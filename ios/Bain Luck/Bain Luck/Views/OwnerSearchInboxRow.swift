import Combine
import SwiftUI

struct LabelSetRow: View {
    let title: String
    let purpose: String?
    let count: String
    let selected: Bool

    var purposeLine: String {
        guard let purpose, LabelDisplay.hasText(purpose) else { return "No purpose listed for this set yet." }
        return purpose
    }

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                ViewThatFits(in: .horizontal) {
                    HStack {
                        Text(title).font(.subheadline.bold()).fixedSize()
                        Spacer(minLength: 6)
                        Text(count).font(.caption.bold()).fixedSize()
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(title).font(.subheadline.bold())
                        Text(count).font(.caption.bold())
                    }
                }
                Text(purposeLine).font(.caption).foregroundStyle(DS.textSecondaryReadable)
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            Image(systemName: selected ? "chevron.down" : "chevron.right")
                .font(.subheadline).foregroundStyle(selected ? Color.accentColor : DS.textSecondaryReadable)
        }
        .padding(14)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(selected ? Color.accentColor : Color.barTrack.opacity(0.45)))
        .accessibilityElement(children: .combine)
    }
}

// The mark and the primary action always use the same waiting row.
@MainActor
enum LabelInboxStart {
    case batch(UnifiedBatchSummaryOption14562)
    case searches
    case discover(String)

    var id: String {
        switch self {
        case .batch(let batch): batch.id
        case .searches: "searches"
        case .discover: "discover"
        }
    }

    var title: String {
        switch self {
        case .batch(let batch): DailyLabelingView14562.formattedHeadingTitle(batch.title)
        case .searches: "Searches"
        case .discover(let title): title
        }
    }

    func open(batch: (String) -> Void, searches: () -> Void, discover: () -> Void) {
        switch self {
        case .batch(let set): batch(set.batchId)
        case .searches: searches()
        case .discover: discover()
        }
    }
}

@MainActor
struct LabelInboxOrder {
    let batches: [UnifiedBatchSummaryOption14562]
    let searchesLeft: Int?
    let searchSlot: LabelInboxSlot?
    let discoverSlot: LabelInboxSlot?

    var waiting: [UnifiedBatchSummaryOption14562] {
        batches.filter { $0.recordOnly != true && $0.remainingCount > 0 }
    }
    var finished: [UnifiedBatchSummaryOption14562] {
        batches.filter { $0.recordOnly != true && $0.remainingCount == 0 }
    }
    var recordOnly: [UnifiedBatchSummaryOption14562] { batches.filter { $0.recordOnly == true } }

    private func isOptional(_ id: String) -> Bool {
        if id == "searches" { return searchSlot?.optional == true }
        if id == "discover" { return discoverSlot?.optional == true }
        return batches.first { $0.id == id }?.optional == true
    }

    var hasOptionalClassification: Bool {
        batches.contains { $0.optional != nil } || searchSlot?.optional != nil || discoverSlot?.optional != nil
    }

    // A completed set moves immediately. Keep the relative order the server sent.
    private var searchWaiting: Bool { (searchesLeft ?? 0) > 0 }
    private var searchNeedsYou: Bool { searchWaiting && !isOptional("searches") }

    private func orderedIDs(_ sets: [UnifiedBatchSummaryOption14562], done: Bool) -> [String] {
        var ids = sets.map(\.id)
        if let slot = discoverSlot, slot.finished == done {
            let index = sets.firstIndex { ($0.place ?? Int.max) > slot.place } ?? ids.count
            ids.insert(slot.id, at: index)
        }
        return ids
    }

    var waitingIDs: [String] { orderedIDs(waiting, done: false) }
    var needsYouIDs: [String] { waitingIDs.filter { !isOptional($0) } }
    var optionalIDs: [String] { waitingIDs.filter(isOptional) }
    var finishedIDs: [String] { orderedIDs(finished, done: true) }

    func precedesSearch(_ id: String) -> Bool {
        let place = id == "discover" ? discoverSlot?.place : batches.first { $0.id == id }?.place
        guard let place, let searchSlot else { return searchWaiting }
        return place < searchSlot.place
    }

    var beforeSearch: [String] {
        searchNeedsYou ? needsYouIDs.filter(precedesSearch) : needsYouIDs
    }

    var start: LabelInboxStart? {
        guard batches.contains(where: { $0.startHere == true && $0.optional != true }) ||
                (searchSlot?.startHere == true && searchSlot?.optional != true) ||
                (discoverSlot?.startHere == true && discoverSlot?.optional != true) else { return nil }
        guard let id = beforeSearch.first else { return searchNeedsYou ? .searches : nil }
        if id == "discover", let title = discoverSlot?.title { return .discover(title) }
        return waiting.first { $0.id == id }.map { .batch($0) }
    }
}

struct LabelInboxRows<SearchRow: View>: View {
    let batches: [UnifiedBatchSummaryOption14562]
    let selectedId: String?
    let searchesLeft: Int?
    var searchesHeld = 0
    var searchSlot: LabelInboxSlot? = nil
    var discoverSlot: LabelInboxSlot? = nil
    var countsReady = true
    var openDiscover: (() -> Void)? = nil
    let open: (String) -> Void
    @ViewBuilder let searches: () -> SearchRow
    @State private var optionalExpanded = false

    private var order: LabelInboxOrder {
        LabelInboxOrder(batches: batches, searchesLeft: searchesLeft, searchSlot: searchSlot,
                        discoverSlot: openDiscover == nil ? nil : discoverSlot)
    }
    var waiting: [UnifiedBatchSummaryOption14562] { order.waiting }
    var finished: [UnifiedBatchSummaryOption14562] { order.finished }
    var recordOnly: [UnifiedBatchSummaryOption14562] { order.recordOnly }
    var waitingIDs: [String] { order.waitingIDs }
    var needsYouIDs: [String] { order.needsYouIDs }
    var optionalIDs: [String] { order.optionalIDs }
    var finishedIDs: [String] { order.finishedIDs }
    var beforeSearch: [String] { order.beforeSearch }
    var startId: String? { order.start?.id }
    private var searchIsOptional: Bool { searchSlot?.optional == true }
    private var searchWaiting: Bool { (searchesLeft ?? 0) > 0 }
    private var searchNeedsYou: Bool { searchWaiting && !searchIsOptional }
    private var searchFinished: Bool { searchesLeft == 0 && !onlyHeldSearches }
    private var optionalSearchWaiting: Bool { searchWaiting && searchIsOptional }
    var hasWaiting: Bool { !needsYouIDs.isEmpty || searchNeedsYou }
    var hasOptional: Bool { !optionalIDs.isEmpty || optionalSearchWaiting }
    var showsEmptyMessage: Bool { countsReady && !hasWaiting }
    var onlyHeldSearches: Bool { searchesLeft == 0 && searchesHeld > 0 }
    private var optionalCount: Int { optionalIDs.count + (optionalSearchWaiting ? 1 : 0) }
    private var headingText: String { order.hasOptionalClassification ? "Needs you now" : "Waiting for you" }
    private var emptyMessageText: String {
        hasOptional ? "You’re caught up. Extra grading is optional." : "Nothing waiting right now."
    }
    private func precedesSearch(_ id: String) -> Bool { order.precedesSearch(id) }

    @ViewBuilder private func slotRow(_ id: String) -> some View {
        if id == "discover", let openDiscover, let title = discoverSlot?.title {
            Button(action: openDiscover) {
                VStack(alignment: .leading, spacing: 4) {
                    if startId == id { startMark }
                    LabelSetRow(title: title, purpose: "Grade the cards readers see in Discover.",
                                count: "Up to 20", selected: false)
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("label-owner-discover")
        } else if let batch = batches.first(where: { $0.id == id }) {
            row(batch)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(headingText).font(.headline).accessibilityAddTraits(.isHeader)
            if showsEmptyMessage { Text(emptyMessageText).foregroundStyle(DS.textSecondaryReadable) }
            ForEach(beforeSearch, id: \.self) { slotRow($0) }
            // Keep the Search sheet at one stable position in the view tree,
            // even as the last answer moves its row into Finished.
            if searchFinished && !searchIsOptional {
                optionalSection
                recordSection
                finishedHeading
                ForEach(finishedIDs.filter(precedesSearch), id: \.self) { slotRow($0) }
            } else if onlyHeldSearches && !searchIsOptional {
                Text("On hold").font(.headline).accessibilityAddTraits(.isHeader)
            }
            if !searchIsOptional || !searchWaiting {
                if startId == "searches" { startMark }
                searches()
            }
            if searchNeedsYou {
                ForEach(needsYouIDs.filter { !precedesSearch($0) }, id: \.self) { slotRow($0) }
            }
            if !searchFinished || searchIsOptional {
                optionalSection
                recordSection
                if !finishedIDs.isEmpty { finishedHeading }
            }
            ForEach(finishedIDs.filter { (!searchFinished || searchIsOptional) || !precedesSearch($0) }, id: \.self) { slotRow($0) }
        }
    }

    @ViewBuilder private var optionalSection: some View {
        if hasOptional {
            DisclosureGroup(isExpanded: $optionalExpanded) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(optionalIDs, id: \.self) { slotRow($0) }
                    if optionalSearchWaiting {
                        searches()
                    }
                }
                .padding(.top, 4)
            } label: {
                Text("Optional (\(optionalCount))")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            .accessibilityIdentifier("label-inbox-optional")
        }
    }

    private var startMark: some View {
        Text("Start here").font(.caption.bold()).foregroundStyle(Color.accentColor)
    }

    @ViewBuilder private var recordSection: some View {
        if !recordOnly.isEmpty {
            Text("Nothing reads these yet").font(.headline).accessibilityAddTraits(.isHeader)
                .padding(.top, 8)
            ForEach(recordOnly) { batch in row(batch) }
        }
    }

    private var finishedHeading: some View {
        Text("Finished").font(.headline).accessibilityAddTraits(.isHeader)
            .padding(.top, hasWaiting ? 8 : 0)
    }

    private func row(_ batch: UnifiedBatchSummaryOption14562) -> some View {
        let selected = batch.batchId == selectedId
        return Button { open(batch.batchId) } label: {
            VStack(alignment: .leading, spacing: 4) {
                if startId == batch.id { startMark }
                LabelSetRow(
                    title: DailyLabelingView14562.formattedHeadingTitle(batch.title),
                    purpose: LabelDisplay.useSentence(batch.usedFor, surface: batch.surface, kind: batch.questionKind),
                    count: batch.recordOnly == true ? "Open" : batch.summaryLine, selected: selected
                )
            }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

@MainActor
final class OwnerSearchReview: ObservableObject {
    @Published private(set) var batch: OwnerSearchSet?
    @Published private(set) var index = 0
    @Published private(set) var busy = false
    @Published private(set) var needsRefresh = false
    private var readable: [OwnerSearchSet.Item] = []

    private let session = DailyLabelingStore14562.shared.sessionGeneration
    private let read: () async throws -> OwnerSearchSet
    private let write: (OwnerSearchGrade) async throws -> OwnerSearchReceipt

    init(read: @escaping () async throws -> OwnerSearchSet = { try await APIClient.shared.fetchOwnerSearchSet() },
         write: @escaping (OwnerSearchGrade) async throws -> OwnerSearchReceipt = { try await APIClient.shared.gradeOwnerSearch($0) }) {
        self.read = read
        self.write = write
    }

    private var currentSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    var remaining: Int { readable.count - index }
    var held: Int { (batch?.items.count ?? 0) - readable.count }
    var inboxCount: Int? {
        guard currentSession, let batch, batch.total > 0 else { return nil }
        return remaining
    }
    var answeredAtEnd: Int? {
        guard currentSession, !needsRefresh, let batch, batch.total > 0,
              remaining == 0, batch.graded + index + held == batch.total else { return nil }
        return batch.graded + index
    }
    var countLine: String {
        if needsRefresh { return "Refresh needed" }
        if held == 0 { return remaining == 0 ? "Done" : "\(remaining) left" }
        let active = answeredAtEnd.map { "\($0) answered" } ?? "\(remaining) left"
        return "\(active) · \(held) on hold"
    }
    var current: OwnerSearchSet.Item? { currentSession && remaining > 0 ? readable[index] : nil }

    func load(owner: Bool) async {
        guard owner, currentSession, !busy else { return }
        busy = true
        defer { busy = false }
        do {
            let fresh = try await read()
            guard currentSession else { return }
            guard fresh.hasValidStructure else { throw URLError(.cannotParseResponse) }
            index = 0
            readable = fresh.items.filter(\.valid)
            batch = fresh
            needsRefresh = false
        } catch {
            if currentSession { needsRefresh = true }
        }
    }

    // Capture the key at tap time. A double tap must never answer the next search.
    func answer(_ answer: OwnerSearchGrade.Answer, key: String, cardId: String? = nil, note: String? = nil, owner: Bool) async {
        guard owner, !busy, !needsRefresh, let item = current, item.itemKey == key,
              let grade = OwnerSearchGrade(item: item, answer: answer, cardId: cardId, note: note) else { return }
        busy = true
        defer { busy = false }
        do {
            let receipt = try await write(grade)
            guard currentSession else { return }
            guard receipt.confirms(grade) else { throw URLError(.badServerResponse) }
            index += 1
        } catch {
            // A lost acknowledgement is not permission to repeat a write.
            if currentSession { needsRefresh = true }
        }
    }
}

struct OwnerSearchInboxRow: View {
    @EnvironmentObject private var auth: AuthManager
    @Environment(\.scenePhase) private var phase
    @ObservedObject var review: OwnerSearchReview
    @Binding var presented: Bool
    @Binding var showingGuide: Bool
    let openSearches: () -> Void
    let nextSet: String?
    let openNext: () -> Void
    @State private var trackedPresentation = false
    @State private var continueAfterDismiss = false

    static func trackAppearance(owner: Bool, tracked: inout Bool) {
        guard owner, !tracked else { return }
        tracked = true
        AnalyticsService.trackScreen(name: "labeling_searches", type: "labeling")
    }

    private var owner: Bool { auth.accessLevel == "owner" && auth.user?.id != nil }

    var body: some View {
        VStack(spacing: 0) {
            if owner, let set = review.batch, set.total > 0 {
                Button(action: openSearches) {
                    LabelSetRow(title: "Searches", purpose: "Choose the best first result for each search.",
                                count: review.countLine, selected: false)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("label-owner-searches")
            } else if owner, review.needsRefresh {
                Button("Reload searches") { Task { await review.load(owner: owner) } }
            }
        }
        .sheet(isPresented: $presented, onDismiss: {
            trackedPresentation = false
            if continueAfterDismiss {
                continueAfterDismiss = false
                if owner { openNext() }
            }
        }) {
            OwnerSearchSheetContent(
                review: review,
                presented: $presented,
                showingGuide: $showingGuide,
                nextSet: nextSet,
                trackedPresentation: $trackedPresentation,
                continueAfterDismiss: $continueAfterDismiss
            )
        }
    }
}

struct OwnerSearchSheetContent: View {
    @EnvironmentObject private var auth: AuthManager
    @Environment(\.scenePhase) private var phase
    @ObservedObject var review: OwnerSearchReview
    @Binding var presented: Bool
    @Binding var showingGuide: Bool
    let nextSet: String?
    @Binding var trackedPresentation: Bool
    @Binding var continueAfterDismiss: Bool

    private var owner: Bool { auth.accessLevel == "owner" && auth.user?.id != nil }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        Color.clear
                            .frame(height: 0)
                            .id("owner-searches-top")
                        if owner, phase == .active {
                            VStack(alignment: .leading, spacing: 16) {
                                if review.needsRefresh {
                                    Text("Refresh to see what’s saved.")
                                    Button("Refresh searches") { Task { await review.load(owner: owner) } }
                                } else if let item = review.current, let set = review.batch {
                                    if showingGuide {
                                        OwnerSearchGuide(total: set.total, countLine: review.countLine) {
                                            guard let account = auth.user?.id, owner else { return }
                                            set.acknowledgeGuide(for: account)
                                            showingGuide = false
                                        }
                                    } else {
                                        Button { showingGuide = true } label: {
                                            Label("How to answer", systemImage: "questionmark.circle")
                                                .frame(minHeight: 44)
                                        }
                                        OwnerSearchCard(item: item, countLine: review.countLine, day: review.batch?.displayDay) { answer, cardId, note in
                                            Task { await review.answer(answer, key: item.itemKey, cardId: cardId, note: note, owner: owner) }
                                        }
                                        .id(item.itemKey)
                                    }
                                } else if let answered = review.answeredAtEnd {
                                    OwnerSearchFinish(answered: answered, held: review.held, nextSet: nextSet) {
                                        continueAfterDismiss = nextSet != nil
                                        presented = false
                                    }
                                }
                            }
                            .disabled(review.busy)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding()
                            .privacySensitive()
                        }
                    }
                }
                .onChange(of: "\(review.index)-\(showingGuide)") { _, _ in
                    proxy.scrollTo("owner-searches-top", anchor: .top)
                }
            }
            .navigationTitle("Searches")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(review.held > 0 ? "Close" : "Done") { presented = false }.disabled(review.busy)
                }
            }
        }
        // Keep appearance tracking on the sheet root while privacy redaction stays inside the NavigationStack content.
        .onAppear { OwnerSearchInboxRow.trackAppearance(owner: owner, tracked: &trackedPresentation) }
        .interactiveDismissDisabled(review.busy)
    }
}

struct OwnerSearchGuide: View {
    let total: Int
    let countLine: String
    let start: () -> Void

    var body: some View {
        Text("Which result should come first?").font(.title2.bold())
        Text("\(total) in this set · \(countLine)")
            .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
        VStack(alignment: .leading, spacing: 16) {
            meaning("Tap a result", "Choose the one that best matches the search.")
            meaning("Nothing here fits", "You understand the search, but the right result is missing.")
            meaning("No results", "Say whether the empty list was right or a result was missing.")
            meaning("Can’t tell what they wanted", "The search could mean several things.")
        }
        .padding(16)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        Button(action: start) {
            Text("Show search").frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.borderedProminent)
        .accessibilityIdentifier("label-search-guide-continue")
    }

    private func meaning(_ title: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.headline)
            Text(detail).font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

struct OwnerSearchFinish: View {
    let answered: Int
    let held: Int
    let nextSet: String?
    let finish: () -> Void
    var purpose: String { "This set checks which result Search should show first and when it should show nothing." }

    var body: some View {
        Label(answered == 1 ? "1 search answered" : "\(answered) searches answered",
              systemImage: held > 0 ? "pause.circle" : "checkmark.circle.fill")
            .font(.title2.bold())
        if held > 0 {
            Text("\(held) on hold. The search or a result is missing text.")
        }
        Text(purpose)
        if held == 0 && answered > 0 { Text("Saved.").foregroundStyle(DS.textSecondaryReadable) }
        Button(action: finish) {
            Text(nextSet.map { "Next set: \($0)" } ?? "Back to inbox")
                .frame(maxWidth: .infinity, minHeight: 44)
                .fixedSize(horizontal: false, vertical: true)
        }
        .buttonStyle(.borderedProminent)
        .accessibilityIdentifier("label-search-finish")
    }
}

struct OwnerSearchCard: View {
    let item: OwnerSearchSet.Item
    let countLine: String
    let day: String?
    let answer: (OwnerSearchGrade.Answer, String?, String?) -> Void
    @State private var reportingMiss = false
    @State private var note = ""

    var body: some View {
        Text(countLine).font(.caption.weight(.semibold))
        Text(item.query).font(.title2.bold())
        if let day {
            Text("Results as of \(day)").font(.caption).foregroundStyle(DS.textSecondaryReadable)
        }
        if item.cards.isEmpty {
            Text("No cards were found for this search.")
        } else {
            Text("Which result should come first?").font(.headline)
            ForEach(item.cards, id: \.cardId) { candidate in
                Button {
                    answer(.pick, candidate.cardId, nil)
                } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(candidate.context).font(.caption).foregroundStyle(DS.textSecondaryReadable)
                        Text(candidate.title).font(.body.weight(.medium))
                        if !candidate.options.isEmpty { Text(candidate.options).font(.subheadline) }
                    }
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .padding(12)
                    .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14))
                }
                .buttonStyle(.plain)
            }
        }
        if item.cards.isEmpty && reportingMiss {
            Text("What should have come up?").font(.headline)
            TextField("Optional note", text: $note, axis: .vertical)
                .textFieldStyle(.roundedBorder)
            Text("\(note.unicodeScalars.count) of 160").font(.caption)
            Button("Save missing result") { answer(.missed, nil, note) }
                .buttonStyle(.borderedProminent).frame(minHeight: 44)
                .disabled(note.unicodeScalars.count > 160)
            Button("Back") {
                note = ""
                reportingMiss = false
            }.frame(minHeight: 44)
        } else {
            if item.cards.isEmpty {
                Button("Right, nothing should come up") { answer(.nothingFits, nil, nil) }
                    .buttonStyle(.bordered).frame(minHeight: 44)
                Button("Something should have come up") { reportingMiss = true }
                    .buttonStyle(.bordered).frame(minHeight: 44)
            } else {
                Button("Nothing here fits") { answer(.nothingFits, nil, nil) }
                    .buttonStyle(.bordered).frame(minHeight: 44)
            }
            Button("Can’t tell what they wanted") { answer(.unclear, nil, nil) }
                .buttonStyle(.bordered).frame(minHeight: 44)
        }
    }
}
