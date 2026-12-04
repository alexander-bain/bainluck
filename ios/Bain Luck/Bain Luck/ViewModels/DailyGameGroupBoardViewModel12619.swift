import Combine
import Foundation

/// Manages loading and submitting entries for one `#12619` daily game group board.
@MainActor
final class DailyGameGroupBoardViewModel12619: ObservableObject {
    enum LoadState: Equatable {
        case idle
        case loading
        case loaded(DailyGameGroupBoardResponse12619)
        case failed(String)
    }

    @Published private(set) var state: LoadState = .idle
    @Published private(set) var isSubmitting: Bool = false
    @Published private(set) var submissionError: String?

    private let loader: @Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619
    private let submitter: @Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619

    init(
        loader: (@Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619)? = nil,
        submitter: (@Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619)? = nil
    ) {
        self.loader = loader ?? { groupCode, day in
            try await APIClient.shared.fetchDailyGameGroupBoard12619(groupCode: groupCode, day: day)
        }
        self.submitter = submitter ?? { groupCode, submission in
            try await APIClient.shared.submitDailyGameGroupEntry12619(groupCode: groupCode, submission: submission)
        }
    }

    var rankedRows: [DailyGameGroupBoardLogic12619.RankedRow] {
        guard case .loaded(let response) = state else { return [] }
        return DailyGameGroupBoardLogic12619.rankedRows(from: response.entries)
    }

    func load(groupCode: String, day: String? = nil) async {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            state = .failed("That group link looks invalid.")
            return
        }
        state = .loading
        do {
            let board = try await loader(groupCode, day)
            state = .loaded(board)
        } catch {
            state = .failed("Could not load this group's board right now.")
        }
    }

    @discardableResult
    func submit(groupCode: String, submission: DailyGameGroupEntrySubmission12619) async -> Bool {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            submissionError = "That group link looks invalid."
            return false
        }
        isSubmitting = true
        submissionError = nil
        defer { isSubmitting = false }
        do {
            let board = try await submitter(groupCode, submission)
            state = .loaded(board)
            return true
        } catch let APIError.httpError(code, body) {
            submissionError = Self.readerSafeSubmitError(statusCode: code, body: body)
            return false
        } catch {
            submissionError = "Could not add your score right now."
            return false
        }
    }

    /// Preserves only clean server validation messages (`409` duplicate name / `422` nickname refusal);
    /// all other server/network failures fall back to a plain reader-safe line.
    static func readerSafeSubmitError(statusCode: Int, body: String?) -> String {
        guard (statusCode == 409 || statusCode == 422),
              let data = body?.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let detail = json["detail"] as? String,
              !detail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return "Could not add your score right now."
        }
        let reason = json["reason"] as? String
        if statusCode == 409 || reason == "nickname_refused" {
            return detail
        }
        return "Could not add your score right now."
    }
}
