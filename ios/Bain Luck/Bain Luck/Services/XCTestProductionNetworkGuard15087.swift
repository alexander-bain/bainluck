import Foundation
import ObjectiveC

/// `#15087`: Blocks all network requests targeting production (`bainluck.com` / `*.bainluck.com`)
/// while running inside an `XCTest` process (`XCTestConfigurationFilePath` present).
///
/// Installed at the top of `Bain_LuckApp.init()` (idempotent across calls), so neither
/// `URLSession.shared` nor `APIClient.shared` nor any service `URLSession(configuration:)` can
/// leave the process toward production during test runs.
nonisolated final class ProductionNetworkBlockerURLProtocol15087: URLProtocol, @unchecked Sendable {
    struct BlockedRequest: Equatable, Sendable {
        let method: String
        let urlString: String
    }

    static let errorDomain = "com.bainluck.xctest.productionNetworkBlocked"
    static let blockedErrorCode = 15087

    private static let lock = NSLock()
    nonisolated(unsafe) private static var installed = false
    nonisolated(unsafe) private static var blockedLog: [BlockedRequest] = []

    static var isRunningUnderXCTest: Bool {
        if NSClassFromString("XCTestCase") != nil {
            return true
        }
        let env = ProcessInfo.processInfo.environment
        if let path = env["XCTestConfigurationFilePath"], !path.isEmpty {
            return true
        }
        if let bundlePath = env["XCTestBundlePath"], !bundlePath.isEmpty {
            return true
        }
        if let session = env["XCTestSessionIdentifier"], !session.isEmpty {
            return true
        }
        if let dyld = env["DYLD_INSERT_LIBRARIES"], dyld.contains("IDEBundleInjection") {
            return true
        }
        return Bundle.allBundles.contains { $0.bundlePath.hasSuffix(".xctest") }
    }

    static func isProductionHost(_ host: String?) -> Bool {
        guard let normalized = host?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !normalized.isEmpty else {
            return false
        }
        return normalized == "bainluck.com" || normalized.hasSuffix(".bainluck.com")
    }

    static var recordedBlockedRequests: [BlockedRequest] {
        lock.lock()
        defer { lock.unlock() }
        return blockedLog
    }

    static func resetRecordedBlockedRequests() {
        lock.lock()
        blockedLog.removeAll()
        lock.unlock()
    }

    /// Installs the URLProtocol blocker for both `URLSession.shared` and newly created
    /// `default` / `ephemeral` session configurations when running under XCTest.
    /// Does nothing in non-XCTest app runs.
    static func installIfRunningUnderXCTest() {
        guard isRunningUnderXCTest else { return }
        lock.lock()
        defer { lock.unlock() }
        guard !installed else { return }
        installed = true

        URLProtocol.registerClass(ProductionNetworkBlockerURLProtocol15087.self)
        swizzleConfigurationFactory(
            original: NSSelectorFromString("defaultSessionConfiguration"),
            replacement: #selector(URLSessionConfiguration.bl_15087_defaultSessionConfiguration)
        )
        swizzleConfigurationFactory(
            original: NSSelectorFromString("ephemeralSessionConfiguration"),
            replacement: #selector(URLSessionConfiguration.bl_15087_ephemeralSessionConfiguration)
        )
    }

    static func injectBlocker(into configuration: URLSessionConfiguration) {
        let existing = configuration.protocolClasses ?? []
        if !existing.contains(where: { $0 == ProductionNetworkBlockerURLProtocol15087.self }) {
            configuration.protocolClasses = [ProductionNetworkBlockerURLProtocol15087.self] + existing
        }
    }

    private static func swizzleConfigurationFactory(original: Selector, replacement: Selector) {
        guard let originalMethod = class_getClassMethod(URLSessionConfiguration.self, original),
              let replacementMethod = class_getClassMethod(URLSessionConfiguration.self, replacement) else {
            return
        }
        method_exchangeImplementations(originalMethod, replacementMethod)
    }

    override class func canInit(with request: URLRequest) -> Bool {
        isRunningUnderXCTest && isProductionHost(request.url?.host)
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest {
        request
    }

    override func startLoading() {
        let method = (request.httpMethod ?? "GET").uppercased()
        let urlString = request.url?.absoluteString ?? "<nil>"
        Self.lock.lock()
        Self.blockedLog.append(BlockedRequest(method: method, urlString: urlString))
        Self.lock.unlock()

        let error = NSError(
            domain: Self.errorDomain,
            code: Self.blockedErrorCode,
            userInfo: [
                NSLocalizedDescriptionKey: "Blocked production network request under XCTest: \(method) \(urlString)"
            ]
        )
        client?.urlProtocol(self, didFailWithError: error)
    }

    override func stopLoading() {}
}

private extension URLSessionConfiguration {
    @objc class func bl_15087_defaultSessionConfiguration() -> URLSessionConfiguration {
        let config = bl_15087_defaultSessionConfiguration()
        ProductionNetworkBlockerURLProtocol15087.injectBlocker(into: config)
        return config
    }

    @objc class func bl_15087_ephemeralSessionConfiguration() -> URLSessionConfiguration {
        let config = bl_15087_ephemeralSessionConfiguration()
        ProductionNetworkBlockerURLProtocol15087.injectBlocker(into: config)
        return config
    }
}
