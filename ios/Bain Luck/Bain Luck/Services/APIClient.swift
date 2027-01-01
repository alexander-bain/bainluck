import Foundation

// MARK: - API Errors

enum APIError: LocalizedError {
    case invalidURL
    case httpError(statusCode: Int, body: String?)
    case decodingError(underlying: Error)
    case networkError(underlying: Error)

    /// Reader-facing text for a failure, rendered verbatim by 19 error call sites.
    ///
    /// #5849: THESE SENTENCES MAY NOT NAME A GESTURE. This is the transport layer;
    /// it cannot know which surface it is being drawn on. The 503 case used to end
    /// "Pull to refresh.", and the screen the accuracy dark window makes reachable —
    /// `CalibrationView`'s error branch — is a bare `VStack` with no `ScrollView`
    /// and no `.refreshable` in the file, so the only instruction on that screen was
    /// the one that does nothing, above a Retry button the copy never mentioned.
    /// Photographed at 08:09Z 2026-09-13, `artifacts-native-020/cal-503-before.png`.
    /// Whether a surface can be pulled is the surface's fact; say what happened and
    /// let the screen offer its own affordance.
    ///
    /// AND NO STATUS CODE. The after-shot of that same screen twenty minutes later
    /// (`cal-503-after.png`) landed on the other branch and read `Request failed
    /// (429).` — a number a reader cannot act on, which is notice 34 on a screen
    /// rather than in a log. The code stays in the enum's payload for the caller
    /// that wants to switch on it, and out of the sentence.
    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "Invalid URL"
        case .httpError(let code, _):
            if code == 503 { return "Server is temporarily unavailable. Try again in a moment." }
            if code >= 500 { return "Server error. Try again in a moment." }
            return "We couldn't load that just now. Try again in a moment."
        case .decodingError:
            return "Couldn't read the response. Try again."
        case .networkError:
            return "No connection. Check your network and try again."
        }
    }

    var isCancellation: Bool {
        if case .networkError(let underlying) = self {
            let nsError = underlying as NSError
            return nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled
        }
        return false
    }
}

// MARK: - API Client

actor APIClient {
    static let shared = APIClient()

    private let baseURL = "https://api.bainluck.com"
    private let session: URLSession
    private let decoder: JSONDecoder
    private let rateLimitSleep: @Sendable (TimeInterval) async throws -> Void

    /// In-memory response cache with TTL
    private var responseCache: [String: CacheEntry] = [:]
    private var freshMarketRetryAt: Date?

    private struct CacheEntry {
        let data: Data
        let timestamp: Date
        /// When the request that filled this entry STARTED (#10090 C1b): fills are
        /// ordered by start, never by landing. `timestamp` stays the TTL clock.
        let started: Date
    }

    /// What a single GET revealed about the SERVER's cache and its own build cost
    /// (native/006, latency's first-card ask). The feed is cache-fronted and the
    /// two arms are ~4x apart, so a first-card number with no arm attached cannot
    /// be read: the same client code takes 0.4s on `hit` and 2.1s on `miss`.
    ///
    /// `cacheStatus` is the server's `X-Feed-Cache` verbatim (`hit` / `stale_hit` /
    /// `miss`), EXCEPT for the sentinel `client_ttl`, which means this call never
    /// left the device — it was served from `responseCache` — and therefore reports
    /// nothing about the server at all. That distinction is the whole point of the
    /// field, so it is a named value rather than an absence.
    struct RequestTrace: Sendable {
        let cacheStatus: String
        let backendElapsedMs: Double?
        let authReadyMs: Double
        let networkMs: Double
        let decodeMs: Double
        let responseBytes: Int

        /// A local-cache serve, which reports nothing about the server (see above).
        static let clientTTL = "client_ttl"
        /// A response that carried no `X-Feed-Cache` at all.
        static let unknownArm = "unknown"

        /// The arm a response's header claims. Deliberately `unknown` — never
        /// `miss` — for an absent header: a surface that does not emit the header
        /// must not be silently counted into the expensive arm, which is how a
        /// cache-hit-rate number quietly becomes a fiction.
        static func arm(fromHeader header: String?) -> String {
            guard let header, !header.trimmingCharacters(in: .whitespaces).isEmpty else {
                return unknownArm
            }
            return header
        }
    }

    /// Disk-backed last-good Discover feed cache (L2-197 / #1465). Persists the
    /// raw offset-0 `/api/feed` body so a repeat launch can render a first card
    /// immediately instead of blocking on the 9–13s cold server miss (#1459).
    private let feedCache = DiscoverFeedCache()
    /// One launch-only decoded seed. The optional payload also remembers a miss,
    /// so the first appearance does not repeat the same disk read/JSON decode.
    private var launchFeedSeed: (identity: String, payload: CachedDiscoverFeed?)?


    /// Backend user id of the signed-in account, or nil when anonymous. Pushed by
    /// `AuthManager` on sign-in/out/restore; partitions the feed cache namespace.
    /// Seeded at init from the last-known persisted id so a returning signed-in
    /// user's cache namespace is ready BEFORE async session restore
    /// (`fetchProfile()`) completes — otherwise the first cold cache read lands in
    /// the anonymous namespace and misses the user's last-good feed (L2-206 Item 1).
    private var feedCacheUserId: String? = APIClient.persistedLastKnownUserId()

    /// UserDefaults key for the last-known signed-in backend user id. Stores ONLY
    /// the public user id (never a token/credential) — it merely tells the client
    /// which last-good cache file to read at cold launch; a valid session token is
    /// still required for every network call. Cleared on sign-out / failed restore.
    private static let lastKnownUserIdKey = "bainluck_last_known_user_id"

    /// The last-known signed-in user id from the previous session, or nil. Read at
    /// cold launch (by `APIClient` and `AuthManager`) so the feed-cache namespace is
    /// resolved before async session restore completes (L2-206 Item 1). Nonisolated
    /// static — a plain UserDefaults read, safe from any actor.
    static func persistedLastKnownUserId() -> String? {
        let id = UserDefaults.standard.string(forKey: lastKnownUserIdKey)
        return (id?.isEmpty == false) ? id : nil
    }

    /// Persist (or clear) the last-known signed-in user id. A non-empty id is
    /// stored so the NEXT cold launch resolves the correct cache namespace before
    /// restore; nil/empty CLEARS it so a signed-out / failed-restore launch never
    /// reads a stale `user:<id>` namespace (L2-208 Item 1 / C67 P2). Nonisolated
    /// static — a plain UserDefaults write, safe from any actor and unit-testable
    /// without touching the singleton's disk cache.
    static func setPersistedLastKnownUserId(_ userId: String?) {
        if let userId, !userId.isEmpty {
            UserDefaults.standard.set(userId, forKey: lastKnownUserIdKey)
        } else {
            UserDefaults.standard.removeObject(forKey: lastKnownUserIdKey)
        }
    }

    /// Whether a just-fetched offset-0 feed body may be persisted as last-good, and
    /// under which namespace, WITHOUT poisoning a signed-in user's cache
    /// (L2-208 Item 1 / C67 P1). Pure so the identity-race matrix is unit-testable.
    ///
    /// The store is bound to the request's REAL principal, never merely the
    /// optimistic cold-launch read namespace:
    ///   • a signed-in (`user:<id>`) namespace may only receive a response the
    ///     request actually authenticated for (`wasAuthenticated == true`);
    ///   • an anonymous (`anon:<session>`) namespace may only receive an
    ///     unauthenticated response.
    /// It also requires the identity to be UNCHANGED since the request left, so a
    /// mid-flight login/logout/account switch never commits under the wrong file.
    /// The returning-user race — a tokenless revalidation firing before auth
    /// restore installs the provider — therefore resolves to "do not store": the
    /// anonymous response neither overwrites `user:<id>` last-good nor lands
    /// anywhere while the optimistic identity is still `user:<id>`.
    static func shouldPersistFeed(
        identityAtFetch: String,
        userIdAtFetch: String?,
        wasAuthenticated: Bool,
        currentIdentity: String
    ) -> Bool {
        guard identityAtFetch == currentIdentity else { return false }
        let signedInNamespace = (userIdAtFetch?.isEmpty == false)
        return signedInNamespace ? wasAuthenticated : !wasAuthenticated
    }

    /// Whether a decoded feed response's bytes are fit to become LAST-GOOD
    /// (L2-238). Orthogonal to `shouldPersistFeed`, which answers *whose* cache
    /// the bytes belong in; this answers whether they are worth caching at all.
    ///
    /// A typed-UNAVAILABLE response, or a degraded build that decoded to nothing,
    /// carries no knowledge of the feed. Writing either over the stored last-good
    /// would destroy the payload the next cold launch paints its first card from
    /// and replace it with a blank screen — the transient outage would outlive
    /// itself by persisting to disk. A genuinely empty COMPLETE build is real
    /// truth and is still stored.
    static func shouldStoreFeedAsLastGood(_ response: FeedResponse) -> Bool {
        if response.isUnavailable { return false }
        if response.isDegradedBuild, response.items.isEmpty { return false }
        return true
    }

    /// Build the in-memory `responseCache` key for a cached GET, partitioned by the
    /// EXACT resolved request principal (C78 Item 2). Binding the principal into the
    /// key makes a cross-identity cache hit impossible BY CONSTRUCTION: user B can
    /// never read an entry user A stored — nor an anonymous session read a signed-in
    /// user's — because their keys differ even for an identical path+query. This
    /// closes the `reject_path_query_only_cache` counterexample, where a
    /// path+query-only key let account A's cached `/api/me/team-futures` body serve
    /// account B. Same-principal TTL hits are unaffected: an identical
    /// `(principal, path, query)` reproduces the same key. The `\u{1F}` unit
    /// separator can't appear in a principal (`user:<id>` / `anon:<session>`) or a
    /// URL path, so the principal segment can never be confused with path bytes.
    static func responseCacheKey(
        principal: String,
        path: String,
        query: [String: String]
    ) -> String {
        let sortedQuery = query.sorted(by: { $0.key < $1.key })
            .map { "\($0.key)=\($0.value)" }.joined(separator: "&")
        return principal + "\u{1F}" + path + "?" + sortedQuery
    }

    /// Set by the auth module later. Returns a Firebase ID token or backend session token.
    var authTokenProvider: (() async -> String?)?

    /// The `UserDefaults` key holding the anonymous session identity.
    static let sessionIdDefaultsKey = "bainluck_session_id"

    /// Persistent session ID for anonymous prediction tracking.
    ///
    /// `var`, not `let`, because it must be rotatable: deleting an account
    /// leaves three de-identified rows behind — a prediction challenge someone
    /// else joined, a filed bug report, the search-quality log — and each of
    /// those also carries a `session_id`. Clearing `user_id` while this device
    /// kept sending the same session id would leave those rows linkable to the
    /// same installation and to everything it did next, after the app had said
    /// all associated data was permanently deleted (#678, CERT-2870).
    private var sessionId: String = APIClient.loadOrCreateSessionId()

    private static func loadOrCreateSessionId() -> String {
        if let existing = UserDefaults.standard.string(forKey: sessionIdDefaultsKey) {
            return existing
        }
        let id = UUID().uuidString
        UserDefaults.standard.set(id, forKey: sessionIdDefaultsKey)
        return id
    }

    /// Discard the anonymous session identity and start a fresh one.
    ///
    /// Called after a successful account deletion. The server blanks the
    /// session id on the rows it keeps; this ends the identity's future, so
    /// nothing recorded from here on can be joined to anything recorded
    /// before. Caches keyed on the old identity go with it.
    func rotateSessionIdentity() {
        let previous = sessionId
        UserDefaults.standard.removeObject(forKey: Self.sessionIdDefaultsKey)
        sessionId = Self.loadOrCreateSessionId()
        guard sessionId != previous else { return }
        responseCache.removeAll()
        launchFeedSeed = nil
        feedCache.evict(keepingOnly: currentFeedIdentity())
    }

    /// Installs the auth token source used to attach Bearer credentials to API requests.
    func setAuthTokenProvider(_ provider: (() async -> String?)?) {
        authTokenProvider = provider
    }

    // MARK: - Discover Feed Cache Identity (#1465)

    /// Update the feed-cache identity when the signed-in account changes. On a
    /// real change (login, logout, account switch) every other namespace is
    /// evicted so no prior user's — or signed-out — last-good can surface under
    /// the new identity. Called by `AuthManager` whenever `user` changes.
    func setFeedCacheIdentity(userId: String?) {
        guard userId != feedCacheUserId else { return }
        feedCacheUserId = userId
        // Persist the new identity so the NEXT cold launch reads the correct cache
        // namespace before restore completes (L2-206 Item 1). Empty/nil → anonymous.
        Self.setPersistedLastKnownUserId(userId)
        // Synchronously drop every prior-principal in-memory cached GET on ANY
        // identity change (C78 Item 2). The principal-partitioned key already makes
        // a cross-identity hit impossible by construction; this is defense-in-depth
        // so a superseded identity's entries can't linger and waste memory. Runs on
        // the actor before any subsequent fetch can observe the cache.
        responseCache.removeAll()
        launchFeedSeed = nil
        feedCache.evict(keepingOnly: currentFeedIdentity())
    }

    /// The current feed-cache namespace (signed-in user id, else anonymous session).
    private func currentFeedIdentity() -> String {
        DiscoverFeedCache.identity(userId: feedCacheUserId, sessionId: sessionId)
    }

    /// Actor-isolated read of the current opaque feed principal for the Discover
    /// publication gate (L2-212 Item 1 / C76). Exposed so the view model can resolve
    /// the CURRENT identity immediately before publishing a response, binding it to
    /// the exact dispatch identity rather than a signed-in Boolean parity.
    func resolvedFeedIdentity() -> String { currentFeedIdentity() }

    /// Actor-isolated read of the optimistic-seed admission context (L2-212 Item 1 /
    /// C76): whether the current namespace is signed-in and whether a stored session
    /// credential is eligible for restore. Lets `DiscoverViewModel` serialize the
    /// no-token divergent cleanup before admitting a signed-in last-good cache while
    /// a valid returning user (credential present) still paints immediately.
    func resolvedOptimisticSeedContext() -> DiscoverOptimisticSeedContext {
        DiscoverOptimisticSeedContext(
            signedInNamespace: feedCacheUserId?.isEmpty == false,
            credentialEligibleForRestore: Self.hasRestorableSessionCredential())
    }

    /// The Keychain key under which the backend session token is stored. Single
    /// source of truth shared with `AuthManager` so the returning-user credential
    /// check and the token load can never drift apart (L2-212 Item 1 / C76).
    nonisolated static let sessionTokenKeychainKey = "com.bainluck.sessionToken"

    /// Whether a stored session credential is eligible for restore — a valid
    /// returning user's launch (L2-212 Item 1 / C76). A plain Keychain presence
    /// check: it tells the optimistic-seed gate the persisted signed-in namespace is
    /// backed by a real credential, distinguishing the valid returning user (seed
    /// immediately) from the divergent no-token state (id present, token gone → skip
    /// the seed until the cleanup resolves the namespace to anonymous). Nonisolated
    /// and thread-safe — a Keychain read is safe from any actor.
    nonisolated static func hasRestorableSessionCredential() -> Bool {
        KeychainHelper.load(key: sessionTokenKeychainKey) != nil
    }

    nonisolated static let defaultRateLimitRetryDelay: TimeInterval = 1.0
    nonisolated static let maxQuietRateLimitRetryDelay: TimeInterval = 10.0

    /// Computes how long a refused read (`HTTP 429`) should wait before one quiet retry,
    /// or `nil` when the server asks for longer than `maxQuietRateLimitRetryDelay` (10s),
    /// returning the refusal straight to the screen instead of holding a spinner.
    nonisolated static func rateLimitRetryDelay(
        response: HTTPURLResponse,
        bodyData: Data,
        now: Date = Date()
    ) -> TimeInterval? {
        if let header = response.value(forHTTPHeaderField: "Retry-After")?
            .trimmingCharacters(in: .whitespacesAndNewlines),
           !header.isEmpty {
            if let seconds = Double(header), seconds.isFinite, seconds >= 0 {
                return seconds <= maxQuietRateLimitRetryDelay ? max(0.1, seconds) : nil
            }
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
            formatter.isLenient = false
            if let date = formatter.date(from: header), formatter.string(from: date) == header {
                let delta = date.timeIntervalSince(now)
                if delta.isFinite, delta >= 0 {
                    return delta <= maxQuietRateLimitRetryDelay ? max(0.1, delta) : nil
                }
            }
        }

        if let object = (try? JSONSerialization.jsonObject(with: bodyData)) as? [String: Any],
           let raw = object["retry_after"] {
            let numeric: Double? = {
                if let num = raw as? NSNumber {
                    if CFGetTypeID(num) == CFBooleanGetTypeID() { return nil }
                    return num.doubleValue
                }
                if let text = raw as? String {
                    return Double(text.trimmingCharacters(in: .whitespacesAndNewlines))
                }
                return nil
            }()
            if let seconds = numeric, seconds.isFinite, seconds > 0 {
                return seconds <= maxQuietRateLimitRetryDelay ? max(0.1, seconds) : nil
            }
        }

        return defaultRateLimitRetryDelay
    }

    private func performReadWithSingleRateLimitRetry(
        _ request: URLRequest
    ) async throws -> (Data, URLResponse) {
        let initial = try await session.data(for: request)
        guard let http = initial.1 as? HTTPURLResponse, http.statusCode == 429 else {
            return initial
        }

        guard let delay = Self.rateLimitRetryDelay(response: http, bodyData: initial.0) else {
            return initial
        }
        do {
            try await rateLimitSleep(delay)
            try Task.checkCancellation()
        } catch {
            if error is CancellationError || Task.isCancelled {
                throw URLError(.cancelled)
            }
            throw error
        }

        return try await session.data(for: request)
    }

    /// Session injection keeps transport/cache behavior testable without real network calls.
    init(
        session suppliedSession: URLSession? = nil,
        rateLimitSleep: (@Sendable (TimeInterval) async throws -> Void)? = nil
    ) {
        ProductionNetworkBlockerURLProtocol15087.installIfRunningUnderXCTest()
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 60
        session = suppliedSession ?? URLSession(configuration: config)
        self.rateLimitSleep = rateLimitSleep ?? { seconds in
            try await Task.sleep(nanoseconds: UInt64(max(0, seconds) * 1_000_000_000))
        }

        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
    }

    #if DEBUG
    /// Decodes a server payload with the exact `.convertFromSnakeCase` decoder used by
    /// `postEncodable`/`fetch`/`delete` so model tests match production (#15231).
    internal func decodeWithSharedDecoderForTesting<T: Decodable & Sendable>(
        _ type: T.Type,
        from data: Data
    ) throws -> T {
        try decoder.decode(type, from: data)
    }
    #endif

    // MARK: - Generic Fetch

    private func fetch<T: Decodable & Sendable>(
        _ path: String,
        query: [String: String] = [:],
        cacheTTL: TimeInterval? = nil,
        requiresNetwork: Bool = false,
        revalidationQuery: [String: String] = [:],
        sharesPendingRead: Bool = false,
        trace: (@Sendable (RequestTrace) -> Void)? = nil
    ) async throws -> sending T {
        let freshMarketRead = requiresNetwork && revalidationQuery["fresh"] == "true"
            && path.hasPrefix("/api/futures/")
        if freshMarketRead, let until = freshMarketRetryAt, until > Date() {
            let seconds = max(1, Int(ceil(until.timeIntervalSinceNow)))
            throw APIError.httpError(statusCode: 429, body: "{\"retry_after\":\(seconds)}")
        }
        // Check cache
        let cacheKey: String?
        if let ttl = cacheTTL {
            // Partition every cached GET by the exact current principal (C78
            // Item 2) so no anonymous/authenticated or A→B identity transition can
            // ever surface a prior principal's cached body.
            let key = Self.responseCacheKey(
                principal: currentFeedIdentity(), path: path, query: query)
            cacheKey = key
            if !requiresNetwork, let entry = responseCache[key],
               Date().timeIntervalSince(entry.timestamp) < ttl {
                let decodeStart = Date()
                let value = try decoder.decode(T.self, from: entry.data)
                // A local-cache serve is reported, not skipped: a silent trace here
                // would make a warm tab-switch indistinguishable from a server hit.
                trace?(RequestTrace(
                    cacheStatus: RequestTrace.clientTTL, backendElapsedMs: nil, authReadyMs: 0,
                    networkMs: 0, decodeMs: Date().timeIntervalSince(decodeStart) * 1000,
                    responseBytes: entry.data.count))
                return value
            }
        } else {
            cacheKey = nil
        }

        // #10090 — on a cold open the event page and its chart ask for the same
        // 168h history ~0.3 s apart. The TTL cache only serves the second asker
        // once the first body has landed, so both went to the server and doubled
        // its database work. A read that opts in (`sharesPendingRead` — history
        // only) joins one already on the wire for the same key: same principal,
        // path and query. Revalidation reads never join — they exist to leave the
        // device.
        //
        // Cancellation: the shared transfer is not the caller's child, so one
        // reader leaving never aborts it for another. Each reader checks for
        // itself before joining and again after the body arrives, and a departed
        // reader refuses the body with the same error a cancelled request always
        // threw. If every reader leaves, the transfer still settles and fills the
        // ordinary TTL cache; the creator's `defer` retires the entry when it
        // settles, so a later read never joins a finished or failed transfer.
        let transfer: Transfer
        if sharesPendingRead, let key = cacheKey, !requiresNetwork {
            try Self.refuseIfCancelled()
            let outcome: Result<Transfer, any Error>
            if let pending = inFlightReads[key] {
                outcome = await pending.result
            } else {
                let pending = Task {
                    try await self.transfer(
                        path, requestQuery: query, requiresNetwork: false,
                        freshMarketRead: false, cacheKey: key)
                }
                inFlightReads[key] = pending
                defer { if inFlightReads[key] == pending { inFlightReads[key] = nil } }
                outcome = await pending.result
            }
            // Before either outcome: a departed reader refuses a failure too.
            try Self.refuseIfCancelled()
            transfer = try outcome.get()
        } else {
            transfer = try await self.transfer(
                path, requestQuery: query.merging(revalidationQuery) { _, fresh in fresh },
                requiresNetwork: requiresNetwork, freshMarketRead: freshMarketRead, cacheKey: cacheKey)
        }

        do {
            let decodeStart = Date()
            let value = try decoder.decode(T.self, from: transfer.data)
            trace?(RequestTrace(
                cacheStatus: RequestTrace.arm(fromHeader: transfer.feedCache),
                backendElapsedMs: transfer.feedElapsedMs.flatMap(Double.init),
                authReadyMs: transfer.authReadyMs,
                networkMs: transfer.networkMs,
                decodeMs: Date().timeIntervalSince(decodeStart) * 1000,
                responseBytes: transfer.data.count))
            return value
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// One body as it came off the wire, with the two headers and the timing
    /// split `fetch` reports. Plain values, so a joined read can share it.
    private struct Transfer: Sendable {
        let data: Data
        let feedCache: String?
        let feedElapsedMs: String?
        let authReadyMs: Double
        let networkMs: Double
    }

    /// #10090 — shared reads on the wire, by `responseCache` key.
    private var inFlightReads: [String: Task<Transfer, any Error>] = [:]

    /// #10090 — numbers the detail reads' clock exchanges (`ClockExchange`).
    private var clockExchangeSeq = 0

    /// A departed reader's refusal, in the shape a cancelled `URLSession`
    /// request has always reached callers.
    private static func refuseIfCancelled() throws {
        if Task.isCancelled { throw APIError.networkError(underlying: URLError(.cancelled)) }
    }

    /// `fetch`'s network leg: request, auth, transport, status, cache fill.
    private func transfer(
        _ path: String,
        requestQuery: [String: String],
        requiresNetwork: Bool,
        freshMarketRead: Bool,
        cacheKey: String?
    ) async throws -> Transfer {
        var components = URLComponents(string: baseURL + path)
        // Revalidation changes freshness, not resource identity. Refill the
        // canonical cache entry so an ordinary read retains the new response.
        if !requestQuery.isEmpty {
            components?.queryItems = requestQuery.map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        guard let url = components?.url else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        if requiresNetwork {
            // A newer stream revision makes the on-device TTL/URLCache entry
            // unsuitable. Standard HTTP revalidation is requested too; this is
            // NOT a promise to bypass an application cache inside the server.
            request.cachePolicy = .reloadIgnoringLocalCacheData
            request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(sessionId, forHTTPHeaderField: "x-session-id")
        let started = Date()

        // Measured over the token read alone, exactly as `fetchRaw` does it, so the
        // two rails' `auth_ready_ms` mean the same thing.
        let authStart = Date()
        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        let authReadyMs = Date().timeIntervalSince(authStart) * 1000

        // #10090 — a detail read brackets itself on the trace clock, after the
        // token read so its time never widens the bracket (`ClockExchange`).
        var exchange: (seq: Int, eventId: Int, nonce: String)?
        if let eventId = ClockExchange.eventId(path: path) {
            clockExchangeSeq += 1
            exchange = (clockExchangeSeq, eventId, UUID().uuidString)
            // The router passes this id on and the app echoes it on the
            // response, per request (`main.py` `request_timing`), so a replayed
            // or cached response answers with an earlier read's id.
            request.setValue(exchange?.nonce, forHTTPHeaderField: ClockExchange.nonceHeader)
        }

        let netStart = Date()
        let data: Data
        let response: URLResponse
        if let exchange {
            ClockExchange.emit(ClockExchange.sentLine(seq: exchange.seq, eventId: exchange.eventId,
                                                      freshAsk: requestQuery["fresh"] == "true",
                                                      nonce: exchange.nonce))
        }
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            if let exchange {
                ClockExchange.emit(ClockExchange.receivedLine(seq: exchange.seq, eventId: exchange.eventId,
                                                              status: nil, body: nil, echo: nil))
            }
            throw APIError.networkError(underlying: error)
        }
        let networkMs = Date().timeIntervalSince(netStart) * 1000
        if let exchange {
            let served = response as? HTTPURLResponse
            ClockExchange.emit(ClockExchange.receivedLine(seq: exchange.seq, eventId: exchange.eventId,
                                                          status: served?.statusCode, body: data,
                                                          echo: served?.value(forHTTPHeaderField: ClockExchange.nonceHeader)))
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            let error = APIError.httpError(statusCode: http.statusCode, body: body)
            if freshMarketRead, let seconds = FuturesPriceReadCooldown.seconds(for: error) {
                freshMarketRetryAt = Date().addingTimeInterval(seconds)
            }
            throw error
        }
        let http = response as? HTTPURLResponse

        // Store in cache — unless a request that started after this one has
        // already filled the key. #10090 (lane1b C1b): an ordinary and a fresh
        // history read share one key, so an ordinary read issued before a
        // reconcile pair and landing after it refilled the key with the build
        // from before the withdrawal, and the next poll served it from here.
        // The caller still gets its own body; only the cache keeps the newer one.
        if let key = cacheKey, (responseCache[key]?.started ?? .distantPast) <= started {
            responseCache[key] = CacheEntry(data: data, timestamp: Date(), started: started)
            cleanCacheIfNeeded()
        }

        return Transfer(
            data: data,
            feedCache: http?.value(forHTTPHeaderField: "X-Feed-Cache"),
            feedElapsedMs: http?.value(forHTTPHeaderField: "X-Feed-Elapsed-Ms"),
            authReadyMs: authReadyMs,
            networkMs: networkMs)
    }

    /// Like `fetch`, but also returns the raw response bytes and a network/decode
    /// timing split (#1465). Used for the Discover feed so the offset-0 body can
    /// be persisted byte-for-byte as last-good and the cold-vs-warm cost measured.
    /// Intentionally bypasses the in-memory TTL cache (the feed always sends
    /// `cacheTTL: nil`) so the raw bytes are always the fresh server response.
    /// Milestone-attributed feed fetch (L2-201 / #1472). Beyond the raw bytes it
    /// returns a per-stage timing split — local auth-token resolution
    /// (`authReadyMs`), network round-trip (`networkMs`), payload decode
    /// (`decodeMs`) — plus the backend's own build time (`X-Feed-Elapsed-Ms`), the
    /// server cache status (`X-Feed-Cache`), and the response byte size, so one
    /// trace can attribute latency to auth vs network+backend vs decode rather
    /// than a single opaque total. Carries no PII, token, or payload text.
    private func fetchRaw<T: Decodable & Sendable>(
        _ path: String,
        query: [String: String] = [:]
    ) async throws -> (
        value: T, raw: Data,
        authReadyMs: Double, networkMs: Double, decodeMs: Double,
        backendElapsedMs: Double?, cacheStatus: String?, responseBytes: Int,
        wasAuthenticated: Bool
    ) {
        var components = URLComponents(string: baseURL + path)
        if !query.isEmpty {
            components?.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        guard let url = components?.url else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(sessionId, forHTTPHeaderField: "x-session-id")

        // Auth-ready milestone: the token provider is a local Keychain read (see
        // AuthManager), NOT a network refresh, so an anonymous fetch (nil
        // provider) waits on nothing and a signed-in fetch reuses the cached
        // credential. Measured so telemetry can prove that, not because it blocks.
        let authStart = Date()
        // Whether THIS request actually carried a signed-in credential. Bound to
        // the persisted store namespace below (L2-208 Item 1 / C67 P1): a request
        // that went out anonymously — because the token provider was not yet
        // installed on the returning-user cold path — must never have its
        // (anonymous) response written back under a `user:<id>` namespace.
        var wasAuthenticated = false
        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            wasAuthenticated = true
        }
        let authReadyMs = Date().timeIntervalSince(authStart) * 1000

        let netStart = Date()
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        let networkMs = Date().timeIntervalSince(netStart) * 1000

        var backendElapsedMs: Double?
        var cacheStatus: String?
        if let http = response as? HTTPURLResponse {
            if !(200...299).contains(http.statusCode) {
                throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
            }
            if let elapsed = http.value(forHTTPHeaderField: "X-Feed-Elapsed-Ms") {
                backendElapsedMs = Double(elapsed)
            }
            cacheStatus = http.value(forHTTPHeaderField: "X-Feed-Cache")
        }

        let decodeStart = Date()
        do {
            let value = try decoder.decode(T.self, from: data)
            let decodeMs = Date().timeIntervalSince(decodeStart) * 1000
            return (value, data, authReadyMs, networkMs, decodeMs, backendElapsedMs, cacheStatus, data.count, wasAuthenticated)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Generic POST (Encodable body)

    private func postEncodable<B: Encodable & Sendable, T: Decodable & Sendable>(
        _ path: String,
        body: B,
        timeout: TimeInterval? = nil
    ) async throws -> sending T {
        guard let url = URL(string: baseURL + path) else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(sessionId, forHTTPHeaderField: "x-session-id")
        if let timeout {
            request.timeoutInterval = timeout
        }

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        request.httpBody = try encoder.encode(body)

        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Generic DELETE

    private func delete<T: Decodable & Sendable>(_ path: String, query: [String: String] = [:]) async throws -> sending T {
        var components = URLComponents(string: baseURL + path)
        if !query.isEmpty {
            components?.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        guard let url = components?.url else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = "DELETE"
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Generic PUT (Encodable body)

    private func putEncodable<B: Encodable & Sendable, T: Decodable & Sendable>(_ path: String, body: B) async throws -> sending T {
        guard let url = URL(string: baseURL + path) else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = "PUT"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        request.httpBody = try encoder.encode(body)

        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Generic PATCH (Encodable body)

    private func patchEncodable<B: Encodable & Sendable, T: Decodable & Sendable>(_ path: String, body: B) async throws -> sending T {
        guard let url = URL(string: baseURL + path) else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = "PATCH"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        request.httpBody = try encoder.encode(body)

        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Generic POST (Dictionary body)

    private func post<T: Decodable & Sendable>(
        _ path: String,
        body: [String: String?],
        explicitAuthToken: String? = nil,
        includeSessionHeader: Bool = false
    ) async throws -> sending T {
        guard let url = URL(string: baseURL + path) else { throw APIError.invalidURL }

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if includeSessionHeader {
            request.setValue(sessionId, forHTTPHeaderField: "X-Session-Id")
        }

        // Filter nil values and encode
        let filtered = body.compactMapValues { $0 }
        request.httpBody = try JSONSerialization.data(withJSONObject: filtered)

        if let explicitAuthToken {
            request.setValue("Bearer \(explicitAuthToken)", forHTTPHeaderField: "Authorization")
        } else if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Cache Cleanup

    private func cleanCacheIfNeeded() {
        guard responseCache.count > 100 else { return }
        let now = Date()
        responseCache = responseCache.filter { now.timeIntervalSince($0.value.timestamp) < 300 }
    }

    // MARK: - Feed

    /// Fetches the main Discover feed with optional sport, tag, and content-type filters.
    ///
    /// `mode` selects the backend feed contract (L2-207 / #1480): pass `"sports"`
    /// for the native Sports tab's fast path (`_score_sports_mode_futures` — a
    /// single top-sports-futures query, skipping the ~10-query editorial Discover
    /// pipeline). When nil, an unparameterized main-feed request is normalized to
    /// Discover server-side (`feed.py` Discover-default guard). Only the
    /// backend's allowlisted values are meaningful; any other string falls through
    /// to the server's default handling.
    func fetchFeed(
        sport: String? = nil,
        category: String? = nil,
        limit: Int = 50,
        offset: Int = 0,
        myTeamsOnly: Bool = false,
        includeFutures: Bool = true,
        includeEvents: Bool = true,
        eventPct: Double? = nil,
        mode: String? = nil,
        tags: [String]? = nil,
        edition: String? = nil,
        cacheTTL: TimeInterval? = 30,
        trace: (@Sendable (RequestTrace) -> Void)? = nil
    ) async throws -> FeedResponse {
        var q: [String: String] = [
            "limit": "\(limit)",
            "offset": "\(offset)",
        ]
        Self.addEdition(edition, to: &q)
        if let sport { q["sport"] = sport }
        if let category { q["category"] = category }
        if myTeamsOnly { q["my_teams_only"] = "true" }
        if !includeFutures { q["include_futures"] = "false" }
        if !includeEvents { q["include_events"] = "false" }
        if let eventPct { q["event_pct"] = String(eventPct) }
        if let mode { q["mode"] = mode }
        if let tags, !tags.isEmpty,
           let data = try? JSONSerialization.data(withJSONObject: tags),
           let str = String(data: data, encoding: .utf8) {
            q["tags"] = str
        }
        Self.addDiscoverMachinery252A(
            mode: mode,
            sport: sport,
            category: category,
            myTeamsOnly: myTeamsOnly,
            includeFutures: includeFutures,
            tags: tags,
            to: &q
        )
        return try await fetch("/api/feed", query: q, cacheTTL: cacheTTL, trace: trace)
    }

    /// #12288 (`252: A`) — 1.0.7 opts into the five machinery-built groupings on
    /// Discover (`machinery=1`), while 1.0.6 and older app versions never send
    /// `machinery=1` and keep receiving standalone markets untouched.
    static func addDiscoverMachinery252A(
        mode: String? = nil,
        sport: String? = nil,
        category: String? = nil,
        myTeamsOnly: Bool = false,
        includeFutures: Bool = true,
        tags: [String]? = nil,
        to q: inout [String: String]
    ) {
        let normalizedMode = mode?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard normalizedMode == nil || normalizedMode?.isEmpty == true || normalizedMode == "discover",
              sport == nil,
              category == nil,
              !myTeamsOnly,
              includeFutures,
              tags == nil || tags?.isEmpty == true
        else { return }
        q["machinery"] = "1"
    }

    /// #5102/#5105: an accepted edition token rides the query ONLY when there is
    /// one. A new opening or a manual replacement passes nil and the request is
    /// byte-identical to before; an empty token is treated as none, matching the
    /// server's own normalization. Being in `q`, it also partitions the response
    /// cache key, so a pinned page can never be served for an unpinned ask.
    static func addEdition(_ edition: String?, to q: inout [String: String]) {
        guard let edition, !edition.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        q["edition"] = edition
    }

    /// Fetch the offset-0 Discover feed AND persist its raw body as last-good for
    /// the current identity (#1465). The stale-while-revalidate path in
    /// `DiscoverViewModel` reads this back on the next cold launch to render a
    /// first card immediately. Only the offset-0 page is cached — pagination
    /// pages are transient. Persistence and network telemetry are best-effort and
    /// never block or fail the fetch. Non-offset-0 calls fall through to `fetchFeed`.
    func fetchFeedPersistingLastGood(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String? = nil,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult {
        guard offset == 0 else {
            // Pagination pages are transient and ungated — the principal signals are
            // irrelevant here, so report the neutral publish-always triple (empty
            // dispatch identity so `identityAtFetch == currentIdentity` at the gate).
            let r = try await fetchFeed(
                limit: limit, offset: offset, eventPct: eventPct, edition: edition, cacheTTL: cacheTTL)
            return DiscoverFeedFetchResult(
                response: r, identityAtFetch: currentFeedIdentity(),
                wasAuthenticated: false, expectedSignedIn: false)
        }

        var q: [String: String] = ["limit": "\(limit)", "offset": "0"]
        if let eventPct { q["event_pct"] = String(eventPct) }
        // The principal-resolving revalidation is the second request builder; an
        // accepted edition must ride here too or background revalidation of an
        // accepted deck silently asks for a fresh, unpinned order.
        Self.addEdition(edition, to: &q)
        Self.addDiscoverMachinery252A(to: &q)

        // Capture the identity at fetch time so a mid-flight account switch cannot
        // cause this response to be written under the WRONG namespace (L2-206 Item 2),
        // AND the signed-in-ness of that namespace so the store can be bound to the
        // request's real principal (L2-208 Item 1 / C67 P1).
        let identityAtFetch = currentFeedIdentity()
        let userIdAtFetch = feedCacheUserId
        // The expected feed namespace at dispatch (L2-210 Item 1 / C72): signed-in
        // when an optimistic-or-resolved `user:<id>` namespace is active. Bound into
        // the returned result so the view model can gate publication on the resolved
        // principal — a tokenless (anonymous) response arriving while this is `true`
        // is the returning-user race and must not paint over the personalized cache.
        let expectedSignedIn = (userIdAtFetch?.isEmpty == false)

        let result: (
            value: FeedResponse, raw: Data,
            authReadyMs: Double, networkMs: Double, decodeMs: Double,
            backendElapsedMs: Double?, cacheStatus: String?, responseBytes: Int,
            wasAuthenticated: Bool
        ) = try await fetchRaw("/api/feed", query: q)

        // Persist last-good OFF the first-card path (L2-206 Item 2): the decoded
        // value returns immediately so the view publishes a first card without
        // waiting on file I/O. This unstructured `Task` inherits the APIClient
        // actor's isolation, so it runs AFTER this method returns (never blocking
        // the caller) and serializes with `setFeedCacheIdentity`'s eviction: the
        // identity re-check plus eviction-on-switch guarantees a superseded
        // identity's bytes never persist (either the guard fails, or a later evict
        // removes them). Store time is reported for observability only.
        let raw = result.raw
        let net = result
        Task {
            let storeMs: Double?
            // Bind the store to WHO THE REQUEST AUTHENTICATED AS, not merely the
            // current cache namespace (L2-208 Item 1 / C67 P1): a tokenless
            // revalidation on the returning-user cold path must never overwrite
            // `user:<id>` last-good with an anonymous feed, and a mid-flight
            // identity change suppresses the store entirely.
            if Self.shouldPersistFeed(
                identityAtFetch: identityAtFetch,
                userIdAtFetch: userIdAtFetch,
                wasAuthenticated: net.wasAuthenticated,
                currentIdentity: currentFeedIdentity()
            ), Self.shouldStoreFeedAsLastGood(net.value) {
                let t0 = Date()
                feedCache.store(rawBody: raw, identity: identityAtFetch, storedAt: Date())
                launchFeedSeed = nil
                storeMs = Date().timeIntervalSince(t0) * 1000
            } else {
                storeMs = nil
            }
            AnalyticsService.trackDiscoverFeedNetwork(
                networkMs: net.networkMs,
                decodeMs: net.decodeMs,
                itemCount: net.value.items.count,
                authReadyMs: net.authReadyMs,
                backendElapsedMs: net.backendElapsedMs,
                responseBytes: net.responseBytes,
                cacheStatus: net.cacheStatus,
                cacheStoreMs: storeMs
            )
        }
        return DiscoverFeedFetchResult(
            response: result.value,
            identityAtFetch: identityAtFetch,
            wasAuthenticated: result.wasAuthenticated,
            expectedSignedIn: expectedSignedIn
        )
    }

    /// Started before synchronous app bootstrap, on this actor rather than the
    /// main actor. It prepares data only: Discover still admits the seed through
    /// its current identity/credential and renderability gates.
    func prepareLastGoodFeedForLaunch() {
        guard launchFeedSeed == nil else { return }
        let identity = currentFeedIdentity()
        launchFeedSeed = (identity, feedCache.load(identity: identity))
    }

    /// Read the last-good Discover payload for the current identity (#1465), or
    /// nil when none exists. Fails closed on any corrupt/foreign entry.
    func loadLastGoodFeed() -> CachedDiscoverFeed? {
        let identity = currentFeedIdentity()
        defer { launchFeedSeed = nil }
        if let seed = launchFeedSeed, seed.identity == identity {
            return seed.payload
        }
        return feedCache.load(identity: identity)
    }

    // MARK: - Grouped Futures Feed

    /// Fetches grouped futures cards for deduplicated market browsing.
    func fetchGroupedFeed(limit: Int = 20, offset: Int = 0) async throws -> GroupedFeedResponse {
        let q: [String: String] = [
            "limit": "\(limit)",
            "offset": "\(offset)",
        ]
        return try await fetch("/api/futures/grouped-feed", query: q, cacheTTL: 60)
    }

    /// Fetches one local calendar day's Sports tab feed on demand (#14515 / Ruling 584: B & 593).
    func fetchSportsDayFeed(
        day: String,
        timezone: String,
        utcOffsetMinutes: Int,
        sport: String? = nil,
        cacheTTL: TimeInterval? = 60
    ) async throws -> SportsDayFeedResponse {
        var q: [String: String] = [
            "day": day,
            "tz": timezone,
            "tz_offset_minutes": "\(utcOffsetMinutes)",
        ]
        if let sport, !sport.isEmpty {
            q["sport"] = sport
        }
        return try await fetch("/api/feed/sports-day", query: q, cacheTTL: cacheTTL)
    }

    // MARK: - Event Detail

    /// Fetches a game or event detail page by backend event ID.
    func fetchEvent(id: Int) async throws -> EventDetail {
        return try await fetch("/api/events/\(id)", cacheTTL: 15)
    }

    /// #10090 — a kit-only clock exchange (`EventDetailViewModel`'s periodic
    /// read): a fresh detail read that fills no cache and returns nothing, so
    /// the page it runs beside reads and shows exactly what it would without it.
    func clockExchange(eventId: Int) async throws {
        let _: ClockExchange.Ignored = try await fetch("/api/events/\(eventId)", requiresNetwork: true,
                                                        revalidationQuery: ["fresh": "true"])
    }

    /// Revision-triggered rereads leave the device and refresh its normal cache.
    /// The caller still validates server revisions before adopting the response.
    func fetchFreshEvent(id: Int) async throws -> EventDetail {
        try await fetch("/api/events/\(id)", cacheTTL: 15, requiresNetwork: true,
                        revalidationQuery: ["fresh": "true"])
    }

    /// Fetches cached line movement analysis and explanation for an event.
    func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
        return try await fetch("/api/events/\(eventId)/line-movement", cacheTTL: 900)
    }

    // MARK: - Event History

    /// Fetches win-probability history for an event over the requested trailing window.
    func fetchEventHistory(id: Int, hours: Int = 24) async throws -> EventHistoryResponse {
        try await fetchEventHistory(id: id, hours: hours, range: nil)
    }

    func fetchEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
        var query: [String: String] = ["hours": "\(hours)"]
        if let range, !range.isEmpty {
            query["range"] = range
        }
        return try await fetch("/api/events/\(id)/history", query: query, cacheTTL: 60,
                               sharesPendingRead: true)
    }

    func fetchFreshEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
        try await fetchFreshEventHistory(id: id, hours: hours, range: nil)
    }

    func fetchFreshEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
        var query: [String: String] = ["hours": "\(hours)"]
        if let range, !range.isEmpty {
            query["range"] = range
        }
        return try await fetch("/api/events/\(id)/history", query: query,
                               cacheTTL: 60, requiresNetwork: true, revalidationQuery: ["fresh": "true"])
    }

    /// #4974 — a finished game's recorded probability checkpoints. Transport only:
    /// no TTL, and every read leaves the device (the server sends `max-age=60`, so
    /// a URLCache hit could hand back a body from before the game was recorded).
    /// Whether the body may be drawn is `PublicationJourney4974.adopt`'s call, and
    /// a result for a page the reader has left is the caller's to drop.
    func fetchEventPublications(id: Int) async throws -> PublicationCheckpointsResponse {
        try await fetch("/api/events/\(id)/publications", requiresNetwork: true)
    }

    // MARK: - Related Futures

    /// Fetches season futures and related markets attached to an event detail page.
    func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
        return try await fetch("/api/events/\(eventId)/related-futures", cacheTTL: 60)
    }

    // MARK: - Team Progression (Championship Path)

    /// Fetches championship-path progression data for teams in a specific event.
    func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
        return try await fetch("/api/events/\(eventId)/team-progression", cacheTTL: 120)
    }

    // MARK: - Game Markets (Player Props, Spreads, Totals)

    /// Fetches linked prediction markets, props, spreads, and totals for an event.
    func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
        return try await fetch("/api/events/\(eventId)/game-markets", cacheTTL: 60)
    }

    /// Stream invalidations must read the authoritative full projection.
    func fetchFreshGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
        try await fetch("/api/events/\(eventId)/game-markets", requiresNetwork: true,
                        revalidationQuery: ["fresh": "true"])
    }

    // MARK: - Search

    /// Searches event pages by text query, with optional sport scoping and pagination.
    func fetchSearch(
        query: String,
        sport: String? = nil,
        page: Int = 1,
        requiresNetwork: Bool = false
    ) async throws -> SearchResponse {
        var q: [String: String] = ["q": query, "page": "\(page)"]
        if let sport { q["sport"] = sport }
        if requiresNetwork {
            return try await fetch("/api/events/search", query: q, requiresNetwork: true)
        }
        return try await fetch("/api/events/search", query: q)
    }

    // MARK: - Typeahead

    /// Fetches lightweight search suggestions for the current query text.
    func fetchTypeahead(query: String) async throws -> TypeaheadResponse {
        return try await fetch("/api/events/typeahead", query: ["q": query])
    }

    /// Fetches lightweight catalog title completions while typing from two characters (`840: D`).
    func fetchSearchCompletions(query: String) async throws -> SearchCompletionsResponse840D {
        return try await fetch("/api/events/search/completions", query: ["q": query])
    }

    /// Fetches cached trending search suggestions for the search UI.
    func fetchTrendingSearches() async throws -> TrendingSearchesResponse {
        return try await fetch("/api/events/search/trending", cacheTTL: 300)
    }

    /// Fetches live search suggestions (live/upcoming games and major championship subjects).
    func fetchSearchSuggestions() async throws -> SearchSuggestionsResponse212A {
        return try await fetch("/api/events/search-suggestions", cacheTTL: 120)
    }

    // MARK: - Team Page

    /// Fetches the team page summary, events, and market context by team slug.
    func fetchTeamPage(slug: String, requiresNetwork: Bool = false) async throws -> TeamPageResponse {
        return try await fetch("/api/teams/\(slug)", requiresNetwork: requiresNetwork)
    }

    /// Fresh projections of already-painted cards. No editorial feed-cache read.
    func fetchDiscoverPriceCards(eventIds: [Int], marketIds: [Int]) async throws -> DiscoverPriceCards {
        return try await fetch("/api/feed/price-cards", query: [
            "event_ids": eventIds.map(String.init).joined(separator: ","),
            "market_ids": marketIds.map(String.init).joined(separator: ",")
        ], requiresNetwork: true)
    }

    // MARK: - Futures Detail

    /// Fetches a futures market detail page by backend market ID.
    func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail {
        return try await fetchFuturesDetail(id: id, representation: .source)
    }

    /// #9387 — `representation: .verifiedTitle` asks for one current number per
    /// outcome across venues that provably ask the same title question; the
    /// response says which mode it actually served. `.source` sends no parameter,
    /// so the default request is byte-for-byte what it was.
    func fetchFuturesDetail(id: Int, representation: FuturesRepresentation) async throws -> FuturesMarketDetail {
        return try await fetch("/api/futures/\(id)", query: Self.representationQuery(representation),
                               requiresNetwork: true, revalidationQuery: ["fresh": "true"])
    }

    /// Fetches outcome probability history for a futures market.
    /// #683 — `fullRange` adds `range=full`: the server reads the question's whole
    /// recovered history and treats `hours` as a floor. Off by default, so every
    /// other request is byte-for-byte what it was.
    func fetchProbabilityTimeline(marketId: Int, top: Int = 50, hours: Int = 168,
                                  representation: FuturesRepresentation = .source,
                                  fullRange: Bool = false,
                                  fresh: Bool = true) async throws -> ProbabilityTimelineResponse {
        return try await fetch("/api/futures/\(marketId)/probability-timeline", query: [
            "top": "\(top)",
            "hours": "\(hours)",
        ].merging(Self.representationQuery(representation)) { current, _ in current }
            .merging(EvolutionFullRange.query(fullRange: fullRange)) { current, _ in current },
            requiresNetwork: true, revalidationQuery: fresh ? ["fresh": "true"] : [:])
    }

    /// #10244 — a futures market's own `/history`: per outcome, the de-vigged
    /// consensus the source page draws. The verified title chart draws these lines
    /// instead of the timeline's, whose sportsbook line medians raw prices.
    func fetchFuturesHistory(marketId: Int, hours: Int, topN: Int = 50,
                             fullRange: Bool = false,
                             fresh: Bool = true) async throws -> FuturesHistoryResponse {
        return try await fetch("/api/futures/\(marketId)/history", query: [
            "hours": "\(hours)",
            "top_n": "\(topN)",
        ].merging(EvolutionFullRange.query(fullRange: fullRange)) { current, _ in current },
            requiresNetwork: true, revalidationQuery: fresh ? ["fresh": "true"] : [:])
    }

    /// The opt-in is a query parameter only when it is not the default.
    nonisolated static func representationQuery(_ representation: FuturesRepresentation) -> [String: String] {
        representation == .source ? [:] : ["representation": representation.rawValue]
    }

    // MARK: - EI Rankings

    /// Fetches event importance rankings, optionally scoped to one sport.
    func fetchEIRankings(sport: String? = nil, limit: Int = 25) async throws -> EIRankingsResponse {
        var q: [String: String] = ["limit": "\(limit)"]
        if let sport { q["sport"] = sport }
        return try await fetch("/api/events/ei-rankings", query: q)
    }

    // MARK: - Faceted Search

    /// Fetches browseable event results filtered by tags and date range.
    func fetchFacetedEvents(tags: [String] = [], page: Int = 1, days: Int = 14) async throws -> FacetedEventsResponse {
        var q: [String: String] = [
            "page": "\(page)",
            "per_page": "20",
            "days": "\(days)",
        ]
        if !tags.isEmpty, let json = try? JSONSerialization.data(withJSONObject: tags),
           let str = String(data: json, encoding: .utf8) {
            q["tags"] = str
        }
        return try await fetch("/api/events/faceted", query: q, cacheTTL: 30)
    }

    /// Fetches browseable futures results filtered by tags, with optional sort order.
    func fetchFacetedFutures(tags: [String] = [], page: Int = 1, search: String? = nil, sort: String? = nil) async throws -> FacetedFuturesResponse {
        var q: [String: String] = [
            "page": "\(page)",
            "per_page": "20",
        ]
        if !tags.isEmpty, let json = try? JSONSerialization.data(withJSONObject: tags),
           let str = String(data: json, encoding: .utf8) {
            q["tags"] = str
        }
        if let search, !search.isEmpty {
            q["q"] = search
        }
        if let sort, !sort.isEmpty {
            q["sort"] = sort
        }
        return try await fetch("/api/futures/faceted", query: q, cacheTTL: 30)
    }

    /// Fetches futures markets with the biggest probability changes in the last N hours.
    func fetchFuturesMovers(hours: Int = 24, limit: Int = 10) async throws -> FuturesMoversResponse {
        return try await fetch("/api/futures/movers", query: [
            "hours": "\(hours)",
            "limit": "\(limit)",
        ], cacheTTL: 60)
    }

    // MARK: - Auth

    /// Builds the JSON payload sent to `POST /api/auth/apple`.
    nonisolated static func appleSignInRequestBody(
        idToken: String,
        firstName: String?,
        lastName: String?,
        authorizationCode: String?
    ) -> [String: String?] {
        [
            "id_token": idToken,
            "authorization_code": authorizationCode,
            "first_name": firstName,
            "last_name": lastName,
        ]
    }

    /// Exchanges an Apple identity token for a Bain Luck backend session.
    func signInWithApple(
        idToken: String,
        firstName: String?,
        lastName: String?,
        authorizationCode: String? = nil
    ) async throws -> AppleAuthResponse {
        return try await post(
            "/api/auth/apple",
            body: Self.appleSignInRequestBody(
                idToken: idToken,
                firstName: firstName,
                lastName: lastName,
                authorizationCode: authorizationCode
            )
        )
    }

    // MARK: - Weather

    /// Fetches featured weather prediction markets for the weather dashboard.
    func fetchWeatherFeatured() async throws -> [WeatherFeaturedItem] {
        return try await fetch("/api/weather/featured", cacheTTL: 120)
    }

    /// Fetches supported cities and regions for weather market browsing.
    func fetchWeatherCities() async throws -> [WeatherCity] {
        return try await fetch("/api/weather/cities", cacheTTL: 120)
    }

    // MARK: - Economics

    /// Fetches grouped economics markets for the economics dashboard.
    func fetchEconomics() async throws -> EconomicsResponse {
        return try await fetch("/api/economics", cacheTTL: 120)
    }

    // MARK: - Politics

    /// Fetches grouped politics markets for the politics dashboard.
    func fetchPolitics() async throws -> PoliticsResponse {
        return try await fetch("/api/politics", cacheTTL: 120)
    }

    // MARK: - Entertainment

    /// Fetches grouped entertainment markets for the entertainment dashboard.
    func fetchEntertainment() async throws -> EntertainmentResponse {
        return try await fetch("/api/entertainment", cacheTTL: 120)
    }

    // MARK: - League Markets

    /// Fetches league-level futures, standings, and market sections by sport key.
    func fetchLeagueMarkets(sportKey: String) async throws -> LeagueMarketsResponse {
        return try await fetch("/api/leagues/\(sportKey)", cacheTTL: 120)
    }

    // MARK: - Auth

    /// Exchanges a Google access token for a Bain Luck backend session.
    func signInWithGoogle(accessToken: String) async throws -> AppleAuthResponse {
        return try await post("/api/auth/google-access-token", body: [
            "access_token": accessToken,
        ])
    }

    /// Fetches the currently authenticated user's profile.
    func fetchProfile() async throws -> AuthUser {
        return try await fetch("/api/auth/me")
    }

    /// Checks whether the current session is authenticated.
    func fetchAuthStatus() async throws -> AuthStatusResponse {
        return try await fetch("/api/auth/status")
    }

    struct AccountDeletionRequest15370: Encodable, Sendable {
        let authorizationCode: String?
        let manualIfMissing: Bool

        private enum CodingKeys: String, CodingKey {
            case authorizationCode
            case manualIfMissing
        }

        func encode(to encoder: Encoder) throws {
            var container = encoder.container(keyedBy: CodingKeys.self)
            try container.encode(authorizationCode, forKey: .authorizationCode)
            try container.encode(manualIfMissing, forKey: .manualIfMissing)
        }
    }

    /// Deletes the currently authenticated user's account and all associated data.
    ///
    /// Calls `POST /api/auth/me/deletion` with optional Sign in with Apple
    /// `authorization_code` and `manual_if_missing`. Falls back to the legacy
    /// `DELETE /api/auth/me` route only on `404`/`405` so deletion works against
    /// servers that have not deployed `POST /api/auth/me/deletion` yet.
    func deleteAccount(
        authorizationCode: String? = nil,
        manualIfMissing: Bool = false
    ) async throws -> [String: String] {
        do {
            return try await postEncodable(
                "/api/auth/me/deletion",
                body: AccountDeletionRequest15370(
                    authorizationCode: authorizationCode,
                    manualIfMissing: manualIfMissing
                )
            )
        } catch APIError.httpError(statusCode: let code, _) where code == 404 || code == 405 {
            return try await delete("/api/auth/me")
        }
    }

    // MARK: - Onboarding

    /// Searches teams near a location during onboarding.
    func searchTeamsByLocation(query: String) async throws -> [TeamSearchResult] {
        return try await fetch("/api/me/teams/by-location", query: ["q": query])
    }

    /// Searches teams by name during onboarding and preference editing.
    func searchTeams(query: String) async throws -> [TeamSearchResult] {
        return try await fetch("/api/me/teams/search", query: ["q": query])
    }

    /// Submits onboarding preferences and favorite teams for the current user.
    func submitOnboarding(_ submission: OnboardingSubmission) async throws -> OnboardingResponse {
        return try await postEncodable("/api/me/onboarding", body: submission)
    }

    // MARK: - Preferences

    /// Fetches saved user preferences, favorite teams, and sport affinities.
    func fetchPreferences() async throws -> PreferencesResponse {
        return try await fetch("/api/me/preferences")
    }

    /// Adds a favorite-team relation for the signed-in user (`POST /api/me/favorites`).
    func addFavorite(teamId: Int, relationType: String = "follow") async throws -> StatusResponse {
        let body = AddFavoriteRequest(teamId: teamId, relationType: relationType)
        return try await postEncodable("/api/me/favorites", body: body)
    }

    /// Removes a favorite-team relation from the current user's preferences.
    func removeFavorite(teamId: Int, relationType: String) async throws -> StatusResponse {
        return try await delete("/api/me/favorites/\(teamId)", query: ["relation_type": relationType])
    }

    /// Updates per-sport affinity weights used for personalization.
    func updateSportAffinities(_ affinities: [String: Double]) async throws -> StatusResponse {
        let body = SportAffinitiesUpdate(sportAffinities: affinities)
        return try await putEncodable("/api/me/preferences/sport-affinities", body: body)
    }

    /// Updates the authenticated user's Morning Digest push preference.
    func updatePushPreferences(morningDigest: Bool) async throws -> UpdatePushPreferencesResponse {
        let body = UpdatePushPreferencesRequest(morningDigest: morningDigest)
        return try await patchEncodable("/api/me/preferences/push", body: body)
    }

    // MARK: - Pins

    /// Fetches the current user's pinned events and futures.
    func fetchPins() async throws -> PinsResponse {
        return try await fetch("/api/me/pins")
    }

    // MARK: - Team Futures

    /// Fetches futures related to the current user's favorite teams.
    func fetchMyTeamFutures(limit: Int = 100) async throws -> TeamFuturesResponse {
        return try await fetch("/api/me/team-futures", query: ["limit": "\(limit)"], cacheTTL: 300)
    }

    // MARK: - Championship Grids

    /// Fetches a championship-grid page by playoff or league slug.
    func fetchChampionshipGrid(slug: String) async throws -> ChampionshipGridResponse {
        return try await fetch("/api/playoffs/\(slug)", cacheTTL: 300)
    }

    // MARK: - Tournament hubs

    /// #9652 / #12288 (`252: A`): publication state/revision and cards come from one
    /// fresh read; in 1.0.7 the client owner-only gate on `machinery-*` pages is removed
    /// so any 1.0.7 reader can open served machinery groupings.
    func fetchContainerHub(slug: String) async throws -> ContainerHubResponse {
        return try await fetch(ContainerHubService.path(for: slug), requiresNetwork: true)
    }

    /// #12288: Fetches the four machinery-built groupings ONLY when `user` is Alex
    /// AND the owner-only Preferences switch is turned `on`. Public, signed-out, and
    /// switched-off callers return `[]` immediately with zero network requests.
    func fetchMachineryPreview(user: AuthUser?) async throws -> [MachineryPreviewEntry] {
        guard GroupingMachineryGate12288.canAccessMachinery(user: user) else {
            return []
        }
        let response: MachineryPreviewResponse = try await fetch(
            "/api/containers/preview/machinery",
            requiresNetwork: true
        )
        return response.items
    }

    /// #14353: Fetches the owner's today Keep/Kill verdicts for proposed machinery groupings.
    /// Public, signed-out, and switched-off callers return `[:]` with zero network requests.
    func fetchMachineryProposalFeedback(user: AuthUser?) async throws -> [String: MachineryProposalVerdict14353] {
        guard GroupingMachineryGate12288.canAccessMachinery(user: user) else {
            return [:]
        }
        let response: MachineryProposalFeedbackListResponse14353 = try await fetch(
            "/api/admin/ranking-judgments/machinery-proposals",
            requiresNetwork: true
        )
        return response.todayVerdicts
    }

    /// #14353: Records one owner Keep/Kill verdict for a proposed machinery grouping.
    func submitMachineryProposalFeedback(
        _ submission: MachineryProposalFeedbackSubmission14353,
        user: AuthUser?
    ) async throws -> MachineryProposalVerdict14353 {
        guard GroupingMachineryGate12288.canAccessMachinery(user: user) else {
            throw APIError.httpError(statusCode: 403, body: nil)
        }
        let saved: MachineryProposalFeedbackSaveResponse14353 = try await postEncodable(
            "/api/admin/ranking-judgments/machinery-proposals",
            body: submission
        )
        return saved.asVerdict
    }

    /// Theme cursors are positions within their exact published revision.
    func fetchContainerHub(slug: String, cursor: String, revision: Int, limit: Int) async throws -> ContainerHubResponse {
        guard revision > 0, ContainerHubPage.validCursor(cursor), (1...100).contains(limit) else { throw APIError.invalidURL }
        return try await fetch(ContainerHubService.path(for: slug),
            query: ["cursor": cursor, "revision": String(revision), "limit": String(limit)], requiresNetwork: true)
    }

    /// #12901: Compact NFL week deferred-market continuation (`market_cursor` / `market_revision` / `market_limit`),
    /// honouring `page.nextUrl` (and matching `fetchContainerHub(slug:)`'s `include_children` scope).
    func fetchContainerHubMarketPage(
        slug: String,
        cursor: String,
        revision: Int,
        limit: Int,
        nextUrl: String? = nil
    ) async throws -> ContainerHubResponse {
        let req = try ContainerHubService.marketContinuationRequest(
            slug: slug,
            cursor: cursor,
            revision: revision,
            limit: limit,
            nextUrl: nextUrl
        )
        return try await fetch(req.path, query: req.query, requiresNetwork: true)
    }

    /// #9653: optional Browse discovery always revalidates publication/flags.
    /// No local TTL or last-good fallback may restore a revoked entry.
    func fetchContainerDiscovery(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
        try await fetch(ContainerDiscoveryRequest.path, query: request.query, requiresNetwork: true)
    }

    /// 496: A — lightweight public curated sets list (`GET /api/containers/sets`)
    /// so Browse and Search empty-state do not fetch an 80-item Discover feed.
    func fetchPublicSets(limit: Int = 50) async throws -> ContainerPublicSetsResponse {
        try await fetch("/api/containers/sets", query: ["limit": "\(limit)"], requiresNetwork: true)
    }

    /// NOW 2.3 (#16165) — live owner-kept question-kind collections (`GET /api/containers/live-sets`).
    func fetchLiveKeptCollections() async throws -> LiveSetsEnvelope16165 {
        try await fetch("/api/containers/live-sets", requiresNetwork: true)
    }

    // MARK: - Paired-Metric Award & Stage Cards (#12577 / #12849)

    private nonisolated struct PairedMetricByMarketEnvelope: Decodable {
        let set: PairedMetricSet?
    }

    private nonisolated struct PairedMetricCeremonyEnvelope: Decodable {
        let sets: [PairedMetricSet]?
    }

    /// Fetches the server-hydrated paired-metric set (`Nominated %` + `Wins %`) for a category market,
    /// or `nil` when the market is not part of a paired award/stage category.
    func fetchPairedMetricByMarket(marketId: Int) async throws -> PairedMetricSet? {
        guard marketId > 0 else { return nil }
        let env: PairedMetricByMarketEnvelope = try await fetch(
            "/api/paired-metrics/by-market/\(marketId)",
            cacheTTL: 60
        )
        guard let set = env.set, !set.entries.isEmpty else { return nil }
        return set
    }

    /// Fetches all server-hydrated paired-metric sets for a ceremony (e.g. `"oscars"`).
    func fetchPairedMetrics(ceremony: String) async throws -> [PairedMetricSet] {
        let env: PairedMetricCeremonyEnvelope = try await fetch(
            "/api/paired-metrics",
            query: ["ceremony": ceremony],
            cacheTTL: 60
        )
        return (env.sets ?? []).filter { !$0.entries.isEmpty }
    }

    /// Fetches a registered tournament hub (`us-open`, …) — the same payload the
    /// web hub page renders.
    ///
    /// A 60-second TTL, not the 300 the other slug-keyed pages use: while a
    /// tournament is being played this response carries live match state, and a
    /// five-minute-old "4th Set" is a lie the phone tells for four minutes.
    func fetchTournamentHub(slug: String) async throws -> TournamentHubResponse {
        return try await fetch("/api/tournaments/\(slug)", cacheTTL: 60)
    }

    // MARK: - Golf

    /// Fetches golf landing-page markets and tournament summaries.
    func fetchGolfLanding() async throws -> GolfLandingResponse {
        return try await fetch("/api/golf", cacheTTL: 120)
    }

    /// Fetches the live golf leaderboard and win probabilities for a tour.
    func fetchGolfLeaderboard(tour: String = "pga") async throws -> GolfLeaderboardResponse {
        return try await fetch("/api/golf/leaderboard", query: ["tour": tour], cacheTTL: 30)
    }

    /// Fetches one golf tournament and its field (#1471).
    ///
    /// ⚠️ **NOT `fetchTournamentHub`.** That calls `/api/tournaments/{slug}`,
    /// the registered *tennis* hub, which 404s on every golf slug — the
    /// "Couldn't load Biltmore Championship Asheville" Alex hit on 2026-09-16.
    /// See `GolfTournamentDetailResponse` for the measurement.
    ///
    /// 60s rather than the landing page's 120s: the field's probabilities move
    /// during a round, and this is the screen a reader stays on to watch them.
    func fetchGolfTournament(slug: String) async throws -> GolfTournamentDetailResponse {
        return try await fetch("/api/golf/tournaments/\(slug)", cacheTTL: 60)
    }

    /// Fetches the blended, field-normalized probability history for a golf tournament (#13426).
    func fetchGolfTournamentProbabilityTimeline(
        slug: String,
        top: Int = 20,
        hours: Int = 168,
        fullRange: Bool = false
    ) async throws -> ProbabilityTimelineResponse {
        let query = [
            "top": "\(top)",
            "hours": "\(hours)",
        ].merging(EvolutionFullRange.query(fullRange: fullRange)) { current, _ in current }
        return try await fetch(
            "/api/golf/tournaments/\(slug)/probability-timeline",
            query: query,
            requiresNetwork: true,
            revalidationQuery: ["fresh": "true"]
        )
    }

    /// One event concept — the JSON behind the web's `/event/<domain>/<slug>`
    /// page (#6667). The key is percent-encoded by `ConceptKey.apiPath`.
    ///
    /// 60s, matching the server's own primary TTL for this tier
    /// (`event_concept_cache`): asking sooner returns the same bytes.
    func fetchEventConcept(key: String) async throws -> EventConceptResponse {
        guard let parsed = ConceptKey(key) else { throw APIError.invalidURL }
        return try await fetch(parsed.apiPath, cacheTTL: 60)
    }

    /// Pins an event or futures market for the current user.
    func addPin(type: String, id: Int) async throws -> StatusResponse {
        return try await postEncodable("/api/me/pins", body: PinRequest(pinType: type, targetId: id))
    }

    /// Removes an event or futures-market pin for the current user.
    func removePin(type: String, id: Int) async throws -> StatusResponse {
        return try await delete("/api/me/pins/\(type)/\(id)")
    }

    // MARK: - Predictions

    /// Submits a Higher/Lower prediction for a Discover market.
    func submitPrediction(_ body: PredictionRequest) async throws -> StatusResponse {
        return try await postEncodable("/api/predictions", body: body)
    }

    /// Fetches summary prediction stats for the current session or user.
    func fetchPredictionStats() async throws -> PredictionStats {
        return try await fetch("/api/predictions/stats")
    }

    /// Fetches detailed prediction performance stats for the stats screen.
    func fetchDetailedPredictionStats() async throws -> DetailedPredictionStats {
        return try await fetch("/api/predictions/detailed-stats")
    }

    /// Fetches recently resolved predictions for result review.
    func fetchResolutions() async throws -> ResolutionsResponse {
        return try await fetch("/api/predictions/resolutions")
    }

    /// Records a Discover card interaction for feed personalization.
    /// Native Discover stamps 'user' at source via X-Discover-Provenance (ruling: native Discover is user, Play is play, never infer from surface after receipt).
    ///
    /// The one choke point every interaction POST goes through, which is why the
    /// rig's suppression is HERE and not at the four call sites
    /// (`DiscoverView.recordInteraction` ×3, `ShareInstrumentation`): a fifth
    /// call site added later is covered without anyone remembering to cover it.
    /// See `LaunchRig.suppressesInteractionUpload` for why a tap-driven test must
    /// not mint personalization rows.
    func recordDiscoverInteraction(_ event: DiscoverInteractionEvent) async throws -> StatusResponse {
        if LaunchRig.suppressesInteractionUpload() { return StatusResponse.suppressedByLaunchRig }
        return try await postEncodableWithProvenance("/api/feed/interactions", body: DiscoverInteractionRequest(interactions: [event]), provenance: "user")
    }

    private func postEncodableWithProvenance<B: Encodable & Sendable, T: Decodable & Sendable>(
        _ path: String,
        body: B,
        provenance: String
    ) async throws -> sending T {
        guard let url = URL(string: baseURL + path) else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(sessionId, forHTTPHeaderField: "x-session-id")
        request.setValue(provenance, forHTTPHeaderField: "X-Discover-Provenance")
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        request.httpBody = try encoder.encode(body)
        if let provider = authTokenProvider, let token = await provider() {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            let body = String(data: data, encoding: .utf8)
            throw APIError.httpError(statusCode: http.statusCode, body: body)
        }
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    // MARK: - Admin Discover Labeling

    /// Fetches the admin Discover labeling queue used by native labeling tools.
    /// When `reviewer` is "native" and the request carries a Bearer token, the
    /// server resolves the reviewer to the authenticated admin's email so
    /// reviewed state persists across devices.
    func fetchDiscoverLabelingFeed(reviewer: String = "native", secret: String? = nil, offset: Int = 0, limit: Int = 100) async throws -> DiscoverLabelingFeedResponse {
        var query = [
            "limit": String(limit),
            "offset": String(offset),
            "reviewer": reviewer,
            "reviewed_surface": "native_discover",
        ]
        if let secret, !secret.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            query["secret"] = secret
        }
        return try await fetch(
            "/api/admin/ranking-judgments/candidates",
            query: query,
            cacheTTL: nil
        )
    }

    /// Records a native admin ranking judgment for one Discover card.
    func submitRankingJudgment(_ body: RankingJudgmentRequest) async throws -> RankingJudgmentResponse {
        return try await postEncodable("/api/admin/ranking-judgments", body: body)
    }

    /// Removes one judgment — the write half of "undo last vote" (#2060 item 3).
    ///
    /// The local pointer rewind was never the undo; it left the row in the gold
    /// set and let the next submit write a SECOND row for the same card. This is
    /// the same endpoint the web ReviewTab's `u` shortcut has always used.
    func deleteRankingJudgment(id: Int) async throws -> RankingJudgmentDeleteResponse {
        return try await delete("/api/admin/ranking-judgments/\(id)")
    }

    /// Gold-set progress: today vs the daily target, total vs 250, and day spread.
    ///
    /// Its own endpoint rather than `/coverage`, which pulls every judgment row
    /// into Python plus a 200-row query per stratum — correct for a dashboard,
    /// far too heavy for a header that redraws after every vote.
    func fetchLabelingProgress(reviewer: String? = nil) async throws -> LabelingProgress {
        var query: [String: String] = [:]
        if let reviewer, reviewer != "native", !reviewer.isEmpty {
            query["reviewer"] = reviewer
        }
        return try await fetch(
            "/api/admin/ranking-judgments/progress",
            query: query,
            cacheTTL: nil
        )
    }

    // MARK: - Listed Labeler Access & Daily Labeling (#14562)

    /// Resolves whether the signed-in account is listed as `labeler`, `admin`, or `owner`.
    /// Unlisted reader accounts receive HTTP 403 from the server.
    func fetchMyAccessLevel14562() async throws -> AccessLevelMeResponse14562 {
        return try await fetch(
            "/api/admin/access-levels/me",
            cacheTTL: nil
        )
    }

    /// Lists today's daily Discover labeling batch and allowed 506: A batches (#14562).
    func fetchUnifiedLabelBatches14562(grader: String? = nil, searchesLeft: Int? = nil) async throws -> UnifiedBatchListResponse14562 {
        var query = ["cu_inbox": "1"]
        if let searchesLeft {
            query[searchesLeft > 0 ? "waiting_links" : "finished_links"] = "searches"
        }
        if let grader, !grader.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            query["grader"] = grader
        }
        return try await fetch(
            "/api/admin/ranking/label/batches",
            query: query,
            cacheTTL: nil,
            requiresNetwork: true
        )
    }

    /// Fetches instructions, worked examples, and unanswered cards for one #14562 / 506: A batch.
    func fetchUnifiedLabelBatch14562(
        batchId: String,
        grader: String? = nil,
        includeCompleted: Bool = false
    ) async throws -> UnifiedBatchDetailResponse14562 {
        let escaped = batchId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? batchId
        var query: [String: String] = [:]
        if let grader, !grader.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            query["grader"] = grader
        }
        if includeCompleted {
            query["include_completed"] = "true"
        }
        return try await fetch(
            "/api/admin/ranking/label/batch/\(escaped)",
            query: query,
            cacheTTL: nil,
            requiresNetwork: true
        )
    }

    /// Saves one Keep / Fix / Drop (or comparison / claim check) answer to `/api/admin/ranking/label/answers`.
    func submitUnifiedLabelAnswer14562(_ body: UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562 {
        return try await postEncodable("/api/admin/ranking/label/answers", body: body)
    }

    func fetchLabelAssignmentSummary(batchId: String) async throws -> LabelAssignmentSummary {
        try await fetch("/api/admin/ranking/label/summary", query: ["batch_id": batchId],
                        cacheTTL: nil, requiresNetwork: true)
    }

    // Drawing a round is an explicit owner action. The counts read never draws a card.
    private static let discoverRoundPath = "/api/admin/ranking-judgments/discover-round"

    func fetchOwnerDiscoverRound() async throws -> OwnerDiscoverRound {
        try await fetch(Self.discoverRoundPath, requiresNetwork: true)
    }

    func fetchOwnerDiscoverCounts() async throws -> OwnerDiscoverCounts {
        try await fetch(Self.discoverRoundPath + "/counts", requiresNetwork: true)
    }

    func gradeOwnerDiscoverCard(_ grade: OwnerDiscoverGrade) async throws -> OwnerDiscoverReceipt {
        try await postEncodable(Self.discoverRoundPath, body: grade)
    }

    /// The owner's existing Search grading deck. This call never sends a query.
    func fetchOwnerSearchSet() async throws -> OwnerSearchSet {
        try await fetch("/api/admin/ranking/search-eval", cacheTTL: nil, requiresNetwork: true)
    }

    func gradeOwnerSearch(_ grade: OwnerSearchGrade) async throws -> OwnerSearchReceipt {
        try await postEncodable("/api/admin/ranking/search-eval/grade", body: grade)
    }

    /// Personal progress must never come from a previous account's local cache.
    func fetchLabelReviewProgress() async throws -> LabelReviewProgress {
        try await fetch("/api/admin/ranking/label/progress", cacheTTL: nil, requiresNetwork: true)
    }

    func saveLabelPlan(_ request: LabelPlanRequest) async throws -> LabelTermsResponse {
        try await submitPrivateLabelUpdate("/api/admin/ranking/label/plan", request)
    }

    func confirmLabelCatch(_ request: LabelCatchRequest) async throws -> LabelTermsResponse {
        try await submitPrivateLabelUpdate("/api/admin/ranking/label/catch", request)
    }

    private func submitPrivateLabelUpdate<Body: Encodable & Sendable>(
        _ path: String, _ body: Body
    ) async throws -> LabelTermsResponse {
        do {
            return try await postEncodable(path, body: body)
        } catch APIError.httpError(let code, _) {
            throw APIError.httpError(statusCode: code, body: nil)
        } catch {
            throw URLError(.badServerResponse)
        }
    }

    func recordLabelBalancePaid(_ receipt: LabelSettlementRequest) async throws -> LabelSettlementResponse {
        try await postEncodable("/api/admin/ranking/label/paid", body: receipt)
    }

    // MARK: - Bug Reports

    /// Uploads a rage-shake bug report with screenshot and app state.
    func submitBugReport(_ body: BugReportSubmission) async throws -> BugReportResponse {
        return try await postEncodable("/api/feedback/bug-report", body: body, timeout: 120)
    }

    // MARK: - Calibration

    /// Fetches public calibration buckets and error metrics.
    func fetchCalibration() async throws -> CalibrationData {
        return try await fetch("/api/calibration", cacheTTL: 300)
    }

    // MARK: - Friend Challenges

    /// Fetches a friend challenge by share code.
    func fetchChallenge(code: String) async throws -> ChallengeResponse {
        return try await fetch("/api/challenges/\(code)")
    }

    /// Accepts a friend challenge with the user's Higher/Lower guess.
    func acceptChallenge(code: String, guess: String) async throws -> AcceptChallengeResponse {
        return try await postEncodable("/api/challenges/\(code)/accept", body: AcceptChallengeRequest(guess: guess))
    }

    // MARK: - Notifications

    /// Registers an APNs device token for push notifications.
    /// Register a push token. `tokenKind` distinguishes the raw APNS hex (which
    /// FCM cannot send to) from the FCM registration token (which it can) —
    /// the backend's broadcast selects on it (#1159). Defaulted so existing
    /// call sites keep meaning what they meant.
    func registerDeviceToken(
        deviceToken: String,
        platform: String,
        userId: Int?,
        tokenKind: String = "apns"
    ) async throws -> NotificationRegisterResponse {
        var body: [String: String?] = [
            "device_token": deviceToken,
            "platform": platform,
            "session_id": sessionId,
            "token_kind": tokenKind,
        ]
        if let userId {
            body["user_id"] = String(userId)
        }
        return try await post("/api/notifications/register", body: body)
    }

    /// Detach a push token from the signed-in account while still holding the
    /// live session JWT (#12569 app half). Sends `Authorization: Bearer` plus
    /// `X-Session-Id` so unsigned `/register` calls can leave account-bound rows alone.
    func unregisterDeviceToken(
        deviceToken: String,
        platform: String,
        tokenKind: String = "apns",
        authToken: String
    ) async throws -> NotificationRegisterResponse {
        let body: [String: String?] = [
            "device_token": deviceToken,
            "platform": platform,
            "session_id": sessionId,
            "token_kind": tokenKind,
        ]
        return try await post(
            "/api/notifications/unregister",
            body: body,
            explicitAuthToken: authToken,
            includeSessionHeader: true
        )
    }

    // MARK: - Daily Game (`#12619`)

    /// Fetches today's (or a specific Pacific date's) frozen 15-card edition from `GET /api/guess/today`.
    /// Uses default coding keys because the outer envelope mixes snake_case (`today_day`) while
    /// `pack` carries camelCase web keys (`perRound`, `coinTaps`, `roastHigh`).
    func fetchDailyGameToday12619(day: String? = nil) async throws -> DailyGameEdition12619 {
        var components = URLComponents(string: baseURL + "/api/guess/today")
        if let day, !day.isEmpty {
            components?.queryItems = [URLQueryItem(name: "day", value: day)]
        }
        guard let url = components?.url else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
        }
        do {
            return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// Fetches live-priced Stage 2 Rodeo cards (`GET /api/guess/rodeo/cards`, #14919).
    func fetchRodeoCards14919(limit: Int = 120) async throws -> RodeoCardsResponse14919 {
        var components = URLComponents(string: baseURL + "/api/guess/rodeo/cards")
        components?.queryItems = [URLQueryItem(name: "limit", value: "\(limit)")]
        guard let url = components?.url else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
        }
        do {
            return try JSONDecoder().decode(RodeoCardsResponse14919.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// Fetches stored finished entries for a daily game group board (`GET /api/guess/groups/{group_code}`).
    func fetchDailyGameGroupBoard12619(
        groupCode: String,
        day: String? = nil
    ) async throws -> DailyGameGroupBoardResponse12619 {
        let encodedCode = groupCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? groupCode
        var components = URLComponents(string: baseURL + "/api/guess/groups/\(encodedCode)")
        if let day, !day.isEmpty {
            components?.queryItems = [URLQueryItem(name: "day", value: day)]
        }
        guard let url = components?.url else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return try await performGroupBoardRequest12619(request)
    }

    /// Renames a submitted daily game entry (`PATCH /api/guess/groups/{group_code}/entries/{entry_id}`).
    func renameDailyGameGroupEntry15642(
        groupCode: String,
        entryId: Int,
        entryKey: String,
        nickname: String
    ) async throws -> DailyGameGroupBoardResponse12619 {
        let encodedCode = groupCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? groupCode
        guard let url = URL(string: baseURL + "/api/guess/groups/\(encodedCode)/entries/\(entryId)") else {
            throw APIError.invalidURL
        }
        var request = URLRequest(url: url)
        request.httpMethod = "PATCH"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(
            DailyGameGroupEntryRename15642(entryKey: entryKey, nickname: nickname)
        )
        return try await performGroupBoardRequest12619(request)
    }

    /// Reports one board entry (`POST /api/guess/entries/{entry_id}/report`, Call 366 `807: A`),
    /// hiding it on served boards immediately and logging to admin moderation.
    func reportDailyGameBoardEntry15642(
        entryId: Int,
        day: String,
        groupCode: String? = nil
    ) async throws -> DailyGameGuessEntryReportResponse15642 {
        try await postEncodable(
            "/api/guess/entries/\(entryId)/report",
            body: DailyGameGuessEntryReportRequest15642(day: day, groupCode: groupCode)
        )
    }

    private func performGroupBoardRequest12619(
        _ request: URLRequest,
        attachAuth: Bool = false
    ) async throws -> DailyGameGroupBoardResponse12619 {
        var authorizedRequest = request
        if attachAuth,
           authorizedRequest.value(forHTTPHeaderField: "Authorization") == nil,
           let provider = authTokenProvider,
           let token = await provider(),
           !token.isEmpty {
            authorizedRequest.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(authorizedRequest)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
        }
        do {
            return try JSONDecoder().decode(DailyGameGroupBoardResponse12619.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// Submits a finished daily game entry to a group board (`POST /api/guess/groups/{group_code}/entries`).
    func submitDailyGameGroupEntry12619(
        groupCode: String,
        submission: DailyGameGroupEntrySubmission12619
    ) async throws -> DailyGameGroupBoardResponse12619 {
        let encodedCode = groupCode.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? groupCode
        guard let url = URL(string: baseURL + "/api/guess/groups/\(encodedCode)/entries") else {
            throw APIError.invalidURL
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(submission)
        return try await performGroupBoardRequest12619(request, attachAuth: true)
    }

    nonisolated struct ReturnForecastSelectionResult15268: Equatable, Sendable {
        let recorded: Bool
        let predictedPct: Int?
        let isNotApplicable: Bool

        init(recorded: Bool, predictedPct: Int?, isNotApplicable: Bool = false) {
            self.recorded = recorded
            self.predictedPct = predictedPct
            self.isNotApplicable = isNotApplicable
        }
    }

    private nonisolated struct ReturnForecastActivityBody14893: Encodable, Sendable {
        let dayPt: String
        let stage: String
        let selfForecast: String?
    }

    private nonisolated struct ReturnForecastActivityResponse14893: Decodable, Sendable {
        let recorded: Bool?
        let predictedPct: Int?
        let day: String?
        let stage: String?
    }

    private nonisolated static func buildReturnForecastSelectionResult15268(
        from response: ReturnForecastActivityResponse14893
    ) -> ReturnForecastSelectionResult15268 {
        let recorded = response.recorded == true
        let validPct = response.predictedPct.flatMap { (0...100).contains($0) ? $0 : nil }
        let hasDay = !(response.day?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        let hasStage = !(response.stage?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        // `guess.py:1766-1768` returns `{recorded:false, day, stage}` as a terminal no-op for
        // returning signed-in players without a first-session row; DB failures at `guess.py:1863`
        // omit `day`/`stage` (`{recorded:false}`).
        let isNotApplicable = (response.recorded == false) && hasDay && hasStage
        return ReturnForecastSelectionResult15268(
            recorded: recorded,
            predictedPct: validPct,
            isNotApplicable: isNotApplicable
        )
    }

    nonisolated static func decodeReturnForecastActivityResponse15268(
        from data: Data
    ) throws -> ReturnForecastSelectionResult15268 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let response = try decoder.decode(ReturnForecastActivityResponse14893.self, from: data)
        return buildReturnForecastSelectionResult15268(from: response)
    }

    private nonisolated struct FirstReturnResponse15395: Decodable, Sendable {
        struct Grade: Decodable, Sendable { let line: String }
        let mode: String
        let stage: String
        let day: String
        let yesterday: Grade?
    }

    /// Reads the signed-in account's first-return forecast grade line for `day` (`GET /api/guess/return-forecast`).
    func firstReturnLine(day: String) async throws -> String? {
        let forecast: FirstReturnResponse15395 = try await fetch("/api/guess/return-forecast")
        guard forecast.mode == "account", forecast.stage == "first_return", forecast.day == day,
              let line = forecast.yesterday?.line, !line.isEmpty else { return nil }
        return line
    }

    /// Marks the signed-in account's one-time first-return grade as shown once rendered in the foreground.
    func markFirstReturnGradeShown(day: String) async throws {
        let body = ReturnForecastActivityBody14893(dayPt: day, stage: "grade_shown", selfForecast: nil)
        let _: ReturnForecastActivityResponse14893 = try await postEncodable(
            "/api/guess/return-forecast/activity",
            body: body
        )
    }

    /// Sends signed-in `"Back tomorrow?"` `self_forecast` selection matching
    /// `frontend/lib/guess/returnForecast.ts` (`POST /api/guess/return-forecast/activity`).
    /// Treats `{recorded:true}` as saved, `{recorded:false, day, stage}` (returning player
    /// no-op from `guess.py:1766-1768`) as terminal without error, and missing/`{recorded:false}`
    /// failures (`guess.py:1863`) as retryable (`#15268` Child E2).
    func recordGuessReturnForecastSelection(
        dayPT: String,
        selfForecast: String
    ) async throws -> ReturnForecastSelectionResult15268 {
        let body = ReturnForecastActivityBody14893(
            dayPt: dayPT,
            stage: "signal_update",
            selfForecast: selfForecast
        )
        let response: ReturnForecastActivityResponse14893 = try await postEncodable(
            "/api/guess/return-forecast/activity",
            body: body
        )
        return Self.buildReturnForecastSelectionResult15268(from: response)
    }

    /// Checks whether the signed-in account is still in its first-session forecast stage for `day`.
    func canOfferFirstSessionForecast(day: String) async throws -> Bool {
        struct ForecastStage: Decodable, Sendable {
            let day: String
            let stage: String
        }
        let response: ForecastStage = try await fetch("/api/guess/return-forecast")
        return response.day == day && response.stage == "first_session"
    }

    /// Reads the signed-in player's saved Daily game and streak for `dayPT` (`#15290`).
    func fetchAccountDaily15290(dayPT: String) async throws -> DailyGameAccountRead15290 {
        try await fetch(
            "/api/guess/me/games",
            query: ["day": dayPT, "game_kind": "daily", "include_answers": "true"]
        )
    }

    /// Reads the signed-in player's Pacific-day streak, best score, and topic accuracy (`GET /api/guess/me/stats`, `#15594`).
    /// Uses default-key decoding so exact topic strings in `accuracy_by_topic` are preserved verbatim.
    func fetchMyGuessStats15594() async throws -> DailyGameMyStats15594 {
        let transfer = try await transfer(
            "/api/guess/me/stats",
            requestQuery: [:],
            requiresNetwork: true,
            freshMarketRead: false,
            cacheKey: nil
        )
        do {
            return try DailyGameMyStats15594.decode(from: transfer.data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// Saves a finished Daily game for the signed-in player (`POST /api/guess/me/games`, `#15290`).
    func saveGuessDailyGame15290(
        _ payload: DailyGameSyncSavePayload15290
    ) async throws -> DailyGameSyncSaveResponse15290 {
        try await postEncodable("/api/guess/me/games", body: payload)
    }

    /// Carries in finished on-device Daily games on sign-in (`POST /api/guess/me/games/carry-in`, `#15290`).
    func carryInGuessDailyGames15290(
        _ games: [DailyGameSyncSavePayload15290]
    ) async throws -> DailyGameSyncCarryInResponse15290 {
        try await postEncodable("/api/guess/me/games/carry-in", body: DailyGameCarryInRequest15290(games: games))
    }

    /// Fetches one Pacific day's paged public standings (`GET /api/guess/board`).
    func fetchDailyGamePublicBoard12619(
        day: String? = nil,
        page: Int = 1,
        pageSize: Int = 20,
        entryId: Int? = nil
    ) async throws -> DailyGamePublicBoardResponse12619 {
        var components = URLComponents(string: baseURL + "/api/guess/board")
        var items: [URLQueryItem] = [
            URLQueryItem(name: "page", value: String(max(1, page))),
            URLQueryItem(name: "page_size", value: String(max(1, min(100, pageSize)))),
            URLQueryItem(name: "typed_names", value: "true"),
        ]
        if let day, !day.isEmpty {
            items.insert(URLQueryItem(name: "day", value: day), at: 0)
        }
        if let entryId, entryId > 0 {
            items.append(URLQueryItem(name: "entry_id", value: String(entryId)))
        }
        components?.queryItems = items
        guard let url = components?.url else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
        }
        do {
            return try JSONDecoder().decode(DailyGamePublicBoardResponse12619.self, from: data)
        } catch {
            throw APIError.decodingError(underlying: error)
        }
    }

    /// Fetches the three live examples for the Play first screen (`GET /api/guess/examples`, `695: A`).
    /// Returns an empty array unless the server provides three valid `{percent, clause}` entries.
    func fetchGuessFirstScreenExamples() async throws -> [GuessFirstScreenExample14966] {
        guard let url = URL(string: baseURL + "/api/guess/examples") else { throw APIError.invalidURL }
        var request = URLRequest(url: url)
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw APIError.networkError(underlying: error)
        }
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw APIError.httpError(statusCode: http.statusCode, body: String(data: data, encoding: .utf8))
        }
        return GuessFirstScreenExample14966.decodeExamples(from: data)
    }

    /// Records a single thumbs vote (`up` / `down`) for a revealed Daily card (`POST /api/guess/rate`, `#15018`).
    /// Works anonymously for guests (`x-session-id`) and attaches the session token when signed in.
    func submitDailyGameCardRating(
        _ body: DailyGameCardRatingRequest15018
    ) async throws -> DailyGameCardRatingResponse15018 {
        return try await postEncodable("/api/guess/rate", body: body)
    }
}

extension APIClient: ShowdownLinkRoundServiceProtocol15350 {
    private nonisolated struct ErrorDetailBody15350: Decodable {
        let detail: String?
    }

    nonisolated static func decodeErrorDetail15350(from data: Data) -> String? {
        guard !data.isEmpty,
              let parsed = try? JSONDecoder().decode(ErrorDetailBody15350.self, from: data),
              let raw = parsed.detail?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else {
            return nil
        }
        return raw
    }

    nonisolated static func mapHTTPError15350(response: HTTPURLResponse, data: Data) -> ShowdownLinkError15350 {
        let detail = decodeErrorDetail15350(from: data)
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
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(createKey, forHTTPHeaderField: "X-Showdown-Create-Key")
        request.httpBody = try JSONEncoder().encode(ShowdownLinkRoundCreateRequest15350(createKey: createKey))

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw ShowdownLinkError15350.network
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError15350(response: http, data: data)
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
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let seatToken, !seatToken.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            request.setValue(seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")
        }

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await performReadWithSingleRateLimitRetry(request)
        } catch {
            throw ShowdownLinkError15350.network
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError15350(response: http, data: data)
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
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(submission.seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")
        request.httpBody = try JSONEncoder().encode(submission)

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw ShowdownLinkError15350.network
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError15350(response: http, data: data)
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
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(seatToken, forHTTPHeaderField: "X-Showdown-Seat-Token")

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw ShowdownLinkError15350.network
        }

        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw Self.mapHTTPError15350(response: http, data: data)
        }
        do {
            return try JSONDecoder().decode(ShowdownLinkRematchResponse15350.self, from: data)
        } catch {
            throw ShowdownLinkError15350.decoding
        }
    }

    // MARK: - Taste Arena & Clover Companion

    func fetchTasteArenaState() async throws -> TasteArenaStateResponse {
        return try await fetch("/api/admin/taste-arena/state", cacheTTL: nil)
    }

    /// The server answers a repeated `clientRequestId` with the pair it already dealt (#16313).
    func fetchTasteArenaNextDuel(freePlay: Bool = false, clientRequestId: String) async throws -> TasteArenaNextDuelResponse {
        var query = ["client_request_id": clientRequestId]
        if freePlay { query["free_play"] = "true" }
        return try await fetch("/api/admin/taste-arena/next-duel", query: query, cacheTTL: nil)
    }

    func submitTasteArenaTurn(_ body: TasteArenaTurnRequest) async throws -> TasteArenaTurnResponse {
        return try await postEncodable("/api/admin/taste-arena/turn", body: body)
    }

    func undoTasteArenaTurn(_ body: TasteArenaUndoRequest = TasteArenaUndoRequest(duelId: nil)) async throws -> TasteArenaUndoResponse {
        return try await postEncodable("/api/admin/taste-arena/undo", body: body)
    }

    func fetchTasteArenaOwnerOverview() async throws -> TasteArenaOwnerOverviewResponse {
        return try await fetch("/api/admin/taste-arena/owner/overview", cacheTTL: nil)
    }

    func updateTasteArenaHelperRate(_ body: TasteArenaHelperRateRequest) async throws -> TasteArenaStatusReply {
        return try await postEncodable("/api/admin/taste-arena/owner/helper-rate", body: body)
    }

    func markTasteArenaHelperPaid(_ body: TasteArenaMarkPaidRequest) async throws -> TasteArenaStatusReply {
        return try await postEncodable("/api/admin/taste-arena/owner/mark-paid", body: body)
    }
}

// MARK: - Daily Rivals & Live Pulse (#15273, Ruling 925)

extension APIClient: DailyGameRivalsServiceProtocol15273 {
    private static let isoDayPattern15273 = #"\A\d{4}-\d{2}-\d{2}\z"#

    private func anonymousJSONRequest15273(
        url: URL,
        method: String = "GET",
        body: Data? = nil,
        reload: Bool = false
    ) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.httpShouldHandleCookies = false
        if reload {
            request.cachePolicy = .reloadIgnoringLocalCacheData
        }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return request
    }

    func fetchCrowd(day: String) async -> DailyGameCrowd15273? {
        guard day.range(of: Self.isoDayPattern15273, options: .regularExpression) != nil,
              var components = URLComponents(string: baseURL + "/api/guess/crowd") else {
            return nil
        }
        components.queryItems = [URLQueryItem(name: "day", value: day)]
        guard let url = components.url else { return nil }
        let request = anonymousJSONRequest15273(url: url)
        guard let (data, response) = try? await session.data(for: request),
              let http = response as? HTTPURLResponse,
              (200...299).contains(http.statusCode) else {
            return nil
        }
        return DailyGameCrowd15273.decode(from: data)
    }

    func postCrowdCount(day: String, right: Int) async {
        guard day.range(of: Self.isoDayPattern15273, options: .regularExpression) != nil,
              (0...DailyGameCrowd15273.cardCount).contains(right),
              let url = URL(string: baseURL + "/api/guess/crowd"),
              let body = try? JSONSerialization.data(withJSONObject: [
                  "day": day,
                  "cards": DailyGameCrowd15273.cardCount,
                  "right": right,
              ]) else {
            return
        }
        let request = anonymousJSONRequest15273(url: url, method: "POST", body: body)
        _ = try? await session.data(for: request)
    }

    func fetchBots(pack: DailyGamePack12619) async -> [DailyGameBotGame15273] {
        guard pack.id.range(of: Self.isoDayPattern15273, options: .regularExpression) != nil,
              var components = URLComponents(string: baseURL + "/api/guess/bots") else {
            return []
        }
        components.queryItems = [URLQueryItem(name: "day", value: pack.id)]
        guard let url = components.url else { return [] }
        let request = anonymousJSONRequest15273(url: url)
        guard let (data, response) = try? await session.data(for: request),
              let http = response as? HTTPURLResponse,
              (200...299).contains(http.statusCode) else {
            return []
        }
        return DailyGameBotGame15273.decodeList(from: data, pack: pack)
    }

    func fetchLivePulse(dayPt: String) async -> DailyGameLivePulseResponse15273? {
        guard dayPt.range(of: Self.isoDayPattern15273, options: .regularExpression) != nil,
              let url = URL(string: baseURL + "/api/guess/daily/\(dayPt)/live-pulse") else {
            return nil
        }
        let request = anonymousJSONRequest15273(url: url, reload: true)
        guard let (data, response) = try? await session.data(for: request),
              let http = response as? HTTPURLResponse,
              (200...299).contains(http.statusCode) else {
            return nil
        }
        return DailyGameLivePulseResponse15273.decode(from: data, fallbackDay: dayPt)
    }
}
