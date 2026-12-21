import Foundation

/// Privacy-safe App Group telemetry bridge for the Messages Showdown extension (`#15351`).
/// Records only coarse trial lifecycle counts (`item_id = "showdown"`, `content_type = "game"`,
/// `surface = "messages"` — never `round_code`, never names, never scores) and buffers them in
/// `group.com.bainluck.Bain-Luck` so the main app flushes them through `AnalyticsService.log`
/// strictly under `TelemetryConsent` + `AnalyticsPrivacy.sanitize` with zero Firebase SDK in the extension.
nonisolated enum MessagesShowdownTelemetryBridge15351 {
    static let queueKey = "bl_15351_messages_showdown_telemetry_queue"
    static let consentStateKey = "bl_15351_messages_showdown_consent_state"
    static let firstUnansweredKey = "bl_15351_messages_showdown_first_unanswered_epoch"
    static let maxBuffered = 64
    static let retentionSeconds: TimeInterval = 30 * 86_400

    enum SharedConsentState: String, Sendable {
        case unanswered
        case granted
        case declined
    }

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
        let occurredAtEpoch: TimeInterval

        init(
            name: String,
            status: String,
            method: String,
            surface: String,
            source: String,
            contentType: String,
            itemId: String,
            sourceSection: String,
            occurredAtEpoch: TimeInterval = Date().timeIntervalSince1970
        ) {
            self.name = name
            self.status = status
            self.method = method
            self.surface = surface
            self.source = source
            self.contentType = contentType
            self.itemId = itemId
            self.sourceSection = sourceSection
            self.occurredAtEpoch = occurredAtEpoch
        }

        private enum CodingKeys: String, CodingKey {
            case name
            case status
            case method
            case surface
            case source
            case contentType
            case itemId
            case sourceSection
            case occurredAtEpoch
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            name = try c.decode(String.self, forKey: .name)
            status = try c.decode(String.self, forKey: .status)
            method = try c.decode(String.self, forKey: .method)
            surface = try c.decode(String.self, forKey: .surface)
            source = try c.decode(String.self, forKey: .source)
            contentType = try c.decode(String.self, forKey: .contentType)
            itemId = try c.decode(String.self, forKey: .itemId)
            sourceSection = try c.decode(String.self, forKey: .sourceSection)
            occurredAtEpoch = try c.decodeIfPresent(TimeInterval.self, forKey: .occurredAtEpoch)
                ?? Date().timeIntervalSince1970
        }

        var parameters: [String: Any] {
            if name == EventName.share.rawValue {
                return [
                    "content_type": contentType,
                    "item_id": itemId,
                    "method": method,
                    "source_section": sourceSection,
                    "surface": surface,
                    "occurred_at_epoch": Int(occurredAtEpoch),
                ]
            }
            return [
                "status": status,
                "method": method,
                "surface": surface,
                "source": source,
                "content_type": contentType,
                "item_id": itemId,
                "occurred_at_epoch": Int(occurredAtEpoch),
            ]
        }
    }

    static func consentState(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) -> SharedConsentState {
        guard let raw = defaults.string(forKey: consentStateKey),
              let parsed = SharedConsentState(rawValue: raw) else {
            return .unanswered
        }
        return parsed
    }

    /// Mirrors main-app `TelemetryConsent` state into shared App Group storage so the
    /// Messages extension discards refused activity immediately and bounds unanswered buffering.
    static func syncConsentLevelRaw(
        _ rawLevel: String?,
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        now: Date = Date()
    ) {
        switch rawLevel {
        case "none":
            defaults.set(SharedConsentState.declined.rawValue, forKey: consentStateKey)
            clear(from: defaults)
        case "all", "analytics":
            defaults.set(SharedConsentState.granted.rawValue, forKey: consentStateKey)
        default:
            defaults.removeObject(forKey: consentStateKey)
            let epoch = now.timeIntervalSince1970
            if defaults.object(forKey: firstUnansweredKey) == nil {
                defaults.set(epoch, forKey: firstUnansweredKey)
            }
            _ = purgeIfExpired(defaults: defaults, now: now)
        }
    }

    @discardableResult
    static func purgeIfExpired(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        now: Date = Date()
    ) -> Bool {
        guard consentState(from: defaults) == .unanswered,
              let firstOpen = defaults.object(forKey: firstUnansweredKey) as? TimeInterval else {
            return false
        }
        guard now.timeIntervalSince1970 - firstOpen >= retentionSeconds else {
            return false
        }
        defaults.removeObject(forKey: queueKey)
        return true
    }

    static func clear(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        defaults.removeObject(forKey: queueKey)
    }

    static func resetForTests(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        defaults.removeObject(forKey: queueKey)
        defaults.removeObject(forKey: consentStateKey)
        defaults.removeObject(forKey: firstUnansweredKey)
    }

    static func record(
        _ event: EventName,
        phase: ShowdownLinkURL15350.MessagesPhaseCampaign,
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        now: Date = Date()
    ) {
        let state = consentState(from: defaults)
        guard state != .declined else {
            clear(from: defaults)
            return
        }
        let timestamp = now.timeIntervalSince1970
        if state == .unanswered {
            if defaults.object(forKey: firstUnansweredKey) == nil {
                defaults.set(timestamp, forKey: firstUnansweredKey)
            }
            if purgeIfExpired(defaults: defaults, now: now) {
                return
            }
        }
        let entry = BufferedEvent(
            name: event.rawValue,
            status: phase.rawValue,
            method: "imessage_ext",
            surface: "messages",
            source: "messages",
            contentType: OutgoingShareContentType14758.game.rawValue,
            itemId: "showdown",
            sourceSection: phase.rawValue,
            occurredAtEpoch: timestamp
        )
        var existing = load(from: defaults, now: now)
        existing.append(entry)
        if existing.count > maxBuffered {
            existing = Array(existing.suffix(maxBuffered))
        }
        if let encoded = try? JSONEncoder().encode(existing) {
            defaults.set(encoded, forKey: queueKey)
        }
    }

    static func load(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        now: Date = Date()
    ) -> [BufferedEvent] {
        guard consentState(from: defaults) != .declined else {
            clear(from: defaults)
            return []
        }
        guard !purgeIfExpired(defaults: defaults, now: now) else {
            return []
        }
        guard let data = defaults.data(forKey: queueKey),
              let decoded = try? JSONDecoder().decode([BufferedEvent].self, from: data) else {
            return []
        }
        let cutoff = now.timeIntervalSince1970 - retentionSeconds
        return decoded.filter { $0.occurredAtEpoch > cutoff }
    }

    static func drain(
        from defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults(),
        now: Date = Date()
    ) -> [BufferedEvent] {
        let items = load(from: defaults, now: now)
        defaults.removeObject(forKey: queueKey)
        return items
    }
}
