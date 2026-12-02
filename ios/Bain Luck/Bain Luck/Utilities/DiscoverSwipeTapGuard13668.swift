import Foundation
import SwiftUI

/// Suppresses accidental inner-card taps during and right after a horizontal
/// swipe or vertical scroll drag on Discover cards (#13668 / #7074 / #14193).
final class DiscoverSwipeTapGuard13668: @unchecked Sendable {
    private let lock = NSLock()
    private var isDraggingHorizontally = false
    private var isDraggingVertically = false
    private var suppressTapsUntil: Date = .distantPast
    private weak var parentGuard: DiscoverSwipeTapGuard13668?
    private let cancelCooldown: TimeInterval
    private let commitCooldown: TimeInterval
    private let clock: @Sendable () -> Date

    init(
        cancelCooldown: TimeInterval = 0.25,
        commitCooldown: TimeInterval = 0.5,
        clock: @escaping @Sendable () -> Date = Date.init
    ) {
        self.cancelCooldown = cancelCooldown
        self.commitCooldown = commitCooldown
        self.clock = clock
    }

    func setParent(_ parent: DiscoverSwipeTapGuard13668?) {
        guard parent !== self else { return }
        lock.lock()
        parentGuard = parent
        lock.unlock()
    }

    func beginHorizontalDrag() {
        lock.lock()
        isDraggingHorizontally = true
        lock.unlock()
    }

    func endHorizontalDrag(committed: Bool) {
        let now = clock()
        let duration = committed ? commitCooldown : cancelCooldown
        let until = now.addingTimeInterval(duration)
        lock.lock()
        isDraggingHorizontally = false
        if until > suppressTapsUntil {
            suppressTapsUntil = until
        }
        lock.unlock()
    }

    func beginVerticalDrag() {
        lock.lock()
        isDraggingVertically = true
        lock.unlock()
    }

    func endVerticalDrag() {
        let now = clock()
        let until = now.addingTimeInterval(cancelCooldown)
        lock.lock()
        isDraggingVertically = false
        if until > suppressTapsUntil {
            suppressTapsUntil = until
        }
        lock.unlock()
    }

    func cancel() {
        lock.lock()
        isDraggingHorizontally = false
        isDraggingVertically = false
        lock.unlock()
    }

    func allowsTap() -> Bool {
        let now = clock()
        lock.lock()
        let localAllowed = !isDraggingHorizontally && !isDraggingVertically && now >= suppressTapsUntil
        let parent = parentGuard
        lock.unlock()
        return localAllowed && (parent?.allowsTap() ?? true)
    }
}

private struct DiscoverSwipeTapGuard13668Key: EnvironmentKey {
    static let defaultValue: DiscoverSwipeTapGuard13668? = nil
}

private struct DiscoverFeedScrollTapGuard14193Key: EnvironmentKey {
    static let defaultValue: DiscoverSwipeTapGuard13668? = nil
}

extension EnvironmentValues {
    var discoverSwipeTapGuard13668: DiscoverSwipeTapGuard13668? {
        get { self[DiscoverSwipeTapGuard13668Key.self] }
        set { self[DiscoverSwipeTapGuard13668Key.self] = newValue }
    }

    var discoverFeedScrollTapGuard14193: DiscoverSwipeTapGuard13668? {
        get { self[DiscoverFeedScrollTapGuard14193Key.self] }
        set { self[DiscoverFeedScrollTapGuard14193Key.self] = newValue }
    }
}
