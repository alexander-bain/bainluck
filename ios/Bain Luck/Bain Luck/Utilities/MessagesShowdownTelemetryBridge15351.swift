import Foundation

/// Privacy-safe App Group telemetry bridge for the Messages Showdown extension (`#15351`).
/// Records only coarse trial lifecycle counts (`item_id = "showdown"`, `content_type = "game"`,
/// `surface = "messages"` — never `round_code`, never names, never scores) and buffers them in
/// `group.com.bainluck.Bain-Luck` so the main app flushes them through `AnalyticsService.log`
/// strictly under `TelemetryConsent` + `AnalyticsPrivacy.sanitize` with zero Firebase SDK in the extension.
nonisolated enum MessagesShowdownTelemetryBridge15351 {
    static let queueKey = "bl_15351_messages_showdown_telemetry_queue"
    static let maxBuffered = 64

    enum EventName: String, Codable, Sendable, CaseIterable {
        case started = "messages_showdown_started"
        case completed = "messages_showdown_completed"
        case composerInserted = "messages_showdown_composer_inserted"
        case replySubmitted = "messages_showdown_reply_submitted"
        case share = "share"
    }

    struct BufferedEvent: Codable, Equatable, Sendable {
        let name: String
        let status: String
        let method: String
        let surface: String
        let source: String
        let contentType: String
        let itemId: String
        let sourceSection: String

        var parameters: [String: Any] {
            if name == EventName.share.rawValue {
                return [
                    "content_type": contentType,
                    "item_id": itemId,
                    "method": method,
                    "source_section": sourceSection,
                    "surface": surface,
                ]
            }
            return [
                "status": status,
                "method": method,
                "surface": surface,
                "source": source,
                "content_type": contentType,
                "item_id": itemId,
            ]
        }
    }

    static func record(
        _ event: EventName,
        phase: ShowdownLinkURL15350.MessagesPhaseCampaign,
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        let entry = BufferedEvent(
            name: event.rawValue,
            status: phase.rawValue,
            method: "imessage_ext",
            surface: "messages",
            source: "messages",
            contentType: OutgoingShareContentType14758.game.rawValue,
            itemId: "showdown",
            sourceSection: phase.rawValue
        )
        var existing = load(from: defaults)
        existing.append(entry)
        if existing.count > maxBuffered {
            existing = Array(existing.suffix(maxBuffered))
        }
        if let encoded = try? JSONEncoder().encode(existing) {
            defaults.set(encoded, forKey: queueKey)
        }
    }

    static func load(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) -> [BufferedEvent] {
        guard let data = defaults.data(forKey: queueKey),
              let decoded = try? JSONDecoder().decode([BufferedEvent].self, from: data) else {
            return []
        }
        return decoded
    }

    static func drain(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) -> [BufferedEvent] {
        let items = load(from: defaults)
        if !items.isEmpty {
            defaults.removeObject(forKey: queueKey)
        }
        return items
    }
}
