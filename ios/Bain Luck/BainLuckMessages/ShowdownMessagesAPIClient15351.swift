import Foundation
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_MESSAGES_EXTENSION
@testable import Bain_Luck
#endif

/// Lightweight API client for `BainLuckMessages` targeting `/api/guess/showdown/rounds` (#15350 / #15351)
/// without importing Firebase or linking the full app target.
nonisolated final class ShowdownMessagesAPIClient15351: ShowdownLinkRoundServiceProtocol15350, @unchecked Sendable {
    static let shared = ShowdownMessagesAPIClient15351()

    private let baseURL: String
    private let session: URLSession

    init(baseURL: String = "https://api.bainluck.com", session: URLSession = .shared) {
        self.baseURL = baseURL
        self.session = session
    }

    private nonisolated struct ErrorDetailBody: Decodable {
        let detail: String?
    }

    private static func decodeErrorDetail(from data: Data) -> String? {
        guard !data.isEmpty,
              let parsed = try? JSONDecoder().decode(ErrorDetailBody.self, from: data),
              let raw = parsed.detail?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else {
            return nil
        }
        return raw
    }

    static func mapHTTPError(response: HTTPURLResponse, data: Data) -> ShowdownLinkError15350 {
        let detail = decodeErrorDetail(from: data)
        switch response.statusCode {
        case 403:
            return .forbidden(detail)
        case 404:
            return .notFound(detail)
        case 409:
            return .conflict(detail)
        case 410:
            return .expired(detail)
        case 422:
            return .validation(detail)
        case 429:
            let retryAfter = response.value(forHTTPHeaderField: "Retry-After").flatMap(Int.init)
            return .rateLimited(detail, retryAfterSeconds: retryAfter)
        default:
            return .unavailable(detail)
        }
    }

    func createShowdownLinkRound15350(createKey: String) async throws -> ShowdownLinkRoundCreateResponse15350 {
        guard let url = URL(string: baseURL + "/api/guess/showdown/rounds") else {
            throw ShowdownLinkError15350.unavailable(nil)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "POST"
        request.timeoutInterval = 15
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(createKey, forHTTPHeaderField: "X-Showdown-Create-Key")
        request.httpBody = try JSONEncoder().encode(ShowdownLinkRoundCreateRequest15350(createKey: createKey))

        let (data, response) = try await performRequest(request)
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError(response: http, data: data)
        }
        do {
            return try JSONDecoder().decode(ShowdownLinkRoundCreateResponse15350.self, from: data)
        } catch {
            throw ShowdownLinkError15350.decoding
        }
    }

    func fetchShowdownLinkRound15350(
        roundCode: String,
        seatToken: String? = nil
    ) async throws -> ShowdownLinkRoundState15350 {
        let encodedCode = roundCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? roundCode
        guard let url = URL(string: baseURL + "/api/guess/showdown/rounds/\(encodedCode)") else {
            throw ShowdownLinkError15350.notFound(nil)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "GET"
        request.timeoutInterval = 15
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let seatToken, !seatToken.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            request.setValue(seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")
        }

        let (data, response) = try await performRequest(request)
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError(response: http, data: data)
        }
        do {
            return try JSONDecoder().decode(ShowdownLinkRoundState15350.self, from: data)
        } catch {
            throw ShowdownLinkError15350.decoding
        }
    }

    func submitShowdownLinkEntry15350(
        roundCode: String,
        submission: ShowdownLinkEntrySubmission15350
    ) async throws -> ShowdownLinkRoundState15350 {
        let encodedCode = roundCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? roundCode
        guard let url = URL(string: baseURL + "/api/guess/showdown/rounds/\(encodedCode)/entries") else {
            throw ShowdownLinkError15350.notFound(nil)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "POST"
        request.timeoutInterval = 15
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(submission.seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")
        request.httpBody = try JSONEncoder().encode(submission)

        let (data, response) = try await performRequest(request)
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError(response: http, data: data)
        }
        do {
            return try JSONDecoder().decode(ShowdownLinkRoundState15350.self, from: data)
        } catch {
            throw ShowdownLinkError15350.decoding
        }
    }

    func createShowdownLinkRematch15350(
        roundCode: String,
        seatToken: String
    ) async throws -> ShowdownLinkRematchResponse15350 {
        let encodedCode = roundCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? roundCode
        guard let url = URL(string: baseURL + "/api/guess/showdown/rounds/\(encodedCode)/rematch") else {
            throw ShowdownLinkError15350.notFound(nil)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "POST"
        request.timeoutInterval = 15
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")

        let (data, response) = try await performRequest(request)
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError(response: http, data: data)
        }
        do {
            return try JSONDecoder().decode(ShowdownLinkRematchResponse15350.self, from: data)
        } catch {
            throw ShowdownLinkError15350.decoding
        }
    }

    private func performRequest(_ request: URLRequest) async throws -> (Data, URLResponse) {
        do {
            return try await session.data(for: request)
        } catch {
            throw ShowdownLinkError15350.network
        }
    }
}
