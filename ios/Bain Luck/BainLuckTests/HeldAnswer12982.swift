import Foundation

// #12982 — two tools for tests that raced a made-up slow answer against a wall clock. A wait of a fixed
// length is right on one Mac and wrong on a slower one. With these the test itself decides when the
// answer comes, and it waits for the thing it wants to see.

/// An answer that the test holds back. The stub calls `wait()` before it replies, and the reply goes out
/// when the test calls `release()`.
final class HeldAnswer12982: @unchecked Sendable {
    private let lock = NSLock()
    private var askedFor = false
    private var released = false
    private var waiting: [CheckedContinuation<Void, Never>] = []

    /// True once the app has asked for this answer.
    var wasAskedFor: Bool { lock.withLock { askedFor } }

    func wait() async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            let goesOutNow = lock.withLock { () -> Bool in
                askedFor = true
                if released { return true }
                waiting.append(continuation)
                return false
            }
            if goesOutNow { continuation.resume() }
        }
    }

    /// Lets the answer go, to everyone who waits now and to everyone who asks later.
    func release() {
        let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
            released = true
            let all = waiting
            waiting = []
            return all
        }
        for continuation in pending { continuation.resume() }
    }
}

/// Looks again and again until `isTrue` holds, and says whether it ever did. The bound is generous on
/// purpose: it keeps a broken app from hanging the run, and it is no limit on how fast the app must be.
/// `pass` runs before each look, for a page that has to be laid out first.
@MainActor
func waitUntil12982(
    _ isTrue: () -> Bool,
    within seconds: TimeInterval = 20,
    each pass: () -> Void = {}
) async -> Bool {
    let deadline = Date().addingTimeInterval(seconds)
    while true {
        pass()
        if isTrue() { return true }
        guard Date() < deadline else { return false }
        try? await Task.sleep(for: .milliseconds(20))
    }
}
