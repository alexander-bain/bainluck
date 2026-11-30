import SwiftUI

/// #12527 — Single shared Reduce Motion policy for animations and transitions.
///
/// When Reduce Motion is active, transitions resolve to `reduced` (default `.identity`),
/// `.motionAnimation` resolves to `nil`, `.motionContentTransition` resolves to `reduced`,
/// and `ReduceMotionSupport.withMotion` runs inside a disabled `Transaction` so nothing slides,
/// springs, shimmers, or pulses.
enum ReduceMotionSupport {
#if DEBUG
    /// Test-only override so XCTest simulator captures can compare Reduce Motion OFF vs ON deterministically.
    static var testingOverride: Bool?
#endif

    static func isReduced(_ systemValue: Bool) -> Bool {
#if DEBUG
        testingOverride ?? systemValue
#else
        systemValue
#endif
    }

    static func animation(_ animation: Animation? = .default, reduceMotion: Bool) -> Animation? {
        isReduced(reduceMotion) ? nil : animation
    }

    static func shimmerAnimation(reduceMotion: Bool) -> Animation? {
        animation(.linear(duration: 1.5).repeatForever(autoreverses: false), reduceMotion: reduceMotion)
    }

    static func pulseAnimation(reduceMotion: Bool) -> Animation? {
        animation(.easeInOut(duration: 0.8).repeatForever(autoreverses: true), reduceMotion: reduceMotion)
    }

    static func transition(
        _ standard: AnyTransition,
        reduced: AnyTransition = .identity,
        reduceMotion: Bool
    ) -> AnyTransition {
        isReduced(reduceMotion) ? reduced : standard
    }

    static func contentTransition(
        _ standard: ContentTransition,
        reduced: ContentTransition = .identity,
        reduceMotion: Bool
    ) -> ContentTransition {
        isReduced(reduceMotion) ? reduced : standard
    }

    @discardableResult
    static func withMotion<Result>(
        _ animation: Animation? = .default,
        reduceMotion: Bool,
        _ body: () throws -> Result
    ) rethrows -> Result {
        if isReduced(reduceMotion) {
            var transaction = Transaction()
            transaction.disablesAnimations = true
            return try withTransaction(transaction, body)
        }
        return try SwiftUI.withAnimation(animation, body)
    }

    static func withMotion(
        _ animation: Animation? = .default,
        reduceMotion: Bool,
        _ body: () -> Void,
        completion: @escaping () -> Void
    ) {
        if isReduced(reduceMotion) {
            var transaction = Transaction()
            transaction.disablesAnimations = true
            withTransaction(transaction, body)
            completion()
            return
        }
        SwiftUI.withAnimation(animation, body, completion: completion)
    }
}

extension View {
    func motionAnimation<V: Equatable>(
        _ animation: Animation? = .default,
        value: V,
        reduceMotion: Bool
    ) -> some View {
        self.animation(ReduceMotionSupport.animation(animation, reduceMotion: reduceMotion), value: value)
    }

    func motionTransition(
        _ standard: AnyTransition,
        reduced: AnyTransition = .identity,
        reduceMotion: Bool
    ) -> some View {
        self.transition(ReduceMotionSupport.transition(standard, reduced: reduced, reduceMotion: reduceMotion))
    }

    func motionContentTransition(
        _ standard: ContentTransition,
        reduced: ContentTransition = .identity,
        reduceMotion: Bool
    ) -> some View {
        self.contentTransition(ReduceMotionSupport.contentTransition(standard, reduced: reduced, reduceMotion: reduceMotion))
    }
}
