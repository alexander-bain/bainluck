import SwiftUI
#if os(iOS)
import UserNotifications
#endif

struct PinManagementView: View {
    @EnvironmentObject private var pinManager: PinManager
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    #if os(iOS)
    @State private var gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
    @State private var notificationAuthStatus: UNAuthorizationStatus = NotificationManager.shared.cachedAuthorizationStatus
    private let notificationStatusReader: @Sendable () async -> UNAuthorizationStatus
    #if DEBUG
    @State private var pinGameAlertsStateForTest = false
    #endif
    #endif
    #if DEBUG
    @StateObject private var vm: PinManagementViewModel

    private static func makeViewModel() -> PinManagementViewModel {
        if let runtime = PinManagementRuntime9875.shared {
            return PinManagementViewModel(lookup: { pin in await runtime.lookup(pin) })
        }
        return PinManagementViewModel()
    }
    #else
    @StateObject private var vm = PinManagementViewModel()
    #endif
    var focusType: String? = nil

    init(focusType: String? = nil) {
        self.focusType = focusType
        #if os(iOS)
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
        #endif
        #if DEBUG
        _vm = StateObject(wrappedValue: Self.makeViewModel())
        #endif
    }

    #if DEBUG && os(iOS)
    init(
        focusType: String? = nil,
        gameAlertsEnabledForTest: Bool,
        notificationAuthStatusForTest: UNAuthorizationStatus
    ) {
        self.focusType = focusType
        _gameAlertsEnabled = State(initialValue: gameAlertsEnabledForTest)
        _notificationAuthStatus = State(initialValue: notificationAuthStatusForTest)
        _pinGameAlertsStateForTest = State(initialValue: true)
        self.notificationStatusReader = { await NotificationManager.shared.notificationAuthorizationStatus() }
        _vm = StateObject(wrappedValue: Self.makeViewModel())
    }

    init(
        focusType: String? = nil,
        lookupForTest: @escaping PinManagementViewModel.Lookup = PinManagementViewModel.lookupPin,
        notificationStatusReaderForTest: @escaping @Sendable () async -> UNAuthorizationStatus = { await NotificationManager.shared.notificationAuthorizationStatus() }
    ) {
        self.focusType = focusType
        self.notificationStatusReader = notificationStatusReaderForTest
        _vm = StateObject(wrappedValue: PinManagementViewModel(lookup: lookupForTest))
    }
    #endif

    private var orderedTypes: [String] {
        focusType == "future" ? ["future", "event"] : ["event", "future"]
    }

    var body: some View {
        NavigationStack {
            Group {
                if pinManager.loadState == .loading && pinManager.savedPins.isEmpty {
                    ProgressView("Loading pinned items…")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    List {
                        if pinManager.loadState == .failed {
                            Section {
                                Text("Couldn't refresh your pinned items. Known pins are shown below; you can still remove them.")
                                    .foregroundStyle(.secondary)
                                Button("Retry pinned items") { Task { await pinManager.loadPins() } }
                            }
                        }
                        if let feedback = pinManager.feedback {
                            Text(feedback.message)
                                .foregroundStyle(feedback.isWarning ? .orange : .secondary)
                                .accessibilityIdentifier("pinManagementFeedback")
                        }
                        ForEach(orderedTypes, id: \.self) { type in
                            let pins = pinManager.savedPins.filter { $0.type == type }
                            Section(type == "event" ? "Games (\(pins.count))" : "Markets (\(pins.count))") {
                                if pins.isEmpty {
                                    Text(pinManager.loadState == .loaded || pinManager.loadState == .local
                                         ? "No pinned \(type == "event" ? "games" : "markets")"
                                         : "Pinned \(type == "event" ? "games" : "markets") have not loaded yet")
                                        .foregroundStyle(.secondary)
                                }
                                ForEach(pins) { pin in pinRow(pin) }
                            }
                        }
                        #if os(iOS)
                        notificationsSection
                        #endif
                    }
                }
            }
            .navigationTitle("Manage pins")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                        .macPinManagementDoneShortcut()
                }
            }
            .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
        }
        .macPinManagementSheetFrame()
        #if DEBUG
        .safeAreaInset(edge: .bottom) {
            if let runtime = PinManagementRuntime9875.shared {
                PinRuntime9875Controls(runtime: runtime, manager: pinManager)
            }
        }
        #endif
        .task {
            #if os(iOS)
            #if DEBUG
            if !pinGameAlertsStateForTest {
                gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
                notificationAuthStatus = await notificationStatusReader()
            }
            #else
            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
            notificationAuthStatus = await notificationStatusReader()
            #endif
            #endif
            await pinManager.loadPins()
        }
        #if os(iOS)
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active else { return }
            #if DEBUG
            guard !pinGameAlertsStateForTest else { return }
            #endif
            Task {
                notificationAuthStatus = await notificationStatusReader()
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .gameAlertsPreferenceDidChange13083)) { _ in
            #if DEBUG
            guard !pinGameAlertsStateForTest else { return }
            #endif
            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
        }
        #endif
        .task(id: pinManager.savedPins) { await vm.load(pinManager.savedPins) }
        .onChange(of: pinManager.identityGeneration) { _, _ in dismiss() }
    }

    #if os(iOS)
    private var notificationsSection: some View {
        Section("Notifications") {
            Toggle(isOn: Binding(
                get: { gameAlertsEnabled },
                set: { enabled in
                    gameAlertsEnabled = enabled
                    if enabled {
                        Task {
                            let status = await GameAlertsPreference13083.shared.optInAndRequestPermission()
                            notificationAuthStatus = status
                            gameAlertsEnabled = GameAlertsPreference13083.shared.isEnabled
                        }
                    } else {
                        GameAlertsPreference13083.shared.setEnabled(false)
                    }
                }
            )) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Game alerts")
                        .font(.body.weight(.medium))
                        .fixedSize(horizontal: false, vertical: true)
                    Text(GameAlertsPreference13083.subtitle)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .tint(Color.accentColor)
            .accessibilityIdentifier("pinManagement.gameAlertsToggle")

            if notificationAuthStatus == .denied {
                Button {
                    GameAlertsPreference13083.openAppNotificationSettings()
                } label: {
                    HStack(alignment: .center, spacing: 8) {
                        Text(GameAlertsPreference13083.settingsOffActionTitle)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(Color.orange)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(Color.orange)
                    }
                }
                .accessibilityIdentifier("pinManagement.gameAlertsOpenSettings")
            }
        }
    }
    #endif

    private func pinRow(_ pin: SavedPin) -> some View {
        let isAvailable: Bool = {
            if case .available = vm.metadata[pin] { return true }
            return false
        }()
        let isPending = vm.metadata[pin] == nil

        return HStack(spacing: 12) {
            Group {
                if isAvailable || isPending {
                    NavigationLink(value: pin.type == "event"
                                   ? Route.eventDetail(id: pin.value) : Route.futuresDetail(id: pin.value)) {
                        Text(pin.displayTitle(for: vm.metadata[pin])).font(.body.weight(.medium))
                    }
                    .disabled(!isAvailable)
                } else {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(pin.displayTitle(for: vm.metadata[pin])).font(.body.weight(.medium))
                        switch vm.metadata[pin] {
                        case .unavailable:
                            Text("Details are no longer available. You can remove this pin.")
                                .font(.caption).foregroundStyle(.secondary)
                        case .failed:
                            Text("Couldn't load details. You can still remove this pin.")
                                .font(.caption).foregroundStyle(.secondary)
                            Button("Retry details") { Task { await vm.load(pinManager.savedPins, retryFailed: true) } }
                                .font(.caption)
                                .noteReviewPromptTrouble12304()
                        default:
                            EmptyView()
                        }
                    }
                }
            }
            Spacer(minLength: 0)
            Button {
                pinManager.togglePin(type: pin.type, id: pin.value)
            } label: {
                if pinManager.isSaving(type: pin.type, id: pin.value) {
                    ProgressView().controlSize(.small)
                } else {
                    Text("Remove")
                }
            }
            .buttonStyle(.bordered)
            .disabled(pinManager.isSaving(type: pin.type, id: pin.value))
            .accessibilityLabel(pin.removeLabel(for: vm.metadata[pin]))
            .accessibilityIdentifier("removePin.\(pin.id)")
        }
        .frame(minHeight: 44)
        .accessibilityIdentifier("savedPin.\(pin.id)")
        .macPinManagementRowMenu(
            pin: pin,
            metadata: vm.metadata[pin],
            isSaving: pinManager.isSaving(type: pin.type, id: pin.value),
            onRetryDetails: { Task { await vm.load(pinManager.savedPins, retryFailed: true) } },
            onRemove: { pinManager.togglePin(type: pin.type, id: pin.value) }
        )
    }
}
