import SwiftUI

/// Verdict label for owner-reviewed proposed machinery groupings (#14353).
nonisolated enum MachineryProposalLabel14353: String, Codable, Equatable, Sendable {
    case keep
    case kill

    var displayTitle: String {
        switch self {
        case .keep: return "Keep"
        case .kill: return "Kill"
        }
    }
}

/// Decoded latest owner verdict returned by `GET/POST /api/admin/ranking-judgments/machinery-proposals`.
/// Properties match `APIClient`'s `.convertFromSnakeCase` decoder automatically.
nonisolated struct MachineryProposalVerdict14353: Decodable, Equatable, Sendable {
    let groupingId: String
    let label: MachineryProposalLabel14353
    let why: String?
    let reviewDay: String?

    init(
        groupingId: String,
        label: MachineryProposalLabel14353,
        why: String? = nil,
        reviewDay: String? = nil
    ) {
        self.groupingId = groupingId
        self.label = label
        self.why = why
        self.reviewDay = reviewDay
    }
}

/// Decoded list response from `GET /api/admin/ranking-judgments/machinery-proposals`.
nonisolated struct MachineryProposalFeedbackListResponse14353: Decodable, Sendable {
    let today: String?
    let todayVerdicts: [String: MachineryProposalVerdict14353]
    let totalRows: Int
}

/// Request payload sent to `POST /api/admin/ranking-judgments/machinery-proposals`.
/// Encoded with `.convertToSnakeCase` by `APIClient.postEncodable`.
nonisolated struct MachineryProposalFeedbackSubmission14353: Encodable, Equatable, Sendable {
    let groupingId: String
    let label: MachineryProposalLabel14353
    let why: String?
    let title: String?
    let memberIds: [Int]
    let memberNames: [String]
}

/// Decoded save response from `POST /api/admin/ranking-judgments/machinery-proposals`.
nonisolated struct MachineryProposalFeedbackSaveResponse14353: Decodable, Sendable {
    let status: String
    let id: Int?
    let groupingId: String
    let label: MachineryProposalLabel14353
    let why: String?
    let reviewDay: String?

    var asVerdict: MachineryProposalVerdict14353 {
        MachineryProposalVerdict14353(
            groupingId: groupingId,
            label: label,
            why: why,
            reviewDay: reviewDay
        )
    }
}

/// Pure helpers for identifying proposed machinery groupings and extracting card member metadata.
nonisolated enum MachineryProposalHelper14353 {
    static let machinerySlugPrefix = "machinery-"
    static let machineryGroupingPrefix = "roundup:machinery-"

    static func isProposedSlug(_ slug: String) -> Bool {
        let trimmed = slug.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.hasPrefix(machinerySlugPrefix) || trimmed.hasPrefix(machineryGroupingPrefix)
    }

    static func groupingId(forSlug slug: String) -> String? {
        let trimmed = slug.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix(machineryGroupingPrefix) {
            return trimmed
        }
        if trimmed.hasPrefix(machinerySlugPrefix) {
            return "roundup:\(trimmed)"
        }
        return nil
    }

    static func memberMetadata(
        from card: MachineryCardContract,
        bundle: FeedBundle? = nil
    ) -> (ids: [Int], names: [String]) {
        var ids: [Int] = []
        var seenIds = Set<Int>()
        var names: [String] = []
        var seenNames = Set<String>()

        func appendMember(id: Int?, name: String) {
            if let id, seenIds.insert(id).inserted {
                ids.append(id)
            }
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty, seenNames.insert(trimmed).inserted {
                names.append(trimmed)
            }
        }

        if let bundle, !bundle.items.isEmpty {
            for item in bundle.items {
                if let futures = item.futures {
                    appendMember(id: futures.id, name: futures.name)
                } else if let event = item.event {
                    let away = event.awayTeam.trimmingCharacters(in: .whitespacesAndNewlines)
                    let home = event.homeTeam.trimmingCharacters(in: .whitespacesAndNewlines)
                    let label = (!away.isEmpty && !home.isEmpty) ? "\(away) vs \(home)" : (away.isEmpty ? home : away)
                    appendMember(id: event.id, name: label)
                }
            }
            return (ids, names)
        }

        for row in card.eventRows {
            let away = row.awayShort.isEmpty ? row.awayTeam : row.awayShort
            let home = row.homeShort.isEmpty ? row.homeTeam : row.homeShort
            let label = (!away.isEmpty && !home.isEmpty) ? "\(away) vs \(home)" : (away.isEmpty ? home : away)
            appendMember(id: row.eventId, name: label)
        }
        for outcome in card.outcomeRows + card.unpricedOutcomes {
            appendMember(id: outcome.marketId, name: outcome.name)
        }

        return (ids, names)
    }
}

/// View model passed into `MachineryDiscoverEntryCardView` when owner preview is active.
struct MachineryProposalCardControls14353: Identifiable {
    let slug: String
    let groupingId: String
    let title: String
    let memberIds: [Int]
    let memberNames: [String]
    let verdict: MachineryProposalVerdict14353?
    let onSubmit: (MachineryProposalLabel14353, String?) async throws -> MachineryProposalVerdict14353

    var id: String { groupingId }
}

/// Crisp "Proposed" badge placed on proposed machinery grouping cards (#14353).
struct ProposedGroupingBadge14353: View {
    let slug: String

    var body: some View {
        Text("Proposed")
            .font(.caption2.weight(.semibold))
            .textCase(.uppercase)
            .tracking(0.4)
            .foregroundStyle(DS.blueReadable)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(DS.blueReadable.opacity(0.12), in: Capsule())
            .overlay(
                Capsule()
                    .stroke(DS.blueReadable.opacity(0.32), lineWidth: 1)
            )
            .accessibilityIdentifier("machinery.proposal.badge.\(slug)")
    }
}

/// Owner-only Keep/Kill verdict bar rendered directly under proposed cards in iPhone Discover (#14353).
struct MachineryProposalFeedbackBar14353: View {
    let controls: MachineryProposalCardControls14353

    @State private var whyText: String
    @State private var savingLabel: MachineryProposalLabel14353? = nil
    @State private var errorMessage: String? = nil

    init(controls: MachineryProposalCardControls14353) {
        self.controls = controls
        self._whyText = State(initialValue: controls.verdict?.why ?? "")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                ProposedGroupingBadge14353(slug: controls.slug)

                if let verdict = controls.verdict {
                    Text("Saved · \(verdict.label.displayTitle)")
                        .font(.caption2.weight(.medium))
                        .foregroundStyle(
                            verdict.label == .keep ? DS.greenReadable : DS.danger
                        )
                }

                Spacer(minLength: 4)

                actionButton(
                    label: .keep,
                    isActive: controls.verdict?.label == .keep,
                    activeTint: DS.greenReadable
                )
                actionButton(
                    label: .kill,
                    isActive: controls.verdict?.label == .kill,
                    activeTint: DS.danger
                )
            }

            TextField("Why? (optional)", text: $whyText)
                .font(.caption)
                .foregroundStyle(DS.textPrimary)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(DS.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .stroke(DS.border, lineWidth: 1)
                )
                .submitLabel(.done)
                .accessibilityIdentifier("machinery.proposal.why.\(controls.slug)")

            if let errorMessage, !errorMessage.isEmpty {
                Text(errorMessage)
                    .font(.caption2)
                    .foregroundStyle(DS.danger)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(DS.border, lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("machinery.proposal.bar.\(controls.slug)")
        .onChange(of: controls.verdict) { _, updated in
            let nextWhy = updated?.why ?? ""
            if whyText != nextWhy {
                whyText = nextWhy
            }
        }
    }

    @ViewBuilder
    private func actionButton(
        label: MachineryProposalLabel14353,
        isActive: Bool,
        activeTint: Color
    ) -> some View {
        Button {
            submit(label)
        } label: {
            HStack(spacing: 4) {
                if savingLabel == label {
                    ProgressView()
                        .controlSize(.mini)
                }
                Text(label.displayTitle)
                    .font(.caption.weight(.semibold))
            }
            .foregroundStyle(isActive ? Color.white : DS.textPrimary)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(
                isActive ? activeTint : DS.surface,
                in: Capsule()
            )
            .overlay(
                Capsule()
                    .stroke(isActive ? activeTint : DS.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(savingLabel != nil)
        .accessibilityIdentifier("machinery.proposal.\(label.rawValue).\(controls.slug)")
    }

    private func submit(_ label: MachineryProposalLabel14353) {
        guard savingLabel == nil else { return }
        savingLabel = label
        errorMessage = nil
        let trimmedWhy = whyText.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            do {
                let saved = try await controls.onSubmit(label, trimmedWhy.isEmpty ? nil : trimmedWhy)
                await MainActor.run {
                    whyText = saved.why ?? trimmedWhy
                    savingLabel = nil
                }
            } catch {
                await MainActor.run {
                    errorMessage = "Could not save verdict. Try again."
                    savingLabel = nil
                }
            }
        }
    }
}
