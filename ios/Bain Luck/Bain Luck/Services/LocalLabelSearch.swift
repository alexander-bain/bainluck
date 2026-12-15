#if DEBUG
import Foundation

/// Explicit opt-in for the local inbox only. No production base URL, token
/// provider, cookies, disk cache, redirects or automatic submission retry.
@MainActor
final class LocalLabelSearch {
    private let port: UInt16
    private let localAuthorization: () async -> String?
    private let generation = DailyLabelingStore14562.shared.sessionGeneration
    private let session: URLSession

    init(port: UInt16, localAuthorization: @escaping () async -> String?) {
        self.port = port
        self.localAuthorization = localAuthorization
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        self.session = URLSession(configuration: config)
    }

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        nonisolated func urlSession(
            _ session: URLSession, task: URLSessionTask,
            willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
            completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            completionHandler(nil)
        }
    }

    func inbox() -> DailyLabelingViewModel14562 {
        DailyLabelingViewModel14562(
            searchHandlers: .init(
                preview: { try await self.send("search-preview", body: self.encode($0)) },
                answer: { try await self.send("answers", body: self.encode($0)) },
                progress: { try await self.send("progress?personal_only=true") }
            ),
            fetchBatchesHandler: { try await self.send("batches?cu_inbox=1") },
            fetchBatchDetailHandler: { id in
                guard id.hasPrefix("label-cu-"), id.allSatisfy({ $0.isLetter || $0.isNumber || "-_".contains($0) })
                else { throw APIError.invalidURL }
                return try await self.send("batch/\(id)")
            },
            submitAnswerHandler: { try await self.send("answers", body: self.encode($0)) },
            fetchSummaryHandler: { id in
                guard id.hasPrefix("label-cu-"), id.allSatisfy({ $0.isLetter || $0.isNumber || "-_".contains($0) })
                else { throw APIError.invalidURL }
                return try await self.send("summary?batch_id=\(id)")
            }
        )
    }

    private func encode(_ value: some Encodable) throws -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return try encoder.encode(value)
    }

    private func send<T: Decodable & Sendable>(_ route: String, body: Data? = nil) async throws -> T {
        guard port > 0, let url = URL(string: "http://127.0.0.1:\(port)/api/admin/ranking/label/\(route)")
        else { throw APIError.invalidURL }
        guard generation == DailyLabelingStore14562.shared.sessionGeneration,
              let bearer = await localAuthorization(), !bearer.isEmpty,
              generation == DailyLabelingStore14562.shared.sessionGeneration, !Task.isCancelled
        else { throw URLError(.userAuthenticationRequired) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData)
        request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization")
        request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpMethod = "POST"
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await session.data(for: request, delegate: NoRedirect())
        guard let http = response as? HTTPURLResponse, generation == DailyLabelingStore14562.shared.sessionGeneration,
              !Task.isCancelled else { throw URLError(.cancelled) }
        guard (200...299).contains(http.statusCode) else {
            throw APIError.httpError(statusCode: http.statusCode, body: nil)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }
}
#endif
