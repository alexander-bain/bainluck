import AuthenticationServices
import Combine
import Foundation
import SwiftUI

// MARK: - Player-facing copy (#15370, 749: A)

enum AccountDeletionCopy15370 {
    static let completedTitle = "Account Deleted"
    static let completedMessage = "Your Bain Luck account was deleted."
    static let deleteConfirmMessage =
        "This will permanently delete your account, including your predictions, favorites, and preferences. This action cannot be undone."
    static let manualAppleStepsMessage =
        "Your Bain Luck account was deleted. To remove Bain Luck from Apple, open Settings, tap your name, then Sign in with Apple, choose Bain Luck, and tap Stop Using Apple ID."

    static let appleAuthDialogTitle = "Sign in with Apple to finish deleting"
    static let appleAuthDialogMessage =
        "Use Apple to end the link too. If you cannot use Apple, you can still delete your Bain Luck account."
    static let useAppleAndDeleteButton = "Use Apple and delete"
    static let deleteWithoutAppleButton = "Delete without signing in to Apple"

    static let deletionPendingTitle = "Deletion Started"
    static let deletionPendingMessage = "Your account deletion has started and will finish by itself."

    static let appleUnavailableTitle = "Apple Unavailable"
    static let appleUnavailableMessage = "Apple could not be reached. Your account has not been deleted."
    static let tryAgainButton = "Try Again"

    static let wrongAppleAccountTitle = "Wrong Apple Account"
    static let wrongAppleAccountMessage =
        "Use the Apple account you used with Bain Luck. Your account has not been deleted."

    static let genericFailureTitle = "Couldn't Delete Account"
}

// MARK: - Outcome & classification

enum AccountDeletionOutcome15370: Equatable {
    case deleted(manualAppleSteps: Bool)
    case appleAuthorizationRequired
    case pending
    case appleUnavailable
    case wrongAppleAccount
    case failed(message: String)
}

enum AccountDeletionNotice15370: Equatable {
    case completed(manualAppleSteps: Bool)
    case deletionPending
    case appleUnavailable
    case wrongAppleAccount
    case failed(message: String)

    var title: String {
        switch self {
        case .completed:
            return AccountDeletionCopy15370.completedTitle
        case .deletionPending:
            return AccountDeletionCopy15370.deletionPendingTitle
        case .appleUnavailable:
            return AccountDeletionCopy15370.appleUnavailableTitle
        case .wrongAppleAccount:
            return AccountDeletionCopy15370.wrongAppleAccountTitle
        case .failed:
            return AccountDeletionCopy15370.genericFailureTitle
        }
    }

    var message: String {
        switch self {
        case .completed(let manualAppleSteps):
            return manualAppleSteps
                ? AccountDeletionCopy15370.manualAppleStepsMessage
                : AccountDeletionCopy15370.completedMessage
        case .deletionPending:
            return AccountDeletionCopy15370.deletionPendingMessage
        case .appleUnavailable:
            return AccountDeletionCopy15370.appleUnavailableMessage
        case .wrongAppleAccount:
            return AccountDeletionCopy15370.wrongAppleAccountMessage
        case .failed(let message):
            return message
        }
    }
}

enum AccountDeletionFlow15370 {
    static func classify(error: Error) -> AccountDeletionOutcome15370 {
        if let authError = error as? ASAuthorizationError, authError.code == .canceled {
            return .appleAuthorizationRequired
        }
        if case APIError.httpError(let statusCode, let body) = error {
            switch statusCode {
            case 409 where body?.localizedCaseInsensitiveContains("apple_authorization_required") == true:
                return .appleAuthorizationRequired
            case 503 where body?.localizedCaseInsensitiveContains("deletion_pending") == true:
                return .pending
            case 503 where body?.localizedCaseInsensitiveContains("apple") == true:
                return .appleUnavailable
            case 403 where body?.localizedCaseInsensitiveContains("apple") == true:
                return .wrongAppleAccount
            default:
                break
            }
        }
        return .failed(message: PreferencesView.deletionFailureMessage(for: error))
    }

    static func outcome(
        from result: Result<[String: String], Error>,
        manualIfMissing: Bool
    ) -> AccountDeletionOutcome15370 {
        switch result {
        case .success(let body):
            if body["status"] == "deleted" {
                return .deleted(manualAppleSteps: manualIfMissing)
            }
            if body["status"] == "deletion_pending" {
                return .pending
            }
            return .failed(
                message: PreferencesView.deletionFailureMessage(
                    for: APIError.httpError(statusCode: 503, body: body["status"])
                )
            )
        case .failure(let error):
            return classify(error: error)
        }
    }
}

// MARK: - Stateful coordinator for PreferencesView & tests

@MainActor
final class AccountDeletionCoordinator15370: ObservableObject {
    @Published var isDeletingAccount = false
    @Published var showAppleDeletionOptions = false
    @Published var activeNotice: AccountDeletionNotice15370?
    @Published private(set) var isDeleted = false
    @Published private(set) var lastAttempt: (useApple: Bool, manualIfMissing: Bool) = (false, false)

    func startDeletion(
        useApple: Bool = false,
        manualIfMissing: Bool = false,
        using authManager: AuthManager
    ) {
        startDeletion(useApple: useApple, manualIfMissing: manualIfMissing) { useAppleChoice, manualChoice in
            try await authManager.deleteAccount(useApple: useAppleChoice, manualIfMissing: manualChoice)
        }
    }

    func retryLastAttempt(using authManager: AuthManager) {
        startDeletion(
            useApple: lastAttempt.useApple,
            manualIfMissing: lastAttempt.manualIfMissing,
            using: authManager
        )
    }

    func startDeletion(
        useApple: Bool = false,
        manualIfMissing: Bool = false,
        perform: @escaping @MainActor (Bool, Bool) async throws -> Void
    ) {
        guard !isDeletingAccount else { return }
        lastAttempt = (useApple, manualIfMissing)
        isDeletingAccount = true
        activeNotice = nil
        showAppleDeletionOptions = false

        Task { @MainActor [weak self] in
            guard let self else { return }
            defer { self.isDeletingAccount = false }
            do {
                try await perform(useApple, manualIfMissing)
                self.isDeleted = true
                self.activeNotice = .completed(manualAppleSteps: manualIfMissing)
            } catch {
                self.apply(outcome: AccountDeletionFlow15370.classify(error: error))
            }
        }
    }

    /// Synchronous helper for deterministic state/snapshot verification in tests.
    func apply(outcome: AccountDeletionOutcome15370) {
        switch outcome {
        case .deleted(let manualAppleSteps):
            isDeleted = true
            showAppleDeletionOptions = false
            activeNotice = .completed(manualAppleSteps: manualAppleSteps)
        case .appleAuthorizationRequired:
            isDeleted = false
            activeNotice = nil
            showAppleDeletionOptions = true
        case .pending:
            isDeleted = false
            showAppleDeletionOptions = false
            activeNotice = .deletionPending
        case .appleUnavailable:
            isDeleted = false
            showAppleDeletionOptions = false
            activeNotice = .appleUnavailable
        case .wrongAppleAccount:
            isDeleted = false
            showAppleDeletionOptions = false
            activeNotice = .wrongAppleAccount
        case .failed(let message):
            isDeleted = false
            showAppleDeletionOptions = false
            activeNotice = .failed(message: message)
        }
    }
}
