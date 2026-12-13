import Combine
import SwiftUI

struct LabelSetRow: View {
    let title: String
    let purpose: String?
    let count: String
    let selected: Bool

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
                if let purpose, LabelDisplay.hasText(purpose) {
                    Text(purpose).font(.caption).foregroundStyle(DS.textSecondaryReadable)
                }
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

@MainActor
final class OwnerSearchReview: ObservableObject {
    @Published private(set) var batch: OwnerSearchSet?
    @Published private(set) var index = 0
    @Published private(set) var busy = false
    @Published private(set) var needsRefresh = false

    private let session = DailyLabelingStore14562.shared.sessionGeneration
    private let read: () async throws -> OwnerSearchSet
    private let write: (OwnerSearchGrade) async throws -> OwnerSearchReceipt

    init(read: @escaping () async throws -> OwnerSearchSet = { try await APIClient.shared.fetchOwnerSearchSet() },
         write: @escaping (OwnerSearchGrade) async throws -> OwnerSearchReceipt = { try await APIClient.shared.gradeOwnerSearch($0) }) {
        self.read = read
        self.write = write
    }

    private var currentSession: Bool { session == DailyLabelingStore14562.shared.sessionGeneration && !Task.isCancelled }
    var remaining: Int { (batch?.items.count ?? 0) - index }
    var current: OwnerSearchSet.Item? { currentSession && remaining > 0 ? batch?.items[index] : nil }

    func load(owner: Bool) async {
        guard owner, currentSession, !busy else { return }
        busy = true
        defer { busy = false }
        do {
            let fresh = try await read()
            guard currentSession else { return }
            guard fresh.valid else { throw URLError(.cannotParseResponse) }
            index = 0
            batch = fresh
            needsRefresh = false
        } catch {
            if currentSession { needsRefresh = true }
        }
    }

    // Capture the key at tap time. A double tap must never answer the next search.
    func answer(_ answer: OwnerSearchGrade.Answer, key: String, cardId: String? = nil, owner: Bool) async {
        guard owner, !busy, !needsRefresh, let item = current, item.itemKey == key,
              let grade = OwnerSearchGrade(item: item, answer: answer, cardId: cardId) else { return }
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
    @StateObject private var review = OwnerSearchReview()
    @Binding var presented: Bool
    @State private var trackedPresentation = false

    static func trackAppearance(owner: Bool, tracked: inout Bool) {
        guard owner, !tracked else { return }
        tracked = true
        AnalyticsService.trackScreen(name: "labeling_searches", type: "labeling")
    }

    private var owner: Bool { auth.accessLevel == "owner" && auth.user?.id != nil }

    var body: some View {
        VStack(spacing: 0) {
            if owner, let set = review.batch, set.total > 0 {
                Button { presented = true } label: {
                    LabelSetRow(title: "Searches", purpose: "Choose the best first result for each search.",
                                count: review.remaining == 0 ? "Done" : "\(review.remaining) left", selected: false)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("label-owner-searches")
            } else if owner, review.needsRefresh {
                Button("Reload searches") { Task { await review.load(owner: owner) } }
            }
        }
        .task { await review.load(owner: owner) }
        .sheet(isPresented: $presented, onDismiss: { trackedPresentation = false }) {
            NavigationStack {
                ScrollView {
                    if owner, phase == .active {
                        VStack(alignment: .leading, spacing: 16) {
                            if review.needsRefresh {
                                Text("Refresh to see what’s saved.")
                                Button("Refresh searches") { Task { await review.load(owner: owner) } }
                            } else if let item = review.current {
                                OwnerSearchCard(item: item, remaining: review.remaining, day: review.batch?.displayDay) { answer, cardId in
                                    Task { await review.answer(answer, key: item.itemKey, cardId: cardId, owner: owner) }
                                }
                            } else {
                                Label("All searches reviewed", systemImage: "checkmark.circle.fill")
                                Text("These choices help check which result should come first.")
                            }
                        }
                        .disabled(review.busy)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding()
                    }
                }
                .id(review.index)
                .navigationTitle("Searches")
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { presented = false }.disabled(review.busy)
                    }
                }
            }
            // Keep this on the sheet, outside the card that changes identity after every answer.
            .onAppear { Self.trackAppearance(owner: owner, tracked: &trackedPresentation) }
            .privacySensitive()
            .interactiveDismissDisabled(review.busy)
        }
    }

}

struct OwnerSearchCard: View {
    let item: OwnerSearchSet.Item
    let remaining: Int
    let day: String?
    let answer: (OwnerSearchGrade.Answer, String?) -> Void

    var body: some View {
        Text("\(remaining) left").font(.caption.weight(.semibold))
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
                    answer(.pick, candidate.cardId)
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
        Button("Nothing here fits") { answer(.nothingFits, nil) }
            .buttonStyle(.bordered).frame(minHeight: 44)
        Button("Can’t tell what they wanted") { answer(.unclear, nil) }
            .buttonStyle(.bordered).frame(minHeight: 44)
    }
}
