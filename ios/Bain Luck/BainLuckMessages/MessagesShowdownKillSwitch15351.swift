import Foundation
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_MESSAGES_EXTENSION
@testable import Bain_Luck
#endif

/// Runtime remote kill switch for the Messages Showdown extension (`#15351`, Fable review #2).
/// Reads `https://bainluck.com/messages-showdown.json` (`{"enabled": true|false}`) at launch.
/// - When the file returns `"enabled": false`, the extension hides the game without needing a new build.
/// - When the file cannot be read or decoded, keeps the last saved answer.
/// - With no prior saved answer yet, defaults to enabled (`true`).
nonisolated struct MessagesShowdownKillSwitch15351: @unchecked Sendable {
    static let remoteURL = URL(string: "https://bainluck.com/messages-showdown.json")!
    static let defaultsKey = "bl_15351_messages_showdown_enabled"

    struct Payload: Codable, Equatable, Sendable {
        let enabled: Bool
    }

    typealias Fetcher = @Sendable (URLRequest) async throws -> (Data, URLResponse)

    private let defaults: UserDefaults
    private let fetcher: Fetcher
    private let storageKey: String

    init(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        key: String = MessagesShowdownKillSwitch15351.defaultsKey,
        fetcher: @escaping Fetcher = { request in
            try await URLSession.shared.data(for: request)
        }
    ) {
        self.defaults = defaults
        self.storageKey = key
        self.fetcher = fetcher
    }

    /// Returns the last saved answer, or `true` when no answer has ever been saved yet.
    func cachedEnabled() -> Bool {
        guard defaults.object(forKey: storageKey) != nil else {
            return true
        }
        return defaults.bool(forKey: storageKey)
    }

    /// Fetches the static website toggle (`messages-showdown.json`).
    /// On a valid 200 JSON response, persists and returns `enabled`; on any failure, preserves `cachedEnabled()`.
    @discardableResult
    func refresh() async -> Bool {
        var request = URLRequest(url: Self.remoteURL, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "GET"
        request.timeoutInterval = 5.0
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        do {
            let (data, response) = try await fetcher(request)
            if let http = response as? HTTPURLResponse, http.statusCode != 200 {
                return cachedEnabled()
            }
            let decoded = try JSONDecoder().decode(Payload.self, from: data)
            defaults.set(decoded.enabled, forKey: storageKey)
            return decoded.enabled
        } catch {
            return cachedEnabled()
        }
    }
}
