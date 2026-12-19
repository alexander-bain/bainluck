import Foundation
import Messages
import UIKit
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_MESSAGES_EXTENSION
@testable import Bain_Luck
#endif

/// Builds privacy-safe, zero-spoiler `MSMessage` bubbles and plain web composer links (`#15351`).
///
/// Guarantees from `#15351` design + Fable review (`comment 7634036847`):
/// 1. Bubble URL and composer URL both use `item_id=showdown` and `content_type=game`;
///    `round_code` appears ONLY in `/guess/showdown/r/<round_code>`.
/// 2. Zero tokens, guesses, answers, or scores appear in `url`, captions, or `summaryText`.
/// 3. Replies reuse `existingSession`; invites and rematches open a fresh `MSSession()`.
nonisolated enum MessagesShowdownBubbleBuilder15351 {
    static let bubbleTitle = "Oddly Fun Showdown"

    struct PreparedInsert {
        let message: MSMessage
        let composerURL: URL
        let phase: ShowdownLinkURL15350.MessagesPhaseCampaign
    }

    static func prepareMessage(
        roundCode: String,
        sharePath: String?,
        senderName: String,
        seatCount: Int,
        existingSession: MSSession? = nil,
        isRematch: Bool = false,
        thumbnail: UIImage? = nil
    ) -> PreparedInsert? {
        guard ShowdownLinkURL15350.isValidRoundCode(roundCode) else { return nil }
        let phase: ShowdownLinkURL15350.MessagesPhaseCampaign = seatCount <= 1 ? .invite : .reply
        let url = ShowdownLinkURL15350.messagesShareURL(
            roundCode: roundCode,
            sharePath: sharePath,
            phase: phase
        )
        let session = (phase == .reply && !isRematch) ? (existingSession ?? MSSession()) : MSSession()

        let layout = MSMessageTemplateLayout()
        layout.image = thumbnail ?? staticBubbleArtwork()
        layout.caption = caption(senderName: senderName, phase: phase)
        layout.subcaption = bubbleTitle

        let message = MSMessage(session: session)
        message.url = url
        message.layout = layout
        message.summaryText = summaryText(senderName: senderName, phase: phase)

        return PreparedInsert(message: message, composerURL: url, phase: phase)
    }

    static func caption(
        senderName: String,
        phase: ShowdownLinkURL15350.MessagesPhaseCampaign
    ) -> String {
        switch phase {
        case .invite:
            let cleaned = DailyGameChallengeLink639A.cleanNickname(senderName) ?? "A friend"
            return "\(cleaned) played \(ShowdownRules14919.cardsPerRound) cards. Tap to play yours."
        case .reply:
            return "Scores are in. Tap to open the board."
        }
    }

    static func summaryText(
        senderName: String,
        phase: ShowdownLinkURL15350.MessagesPhaseCampaign
    ) -> String {
        switch phase {
        case .invite:
            let cleaned = DailyGameChallengeLink639A.cleanNickname(senderName) ?? "A friend"
            return "\(cleaned) sent an \(bubbleTitle)"
        case .reply:
            return "Scores are in for \(bubbleTitle)"
        }
    }

    /// Renders a crisp static non-spoiler card thumbnail using the light Bain Luck palette and app icon.
    static func staticBubbleArtwork(size: CGSize = CGSize(width: 600, height: 340)) -> UIImage {
        let renderer = UIGraphicsImageRenderer(size: size)
        return renderer.image { ctx in
            let rect = CGRect(origin: .zero, size: size)
            UIColor(red: 0.96, green: 0.96, blue: 0.97, alpha: 1).setFill()
            ctx.fill(rect)

            let cardRect = rect.insetBy(dx: 24, dy: 24)
            let cardPath = UIBezierPath(roundedRect: cardRect, cornerRadius: 28)
            UIColor.white.setFill()
            cardPath.fill()
            UIColor(red: 0.90, green: 0.91, blue: 0.92, alpha: 1).setStroke()
            cardPath.lineWidth = 3
            cardPath.stroke()

            let badgeRect = CGRect(x: cardRect.minX + 28, y: cardRect.midY - 46, width: 92, height: 92)
            let badgePath = UIBezierPath(roundedRect: badgeRect, cornerRadius: 22)
            UIColor(red: 0.08, green: 0.35, blue: 0.85, alpha: 1).setFill()
            badgePath.fill()

            let percentAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 40, weight: .heavy),
                .foregroundColor: UIColor.white,
            ]
            let mark = "%" as NSString
            let markSize = mark.size(withAttributes: percentAttrs)
            mark.draw(
                at: CGPoint(
                    x: badgeRect.midX - markSize.width / 2,
                    y: badgeRect.midY - markSize.height / 2
                ),
                withAttributes: percentAttrs
            )

            let titleX = badgeRect.maxX + 24
            let titleWidth = cardRect.maxX - titleX - 24
            let titleAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 32, weight: .heavy),
                .foregroundColor: UIColor(red: 0.07, green: 0.09, blue: 0.15, alpha: 1),
            ]
            ("Oddly Fun Showdown" as NSString).draw(
                in: CGRect(x: titleX, y: cardRect.midY - 44, width: titleWidth, height: 42),
                withAttributes: titleAttrs
            )

            let subAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 21, weight: .medium),
                .foregroundColor: UIColor(red: 0.42, green: 0.44, blue: 0.50, alpha: 1),
            ]
            ("10 cards · No sign-in required" as NSString).draw(
                in: CGRect(x: titleX, y: cardRect.midY + 6, width: titleWidth, height: 32),
                withAttributes: subAttrs
            )
        }
    }
}
