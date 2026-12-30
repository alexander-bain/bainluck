import Messages
import SwiftUI
import UIKit

@objc(MessagesViewController)
final class MessagesViewController: MSMessagesAppViewController {
    private let coordinator = MessagesShowdownCoordinator15351()
    private var hostingController: UIHostingController<MessagesShowdownView15351>?

    override func viewDidLoad() {
        super.viewDidLoad()

        coordinator.onRequestPresentationStyle = { [weak self] style in
            self?.requestPresentationStyle(style)
        }
        coordinator.onInsertToConversation = { [weak self] prepared, insertBubble, insertLink in
            guard let self, let conversation = self.activeConversation else {
                return MessagesShowdownCoordinator15351.InsertResult(
                    bubbleInserted: false,
                    linkInserted: false,
                    noConversation: true
                )
            }
            var bubbleOK = false
            if insertBubble {
                bubbleOK = await withCheckedContinuation { continuation in
                    conversation.insert(prepared.message) { error in
                        continuation.resume(returning: error == nil)
                    }
                }
            }
            var linkOK = false
            // MSMessage.url already provides Apple's built-in fallback link on devices
            // without the extension. Only insert a plain-text web URL when bubble
            // insertion fails, so recipients stay inside Messages instead of opening Safari.
            if insertLink && !bubbleOK {
                linkOK = await withCheckedContinuation { continuation in
                    conversation.insertText(prepared.composerURL.absoluteString) { error in
                        continuation.resume(returning: error == nil)
                    }
                }
            }
            return MessagesShowdownCoordinator15351.InsertResult(
                bubbleInserted: bubbleOK,
                linkInserted: linkOK,
                noConversation: false
            )
        }

        let host = UIHostingController(rootView: MessagesShowdownView15351(coordinator: coordinator))
        addChild(host)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
        ])
        host.didMove(toParent: self)
        hostingController = host
    }

    override func willBecomeActive(with conversation: MSConversation) {
        super.willBecomeActive(with: conversation)
        coordinator.handleBecomeActive(
            selectedMessage: conversation.selectedMessage,
            presentationStyle: presentationStyle
        )
    }

    override func didSelect(_ message: MSMessage, conversation: MSConversation) {
        super.didSelect(message, conversation: conversation)
        coordinator.handleSelectMessage(message)
    }

    override func didTransition(to presentationStyle: MSMessagesAppPresentationStyle) {
        super.didTransition(to: presentationStyle)
        coordinator.handlePresentationTransition(to: presentationStyle)
    }
}
