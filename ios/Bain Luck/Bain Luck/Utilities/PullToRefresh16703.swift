import SwiftUI

extension View {
    /// Pull to refresh that finishes what it started (#16703).
    ///
    /// SwiftUI runs a pull's work in a task of its own making, and ends that task when the page redraws under
    /// it. A request made inside is called off with it: the spinner goes away and the page keeps its old numbers,
    /// or shows an error. Measured on Discover (#7170), on My Stuff (#16479) and on the pages in #16703.
    /// Here the work runs in a separate task, and the spinner still waits for it.
    func pullToRefresh(_ refresh: @escaping @MainActor () async -> Void) -> some View {
        refreshable { await Task { await refresh() }.value }
    }
}

/// For a model that a pull reaches through a plain `.refreshable`, and other callers reach too: a request that was
/// called off with the pull's task is asked once more, in a separate one (#16703).
@MainActor
func askAgainIfCalledOff<Answer: Sendable>(
    _ ask: @escaping @MainActor () async throws -> Answer
) async throws -> Answer {
    do {
        return try await ask()
    } catch where Task.isCancelled {
        return try await Task { try await ask() }.value
    }
}
