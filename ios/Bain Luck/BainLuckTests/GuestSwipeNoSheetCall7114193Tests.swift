import XCTest
@testable import Bain_Luck

/// #14193 Part 2a (Call 71): a guest's horizontal swipe never reaches the server,
/// so it must never open a sign-in sheet, never paint "More/Less like this", never
/// displace the card horizontally, and never show the "Shape your feed" swipe hint
/// while signed out.
@MainActor
final class GuestSwipeNoSheetCall7114193Tests: XCTestCase {
    private typealias Gate = DiscoverGuestFeedbackGate

    private func discoverViewSource() throws -> String {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent("Views")
            .appendingPathComponent("DiscoverView.swift")
        return try String(contentsOf: repoRoot, encoding: .utf8)
    }

    func testGuestSwipePolicyNeverAllowsUIOrSignInSheet() {
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .signedOut, current: .signedOut))
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .signedOut, current: .signedIn(userId: "u1")))
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .resolving, current: .signedOut))
        XCTAssertTrue(Gate.allowsSwipeFeedback(startedWith: .signedIn(userId: "u1"), current: .signedIn(userId: "u1")))

        XCTAssertFalse(Gate.showsSwipeFeedbackUI(current: .signedOut))
        XCTAssertFalse(Gate.shouldShowSwipeHint(authState: .signedOut, hasDismissedHint: false))
        XCTAssertFalse(Gate.shouldOpenSignInSheetOnSwipe(startedWith: .signedOut, current: .signedOut))
        XCTAssertFalse(Gate.shouldOpenSignInSheetOnSwipe(startedWith: .signedOut, current: .signedIn(userId: "u1")))
    }

    func testDiscoverViewContractGatesGuestSwipeSheetOverlayOffsetAndHint() throws {
        let source = try discoverViewSource()

        // Swipe hint is gated behind resolved signed-in auth.
        XCTAssertTrue(
            source.contains("DiscoverGuestFeedbackGate.shouldShowSwipeHint(authState: feedbackAuthState, hasDismissedHint: !showSwipeHint)"),
            "Discover swipe hint banner must remain hidden when signed out"
        )

        // SwipeToDismiss suppresses overlay, horizontal offset, opacity, and onRequiresSignIn() for guests
        // while keeping drag tap suppression intact (#13668 / #14193).
        let swipeRange = try XCTUnwrap(source.range(of: "private struct SwipeToDismiss"))
        let swipeSection = String(source[swipeRange.lowerBound...])
        XCTAssertFalse(
            swipeSection.contains("onRequiresSignIn()"),
            "Call 71: SwipeToDismiss must never invoke onRequiresSignIn() on a horizontal swipe"
        )
        XCTAssertTrue(
            swipeSection.contains("if allowsSwipeFeedback, swipe.isHorizontal, abs(swipe.offset) > 2"),
            "SwipeToDismiss must suppress 'More/Less like this' overlay when swipe feedback is disallowed"
        )
        XCTAssertTrue(
            swipeSection.contains("let renderedOffset: CGFloat = allowsSwipeFeedback ? swipe.offset : 0"),
            "SwipeToDismiss must not horizontally displace cards for guests"
        )
        XCTAssertTrue(
            swipeSection.contains(".offset(x: renderedOffset)"),
            "SwipeToDismiss card offset must use renderedOffset"
        )
        XCTAssertTrue(
            swipeSection.contains("activeTapGuard.beginHorizontalDrag()") &&
                swipeSection.contains("activeTapGuard.endHorizontalDrag(committed: commits)"),
            "Guest horizontal drag must keep suppressing accidental card-open taps"
        )
        XCTAssertFalse(
            swipeSection.contains(".allowsHitTesting(false)"),
            "#7074: SwipeToDismiss must never disable hit testing"
        )

        // Explicit buttons (heart toggle + Less Like This menu) keep sign-in invitation; swipe-only likeCard does not.
        let likeRange = try XCTUnwrap(source.range(of: "private func likeCard("))
        let toggleRange = try XCTUnwrap(source.range(of: "private func toggleLike("))
        let likeSection = String(source[likeRange.lowerBound..<toggleRange.lowerBound])
        XCTAssertFalse(
            likeSection.contains("inviteSignInForFeedback()"),
            "Swipe-only likeCard helper must not present a sign-in sheet for guests"
        )
        XCTAssertTrue(
            source.contains("inviteSignInForFeedback()"),
            "Explicit heart/menu feedback buttons still invite sign-in"
        )
    }
}
