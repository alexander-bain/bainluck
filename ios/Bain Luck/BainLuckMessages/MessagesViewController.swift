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
        coordinator.onInsertToConversation = { [weak self] prepared in
            guard let self, let conversation = self.activeConversation else {
                return false
            }
            conversation.insert(prepared.message) { _ in }
            conversation.insertText(prepared.composerURL.absoluteString) { _ in }
            return true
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
