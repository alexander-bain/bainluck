import SwiftUI

struct EventModelsView: View {
    let eventId: Int

    @State private var event: EventDetail?
    @State private var history: EventHistoryResponse?
    @State private var loading: Bool
    @State private var error: String?

    init(
        eventId: Int,
        preloadedEvent: EventDetail? = nil,
        preloadedHistory: EventHistoryResponse? = nil
    ) {
        self.eventId = eventId
        _event = State(initialValue: preloadedEvent)
        _history = State(initialValue: preloadedHistory)
        _loading = State(initialValue: preloadedEvent == nil || preloadedHistory == nil)
    }

    var body: some View {
        Group {
            if loading {
                ProgressView()
            } else if let error {
                VStack(spacing: 12) {
                    Image(systemName: "exclamationmark.triangle")
                        .font(.largeTitle)
                        .foregroundStyle(.secondary)
                    Text(error)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .padding()
            } else if let event {
                content(event)
            }
        }
        .navigationTitle("Probability Sources")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .task {
            guard event == nil || history == nil else { return }
            await load()
        }
    }

    @ViewBuilder
    private func content(_ event: EventDetail) -> some View {
        let isFinished = EventState.isFinished(event.status)
        ScrollView {
            VStack(spacing: 16) {
                Text("\(event.homeTeam) vs \(event.awayTeam)")
                    .font(.headline)
                    .padding(.top)

                ForEach(sources, id: \.key) { source in
                    sourceCard(source, isFinished: isFinished)
                }
            }
            .padding(.horizontal)
            .padding(.bottom, 32)
        }
    }

    private var sources: [(key: String, info: WinProbSourceInfo, value: Double?)] {
        guard let history else { return [] }
        let sourceInfos = history.winProbSources ?? [:]
        let sourceValues = event?.winProbabilitySources ?? [:]

        return sourceInfos.map { (key, info) in
            let value = sourceValues[key]?.value?.doubleValue
            return (key: key, info: info, value: value)
        }.sorted { ($0.info.displayName ?? "") < ($1.info.displayName ?? "") }
    }

    private func sourceCard(_ source: (key: String, info: WinProbSourceInfo, value: Double?), isFinished: Bool) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Circle()
                    .fill(Color(hex: source.info.color ?? "#888888"))
                    .frame(width: 10, height: 10)
                Text(source.info.displayName ?? source.key.capitalized)
                    .font(.subheadline.weight(.semibold))
                if let type = source.info.type {
                    Text(type.capitalized)
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.systemGray5, in: Capsule())
                }
                Spacer()
                if !isFinished, let value = source.value {
                    Text(formatProbability(value))
                        .font(.title3.weight(.bold).monospacedDigit())
                }
            }

            if let attribution = source.info.attribution, !attribution.isEmpty {
                Text("Source: \(attribution)")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
        }
        .padding()
        .background(Color.systemGray6, in: RoundedRectangle(cornerRadius: 12))
    }

    private func load() async {
        do {
            async let eventReq = APIClient.shared.fetchEvent(id: eventId)
            async let historyReq = APIClient.shared.fetchEventHistory(id: eventId, hours: 24, range: "since_start")
            let (e, initialHistory) = try await (eventReq, historyReq)
            var resolvedHistory = initialHistory
            if OddsChartView.needsFullHistoryUpgrade(
                status: e.status,
                commenceTime: e.commenceTime?.asDate,
                history: initialHistory,
                selectedRange: .sinceStart
            ), let fullHistory = try? await APIClient.shared.fetchEventHistory(id: eventId, hours: 24, range: "all") {
                resolvedHistory = fullHistory
            }
            event = e
            history = resolvedHistory
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }
}

