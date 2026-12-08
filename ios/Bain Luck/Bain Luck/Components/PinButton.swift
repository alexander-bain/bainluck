import Combine
import SwiftUI

/// Never `.disabled`: at the pin limit the tap still reaches `togglePin`, which
/// says why nothing was pinned. A dimmed button that ignores taps is the
/// silent path #9495 removed.
struct PinButton: View {
    let type: String
    let id: Int
    var compact: Bool = false
    var firstTapNoteStore: FirstTapActionNoteStore13774 = .shared
    var testTapPublisher13774: AnyPublisher<Void, Never>? = nil
    @EnvironmentObject var pinManager: PinManager
    @Environment(\.isPresented) private var isPresented
    @State private var showManagementAlert = false
    @State private var showPinManagement = false
    @State private var managementMessage = ""
    @State private var managementAlertTitle = "Manage pins"
    @State private var firstTapNoteMessage: String?
    @State private var firstTapNoteDismissTask: Task<Void, Never>?
    @ScaledMetric(relativeTo: .caption) private var compactGlyph12312: CGFloat = 12
    @ScaledMetric(relativeTo: .body) private var fullGlyph12312: CGFloat = 14
    private var glyphSize12312: CGFloat { compact ? min(compactGlyph12312, 22) : min(fullGlyph12312, 30) }

    private var pinned: Bool { pinManager.isPinned(type: type, id: id) }
    private var saving: Bool { pinManager.isSaving(type: type, id: id) }

    private func triggerFirstTapPinNote13774() {
        guard let message = firstTapNoteStore.consumeIfEligible(
            kind: .pin,
            userID: pinManager.boundUserID,
            isAuthenticated: pinManager.isAuthenticated
        ) else {
            return
        }
        firstTapNoteDismissTask?.cancel()
        firstTapNoteMessage = message
        firstTapNoteDismissTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(4))
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 0.2)) {
                firstTapNoteMessage = nil
            }
        }
    }

    private func handlePinOutcome13774(wasPinned: Bool, previousFeedbackID: UUID?) {
        // #10876 — a pin that took is the action its tip teaches.
        if !wasPinned, pinned {
            ContextualTips10876.pinLearned()
            if type == "event" {
                _ = GameAlertsPromptController295A.shared.offerSheet(subjectName: nil)
            }
            triggerFirstTapPinNote13774()
        }
        // A root overlay may sit below a presented detail sheet. Its pin
        // button owns a local limit alert and a sheet above that detail.
        if isPresented, let feedback = pinManager.feedback,
           feedback.id != previousFeedbackID, feedback.managementType == type {
            managementMessage = feedback.message
            managementAlertTitle = feedback.managementAlertTitle
            showManagementAlert = true
            pinManager.feedback = nil
        }
    }

    var body: some View {
        Button {
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            #endif
            let previousFeedbackID = pinManager.feedback?.id
            let wasPinned = pinned
            pinManager.togglePin(type: type, id: id)
            handlePinOutcome13774(wasPinned: wasPinned, previousFeedbackID: previousFeedbackID)
        } label: {
            Group {
                if saving {
                    ProgressView()
                        .controlSize(.small)
                } else {
                    Image(systemName: pinned ? "bookmark.fill" : "bookmark")
                        .font(.system(size: glyphSize12312))
                        .foregroundStyle(pinned ? .orange : .secondary)
                }
            }
            .frame(width: compact ? 28 : 44, height: compact ? 28 : 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .alert(managementAlertTitle, isPresented: $showManagementAlert) {
            Button("Manage pins") { showPinManagement = true }
            Button("Cancel", role: .cancel) { }
        } message: {
            Text(managementMessage)
        }
        .sheet(isPresented: $showPinManagement) {
            PinManagementView(focusType: type).environmentObject(pinManager)
        }
        .onChange(of: pinManager.identityGeneration) { _, _ in
            showManagementAlert = false
            showPinManagement = false
        }
        .accessibilityLabel(saving ? "Pinning" : (pinned ? "Unpin" : "Pin"))
        .firstTapActionNote13774(
            firstTapNoteMessage,
            yOffset: compact ? 30 : 46,
            alignment: .topTrailing,
            accessibilityId: "pin.firstTapNote"
        )
        .zIndex(firstTapNoteMessage == nil ? 0 : 10)
        .onDisappear {
            firstTapNoteDismissTask?.cancel()
        }
        .onReceive(testTapPublisher13774 ?? Empty().eraseToAnyPublisher()) { _ in
            let previousFeedbackID = pinManager.feedback?.id
            let wasPinned = pinned
            pinManager.togglePin(type: type, id: id)
            handlePinOutcome13774(wasPinned: wasPinned, previousFeedbackID: previousFeedbackID)
        }
        // #10876 — the pin tip, on detail-page bookmarks only. Tips/ decides
        // it, so this button never reads the pin limit (#9495).
        .pinTip10876(isDetailAnchor: !compact, pinManager: pinManager, type: type, id: id,
                     localPinUIShowing: showManagementAlert || showPinManagement)
    }
}
