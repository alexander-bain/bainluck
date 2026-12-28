import Foundation

// MARK: - Feed Response

/// Empty decode target used to skip malformed feed items without failing the whole response.
private nonisolated struct SkipOne: Decodable, Sendable {}

/// The backend's bounded, identity-free feed cache metadata (L2-238).
///
/// Every `/api/feed` return path emits this via `build_feed_cache_metadata`.
/// Only `status` is guaranteed; the rest are conditional, so all of it decodes
/// tolerantly — a malformed object must never fail the whole feed.
nonisolated struct FeedCacheMetadata: Decodable, Sendable {
    let status: String?
    let ttlSeconds: Int?
    let staleTtlSeconds: Int?
    let reason: String?

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try? c.decodeIfPresent(String.self, forKey: .status)
        ttlSeconds = try? c.decodeIfPresent(Int.self, forKey: .ttlSeconds)
        staleTtlSeconds = try? c.decodeIfPresent(Int.self, forKey: .staleTtlSeconds)
        reason = try? c.decodeIfPresent(String.self, forKey: .reason)
    }

    private enum CodingKeys: String, CodingKey {
        case status, ttlSeconds, staleTtlSeconds, reason
    }
}

/// #5105: where the seated opening ends on an offset-0 page, as the server said it.
///
/// It is a GLOBAL 0-based position in the whole ranked deck, never an index into
/// one page: every offset page of one deck carries the same value, so a boundary
/// past this page's end (a long opening) or before its offset (a later page) is
/// ordinary. Three states are kept apart on purpose. `absent` is an older backend
/// or the options-OFF path: no section opinion, render exactly as before.
/// `invalid` is a field that was present but unusable (negative, not an integer):
/// it must not be guessed into a boundary, so it reads like `absent`. `at(0)` is a
/// real answer — the whole deck is continuation.
nonisolated enum FeedContinuationStart: Equatable, Sendable {
    case absent
    case invalid
    case at(Int)
}

/// #5105: which side of the seated-opening boundary the server placed a card on.
nonisolated enum FeedSection: Equatable, Sendable {
    case opening
    case continuation
}

/// Paginated Discover feed response containing event and futures cards.
nonisolated struct FeedResponse: Decodable, Sendable {
    let items: [FeedItem]
    let total: Int
    let limit: Int
    let offset: Int
    let hasMore: Bool
    /// L2-238: bounded cache metadata. Nil on a pre-metadata payload.
    let cache: FeedCacheMetadata?
    /// L2-238: present ONLY when the build was not complete.
    let buildQuality: String?
    let degradedReason: String?
    /// #4110: which ordered list this response is. Changes iff ordered
    /// MEMBERSHIP changes — never on a price, probability, score or reason move.
    /// Absent is a real state, not a legacy shim: an older backend, and every
    /// empty refusal, deliberately carry no token so three different failures are
    /// not reconciled as one agreed ordering. See `DiscoverFeedReconcile`.
    let edition: String?
    /// #5102: what the server did with a requested edition — `pinned`, `expired`,
    /// `superseded` or `invalidated`. Nil when no edition was requested (or on an
    /// older backend). Only `pinned` means this page continues the requested order.
    let editionStatus: String?
    /// #5105: the seated-opening boundary, as a GLOBAL deck position. A card's
    /// section is `offset + rawPositions[i] >= start`, read on the server's own
    /// array: membership belongs to the edition, not to the compacted array.
    let continuationStart: FeedContinuationStart
    /// #5105: each decoded item's ORIGINAL slot in the server's `items` array.
    /// A malformed row is skipped while decoding, so `items[i]` is not raw slot `i`
    /// once anything has been dropped; the boundary must be read through this.
    let rawPositions: [Int]
    /// #14346: the server's sentence for a reader whose hidden sports leave less than one
    /// page of cards. Nil for everyone else, and on an older backend.
    let hiddenSportsNotice: String?

    /// The edition status meaning the requested order was held for this page.
    static let pinnedEditionStatus = "pinned"

    /// #5105: how many of the SURVIVING decoded items on this page sit before
    /// the boundary. Nil when the server stated no usable boundary (absent or
    /// invalid), so the caller keeps the legacy single-list rendering.
    var openingItemCount: Int? {
        guard case .at(let start) = continuationStart else { return nil }
        return rawPositions.prefix { offset + $0 < start }.count
    }

    /// The cache status the backend uses for the truthful no-data terminal.
    static let unavailableCacheStatus = "unavailable"
    /// The build quality the backend reports for a whole, publishable build.
    static let completeBuildQuality = "complete"

    /// L2-238: the backend explicitly typed this response UNAVAILABLE — a
    /// singleflight waiter ran out of budget with no last-good to serve, so the
    /// body carries `items: []` / `has_more: false` while knowing NOTHING about
    /// the feed. It is a transient, retryable terminal, not an exhausted feed.
    ///
    /// Deliberately keyed on the exact status and nothing else. A `last_good`
    /// payload can carry `reason: "redis_unavailable"` while serving real cards;
    /// matching on the reason would blank a working feed. An absent or malformed
    /// `cache` reads as available, so an older backend stays compatible and no
    /// missing metadata can fabricate this state.
    var isUnavailable: Bool {
        cache?.status == Self.unavailableCacheStatus
    }

    /// L2-238: the backend flagged this as a degraded/partial build. It refuses
    /// to publish such a build as shared truth server-side; an EMPTY one must not
    /// be allowed to blank an already-rendered generation client-side either.
    var isDegradedBuild: Bool {
        guard let quality = buildQuality, !quality.isEmpty else { return false }
        return quality != Self.completeBuildQuality
    }

    /// L2-238: whether this payload may replace/extend what is already rendered.
    /// Genuine exhaustion (a COMPLETE build with no items) still applies — that
    /// is the one empty response that honestly means "all caught up".
    func mayReplaceRendered(hasRenderedItems: Bool) -> Bool {
        if isUnavailable { return false }
        if isDegradedBuild, items.isEmpty, hasRenderedItems { return false }
        return true
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        total = try c.decodeIfPresent(Int.self, forKey: .total) ?? 0
        limit = try c.decodeIfPresent(Int.self, forKey: .limit) ?? 50
        offset = try c.decodeIfPresent(Int.self, forKey: .offset) ?? 0
        hasMore = try c.decodeIfPresent(Bool.self, forKey: .hasMore) ?? false
        // Tolerant: malformed metadata degrades to "no metadata", never to a
        // decode failure that would take the whole feed down with it.
        cache = try? c.decodeIfPresent(FeedCacheMetadata.self, forKey: .cache)
        buildQuality = try? c.decodeIfPresent(String.self, forKey: .buildQuality)
        degradedReason = try? c.decodeIfPresent(String.self, forKey: .degradedReason)
        // #4110: tolerant for the same reason as the three above — a malformed
        // token degrades to ABSENT, which `DiscoverFeedReconcile` reads as "the
        // server states no ordering opinion" and reconciles. The one thing it
        // must never do is take the whole feed down over a string.
        edition = try? c.decodeIfPresent(String.self, forKey: .edition)
        editionStatus = try? c.decodeIfPresent(String.self, forKey: .editionStatus)
        hiddenSportsNotice = try? c.decodeIfPresent(String.self, forKey: .hiddenSportsNotice)

        var itemsContainer = try c.nestedUnkeyedContainer(forKey: .items)
        var decoded: [FeedItem] = []
        var positions: [Int] = []
        var rawCount = 0
        while !itemsContainer.isAtEnd {
            if let item = try? itemsContainer.decode(FeedItem.self) {
                decoded.append(item)
                positions.append(rawCount)
            } else {
                _ = try? itemsContainer.decode(SkipOne.self)
            }
            rawCount += 1
        }
        items = decoded
        rawPositions = positions

        // #5105: tolerant like every field above, but an unusable value is
        // remembered as `invalid` rather than collapsed into absence or zero.
        if !c.contains(.continuationStart) || (try? c.decodeNil(forKey: .continuationStart)) == true {
            continuationStart = .absent
        } else if let start = try? c.decode(Int.self, forKey: .continuationStart),
                  start >= 0 {
            continuationStart = .at(start)
        } else {
            continuationStart = .invalid
        }
    }

    private enum CodingKeys: String, CodingKey {
        case items, total, limit, offset, hasMore, cache, buildQuality, degradedReason
        case edition, editionStatus, continuationStart, hiddenSportsNotice
    }
}

/// Per-day Sports tab feed response served by `GET /api/feed/sports-day` (#14515).
nonisolated struct SportsDayFeedResponse: Decodable, Sendable {
    let day: String
    let dayKind: String
    let timezone: String
    let windowStartUtc: String?
    let windowEndUtc: String?
    let total: Int
    let candidateCount: Int?
    let truncated: Bool
    let items: [FeedItem]

    init(
        day: String,
        dayKind: String,
        timezone: String = "UTC",
        windowStartUtc: String? = nil,
        windowEndUtc: String? = nil,
        total: Int? = nil,
        candidateCount: Int? = nil,
        truncated: Bool = false,
        items: [FeedItem]
    ) {
        self.day = day
        self.dayKind = dayKind
        self.timezone = timezone
        self.windowStartUtc = windowStartUtc
        self.windowEndUtc = windowEndUtc
        self.total = total ?? items.count
        self.candidateCount = candidateCount
        self.truncated = truncated
        self.items = items
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        day = (try? c.decodeIfPresent(String.self, forKey: .day)) ?? ""
        dayKind = (try? c.decodeIfPresent(String.self, forKey: .dayKind)) ?? "future"
        timezone = (try? c.decodeIfPresent(String.self, forKey: .timezone)) ?? "UTC"
        windowStartUtc = try? c.decodeIfPresent(String.self, forKey: .windowStartUtc)
        windowEndUtc = try? c.decodeIfPresent(String.self, forKey: .windowEndUtc)
        total = try c.decodeIfPresent(Int.self, forKey: .total) ?? 0
        candidateCount = try? c.decodeIfPresent(Int.self, forKey: .candidateCount)
        truncated = (try? c.decodeIfPresent(Bool.self, forKey: .truncated)) ?? false
        var itemsContainer = try c.nestedUnkeyedContainer(forKey: .items)
        var decoded: [FeedItem] = []
        while !itemsContainer.isAtEnd {
            if let item = try? itemsContainer.decode(FeedItem.self) {
                decoded.append(item)
            } else {
                _ = try? itemsContainer.decode(SkipOne.self)
            }
        }
        items = decoded
    }

    private enum CodingKeys: String, CodingKey {
        case day, dayKind, timezone, windowStartUtc, windowEndUtc, total, candidateCount, truncated, items
    }
}

// MARK: - Discover Interaction Capture

/// Batched request body for sending Discover feed interaction events.
nonisolated struct DiscoverInteractionRequest: Encodable, Sendable {
    let interactions: [DiscoverInteractionEvent]
}

/// Analytics-style interaction event captured from a Discover feed card.
nonisolated struct DiscoverInteractionEvent: Encodable, Sendable {
    let action: String
    let itemType: String
    let itemId: String
    let category: String
    let itemName: String?
    let score: Int?
    let rank: Int?
    let surface: String
    let source: String?
}

// MARK: - Feed Item (Polymorphic)

/// Deterministic monogram metadata served on `/api/feed` (`image_monogram`, #12659 / #12840).
nonisolated struct DiscoverImageMonogram: Decodable, Equatable, Sendable {
    let initials: String
    let label: String
    let kind: String
    let bgHex: String
    let accentHex: String

    private enum CodingKeys: String, CodingKey {
        case initials, label, kind, bgHex, accentHex
        case bgHexSnake = "bg_hex"
        case accentHexSnake = "accent_hex"
    }

    init(initials: String, label: String, kind: String, bgHex: String, accentHex: String) {
        self.initials = initials
        self.label = label
        self.kind = kind
        self.bgHex = bgHex
        self.accentHex = accentHex
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        initials = try c.decode(String.self, forKey: .initials)
        label = (try? c.decodeIfPresent(String.self, forKey: .label)) ?? ""
        kind = (try? c.decodeIfPresent(String.self, forKey: .kind)) ?? "topic"
        bgHex = (try? c.decodeIfPresent(String.self, forKey: .bgHex))
            ?? (try? c.decodeIfPresent(String.self, forKey: .bgHexSnake))
            ?? "#1e293b"
        accentHex = (try? c.decodeIfPresent(String.self, forKey: .accentHex))
            ?? (try? c.decodeIfPresent(String.self, forKey: .accentHexSnake))
            ?? "#475569"
    }
}

/// Polymorphic feed card wrapper for either a sports event or a futures market.
nonisolated struct FeedBundle: Decodable, Sendable {
    let id: String
    let title: String
    /// Existing backend context; absent on older cached bundles.
    let sharedQuestion: String?
    let items: [FeedItem]
    let kind: String?
    let comparisonTheme: String?
    /// #9925: the published collection this theme's whole preview sits on, as
    /// the server proved it. Absent = no link; the card never guesses one.
    let collectionRef: FeedThemeCollectionRef?
    /// #12642: optional paired-metric grouped card payload (`paired_bars_top5_expandable` / `podium_and_tiers`).
    let pairedMetricSet: PairedMetricSet?
    let visualForm: String?
    /// Discover round-up contract (`data.roundup`) for `kind == "roundup"` containers.
    let roundupContract: FeedRoundupContract?
    /// #12840 / #12825: bundle-level verified banner art (`image_url`, `image_presentation`, `image_monogram`).
    let imageUrl: String?
    let imagePresentation: String?
    let imageMonogram: DiscoverImageMonogram?

    private nonisolated struct RoundupPairedEnvelope: Decodable {
        let pairedMetricSet: PairedMetricSet?
        let visualForm: String?

        private enum CodingKeys: String, CodingKey {
            case pairedMetricSet
            case pairedMetricSetSnake = "paired_metric_set"
            case visualForm
            case visualFormSnake = "visual_form"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            pairedMetricSet = (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSet))
                ?? (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSetSnake))
            visualForm = (try? c.decodeIfPresent(String.self, forKey: .visualForm))
                ?? (try? c.decodeIfPresent(String.self, forKey: .visualFormSnake))
        }
    }

    enum CodingKeys: String, CodingKey {
        case id, title, sharedQuestion, items, kind, comparisonTheme, collectionRef
        case sharedQuestionSnake = "shared_question"
        case comparisonThemeSnake = "comparison_theme"
        case collectionRefSnake = "collection_ref"
        case pairedMetricSet
        case pairedMetricSetSnake = "paired_metric_set"
        case visualForm
        case visualFormSnake = "visual_form"
        case roundup
        case imageUrl
        case imageUrlSnake = "image_url"
        case imagePresentation
        case imagePresentationSnake = "image_presentation"
        case imageMonogram
        case imageMonogramSnake = "image_monogram"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? UUID().uuidString
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        sharedQuestion = (try? c.decodeIfPresent(String.self, forKey: .sharedQuestion))
            ?? (try? c.decodeIfPresent(String.self, forKey: .sharedQuestionSnake))
        items = (try? c.decodeIfPresent([FeedItem].self, forKey: .items)) ?? []
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
        comparisonTheme = (try? c.decodeIfPresent(String.self, forKey: .comparisonTheme))
            ?? (try? c.decodeIfPresent(String.self, forKey: .comparisonThemeSnake))
        // Optional enrichment: a malformed ref costs the link, never the bundle.
        collectionRef = (try? c.decodeIfPresent(FeedThemeCollectionRef.self, forKey: .collectionRef))
            ?? (try? c.decodeIfPresent(FeedThemeCollectionRef.self, forKey: .collectionRefSnake))
        let nestedRoundup = (try? c.decodeIfPresent(RoundupPairedEnvelope.self, forKey: .roundup)) ?? nil
        roundupContract = (try? c.decodeIfPresent(FeedRoundupContract.self, forKey: .roundup)) ?? nil
        pairedMetricSet = (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSet))
            ?? (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSetSnake))
            ?? nestedRoundup?.pairedMetricSet
        visualForm = (try? c.decodeIfPresent(String.self, forKey: .visualForm))
            ?? (try? c.decodeIfPresent(String.self, forKey: .visualFormSnake))
            ?? nestedRoundup?.visualForm
            ?? pairedMetricSet?.preferredVisualForm
        imageUrl = (try? c.decodeIfPresent(String.self, forKey: .imageUrl))
            ?? (try? c.decodeIfPresent(String.self, forKey: .imageUrlSnake))
        imagePresentation = (try? c.decodeIfPresent(String.self, forKey: .imagePresentation))
            ?? (try? c.decodeIfPresent(String.self, forKey: .imagePresentationSnake))
        imageMonogram = (try? c.decodeIfPresent(DiscoverImageMonogram.self, forKey: .imageMonogram))
            ?? (try? c.decodeIfPresent(DiscoverImageMonogram.self, forKey: .imageMonogramSnake))
    }

    /// Memberwise init so a sanitized bundle can be rebuilt with a lifecycle-
    /// admitted child list while preserving identity, title, kind, and comparison
    /// theme (C29 P2 — see `withItems`).
    init(
        id: String,
        title: String,
        items: [FeedItem],
        kind: String?,
        comparisonTheme: String?,
        sharedQuestion: String? = nil,
        collectionRef: FeedThemeCollectionRef? = nil,
        pairedMetricSet: PairedMetricSet? = nil,
        visualForm: String? = nil,
        roundupContract: FeedRoundupContract? = nil,
        imageUrl: String? = nil,
        imagePresentation: String? = nil,
        imageMonogram: DiscoverImageMonogram? = nil
    ) {
        self.id = id
        self.title = title
        self.sharedQuestion = sharedQuestion
        self.items = items
        self.kind = kind
        self.comparisonTheme = comparisonTheme
        self.collectionRef = collectionRef
        self.pairedMetricSet = pairedMetricSet
        self.visualForm = visualForm
        self.roundupContract = roundupContract
        self.imageUrl = imageUrl
        self.imagePresentation = imagePresentation
        self.imageMonogram = imageMonogram
    }

    /// Rebuild the bundle with a new child list, preserving all other metadata
    /// (C29 P2). Used to carry ONLY lifecycle-eligible children through category
    /// derivation, cooldown, interleaving, grouping, rendering, and analytics so
    /// every consumer derives its primary/category from the first ELIGIBLE child,
    /// never a stale raw first child.
    func withItems(_ newItems: [FeedItem]) -> FeedBundle {
        FeedBundle(
            id: id,
            title: title,
            items: newItems,
            kind: kind,
            comparisonTheme: comparisonTheme,
            sharedQuestion: sharedQuestion,
            collectionRef: collectionRef,
            pairedMetricSet: pairedMetricSet,
            visualForm: visualForm,
            roundupContract: roundupContract,
            imageUrl: imageUrl,
            imagePresentation: imagePresentation,
            imageMonogram: imageMonogram
        )
    }

    /// #9925: the link a grouped card may draw. Theme bundles only, as on web
    /// (`ThemeBundleCard`); a comparison bundle never links, whatever it carries.
    var themeCollectionRef: FeedThemeCollectionRef? {
        kind == "theme" ? collectionRef : nil
    }

    /// Verified container link for `kind == "roundup"` cards (`RoundupCard`).
    var roundupCollectionRef: FeedThemeCollectionRef? {
        kind == "roundup" ? collectionRef : nil
    }

    /// True when this `roundup` bundle has both a verified `collection_ref` and a
    /// readable `FeedRoundupContract` or `MachineryCardContract` (`RoundupCard`: no container, no card).
    var admitsRoundupCard: Bool {
        guard kind == "roundup", let ref = roundupCollectionRef else { return false }
        if roundupContract?.machineryCard != nil { return true }
        if roundupContract?.hasUnknownLookFallback == true || roundupContract?.kitCard != nil {
            if DiscoverRoundupCardModel.build(
                title: title,
                contract: roundupContract,
                fallbackKicker: ref.name,
                fallbackFooter: DiscoverRoundupCardModel.fallbackFooter(for: ref),
                allowFlexibleRowCount: true
            ) != nil {
                return true
            }
            return items.contains { $0.futures != nil || $0.event != nil }
        }
        return DiscoverRoundupCardModel.build(title: title, contract: roundupContract) != nil
    }
}

/// #9925: where a theme card's "View collection" goes — the feed's
/// `collection_ref` (`backend/app/utils/theme_collection_ref.py`, web
/// `FeedThemeCollectionRef`). `name` is the collection's own name, not the
/// card's header; `collectionCount` is the page's full shown count, not the
/// card's preview count. Every instance has passed `admits`, the same checks
/// as web's `admitCollectionRef`: a ref that fails any of them is no ref.
nonisolated struct FeedThemeCollectionRef: Decodable, Equatable, Sendable {
    let slug: String
    let name: String
    let revision: Int
    let collectionCount: Int
    var shortName: String? = nil

    enum CodingKeys: String, CodingKey {
        case slug, name, revision, collectionCount, shortName
        case collectionCountSnake = "collection_count"
        case shortNameSnake = "short_name"
    }

    init?(slug: String, name: String, revision: Int, collectionCount: Int, shortName: String? = nil) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Self.admits(slug: slug, name: trimmed, revision: revision, collectionCount: collectionCount) else { return nil }
        self.slug = slug
        self.name = trimmed
        self.revision = revision
        self.collectionCount = collectionCount
        let cleanShort = shortName?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.shortName = (cleanShort?.isEmpty == false) ? cleanShort : nil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let count: Int
        if let camel = try? c.decode(Int.self, forKey: .collectionCount) {
            count = camel
        } else {
            count = try c.decode(Int.self, forKey: .collectionCountSnake)
        }
        let decodedShort = (try? c.decodeIfPresent(String.self, forKey: .shortName))
            ?? (try? c.decodeIfPresent(String.self, forKey: .shortNameSnake))
        guard let ref = FeedThemeCollectionRef(
            slug: try c.decode(String.self, forKey: .slug),
            name: try c.decode(String.self, forKey: .name),
            revision: try c.decode(Int.self, forKey: .revision),
            collectionCount: count,
            shortName: decodedShort
        ) else {
            throw DecodingError.dataCorrupted(.init(codingPath: c.codingPath, debugDescription: "collection_ref fails admission"))
        }
        self = ref
    }

    /// Web's `safeCollectionSlug` (`^[a-z0-9]+(?:-[a-z0-9]+)*$`, ≤200) read
    /// byte by byte: the slug becomes a URL path, and an ICU `$` would also
    /// match before a trailing newline.
    static func admits(slug: String, name: String, revision: Int, collectionCount: Int) -> Bool {
        let bytes = Array(slug.utf8)
        guard !bytes.isEmpty, bytes.count <= 200, !name.isEmpty, revision > 0, collectionCount > 0 else { return false }
        let words = bytes.split(separator: UInt8(ascii: "-"), omittingEmptySubsequences: false)
        return words.allSatisfy { word in
            !word.isEmpty && word.allSatisfy { (UInt8(ascii: "a")...UInt8(ascii: "z")).contains($0) || (UInt8(ascii: "0")...UInt8(ascii: "9")).contains($0) }
        }
    }
}

nonisolated struct FeedItem: Decodable, Identifiable, Sendable {
    let type: String
    let score: Int
    let reason: String?
    let headline: String?
    let contextSummary: String?

    // One of these will be populated based on `type`
    let event: FeedEventData?
    let futures: FeedFuturesData?
    let tournament: FeedTournamentData?
    let concept: FeedConceptData?
    let bundle: FeedBundle?
    /// Optional #9653 producer card in the ordinary data envelope.
    let collection: ContainerHubCollection?
    /// #12642: paired-metric grouped card payload (`paired_bars_top5_expandable` / `podium_and_tiers`).
    let pairedMetricSet: PairedMetricSet?
    let visualForm: String?

    private nonisolated struct PairedItemDataEnvelope: Decodable {
        let pairedMetricSet: PairedMetricSet?
        let visualForm: String?

        private enum CodingKeys: String, CodingKey {
            case pairedMetricSet
            case pairedMetricSetSnake = "paired_metric_set"
            case visualForm
            case visualFormSnake = "visual_form"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            pairedMetricSet = (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSet))
                ?? (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .pairedMetricSetSnake))
            visualForm = (try? c.decodeIfPresent(String.self, forKey: .visualForm))
                ?? (try? c.decodeIfPresent(String.self, forKey: .visualFormSnake))
        }
    }

    // Personalization fields
    let personalized: Bool?
    // Personalized ranking metadata can contain decimals, including on bundle children.
    let baseScore: Double?
    let multiplier: Double?
    let personalizationReasons: [String]?

    var id: String {
        if let e = event { return "event-\(e.id)" }
        if let f = futures { return "futures-\(f.id)" }
        if let t = tournament { return "tournament-\(t.key)" }
        if let c = concept { return "concept-\(c.key)" }
        // #1886: bundles decode for the first time, so they reach this property for
        // the first time too. Use the server's bundle id — the same identity
        // `DiscoverViewModel.stableKey` and `DiscoverView` already derive — rather
        // than the headline-composed fallback below, which would collide for two
        // bundles sharing a title.
        if let b = bundle { return "bundle-\(b.id)" }
        if let c = collection { return "collection-\(c.slug)" }
        if let p = pairedMetricSet { return "paired-metric-\(p.setId)" }
        return [
            "feed",
            type,
            headline,
            contextSummary,
            reason,
            String(score)
        ]
        .compactMap { Self.stableFeedIdentityComponent($0) }
        .joined(separator: "-")
    }

    private static func stableFeedIdentityComponent(_ value: String?) -> String? {
        value?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
            .components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }
            .joined(separator: "-")
    }

    enum CodingKeys: String, CodingKey {
        case type, score, reason, headline, contextSummary, data
        case personalized, baseScore, multiplier, personalizationReasons
        case visualForm
        case visualFormSnake = "visual_form"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        type = try c.decode(String.self, forKey: .type)
        score = (try? c.decodeIfPresent(Int.self, forKey: .score))
            ?? (try? c.decodeIfPresent(Double.self, forKey: .score)).map { Int($0.rounded()) }
            ?? 0
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
        headline = try c.decodeIfPresent(String.self, forKey: .headline)
        contextSummary = try c.decodeIfPresent(String.self, forKey: .contextSummary)
        personalized = try c.decodeIfPresent(Bool.self, forKey: .personalized)
        baseScore = try c.decodeIfPresent(Double.self, forKey: .baseScore)
        multiplier = try c.decodeIfPresent(Double.self, forKey: .multiplier)
        personalizationReasons = try c.decodeIfPresent([String].self, forKey: .personalizationReasons)
        let topLevelForm = (try? c.decodeIfPresent(String.self, forKey: .visualForm))
            ?? (try? c.decodeIfPresent(String.self, forKey: .visualFormSnake))

        // Optional/malformed collection data never prevents siblings decoding.
        collection = type == "collection" ? (try? c.decodeIfPresent(ContainerHubCollection.self, forKey: .data)) : nil

        if type == "collection" {
            event = nil
            futures = nil
            tournament = nil
            concept = nil
            bundle = nil
            pairedMetricSet = nil
            visualForm = topLevelForm
        } else if type == "paired_metric" {
            let envelope = (try? c.decodeIfPresent(PairedItemDataEnvelope.self, forKey: .data)) ?? nil
            let direct = (try? c.decodeIfPresent(PairedMetricSet.self, forKey: .data)) ?? nil
            pairedMetricSet = envelope?.pairedMetricSet ?? direct
            visualForm = topLevelForm ?? envelope?.visualForm ?? pairedMetricSet?.preferredVisualForm
            event = nil
            futures = nil
            tournament = nil
            concept = nil
            bundle = nil
        } else if type == "event" {
            event = try c.decodeIfPresent(FeedEventData.self, forKey: .data)
            futures = nil
            tournament = nil
            concept = nil
            bundle = nil
            pairedMetricSet = nil
            visualForm = topLevelForm
        } else if type == "tournament" {
            tournament = try c.decodeIfPresent(FeedTournamentData.self, forKey: .data)
            event = nil
            futures = nil
            concept = nil
            bundle = nil
            pairedMetricSet = nil
            visualForm = topLevelForm
        } else if type == "bundle" {
            // #1886: bundles arrive as `{"type":"bundle","data":{…}}` — MEASURED,
            // twice: 0 of 83 live items (2026-08-14) and 0 of 60 (2026-08-17)
            // carried a top-level `bundle` key, and all four backend emitters in
            // `app/utils/discover_bundles.py` serialise under `data`. The old
            // decoder read a `bundle` key no server has ever sent, so `bundle` was
            // ALWAYS nil, every bundle fell through to the `futures` branch below,
            // and decoding a bundle's `data` as `FeedFuturesData` threw on the
            // string `id` ("theme:story:us_2028_election:…" vs an Int). The
            // FeedResponse skip loop then ate the card: the six curated theme cards
            // ("2028 Election", "Fed & Rates", "Middle East"…) have never rendered.
            //
            // This is the L2-179 concept bug — see the branch directly below — in
            // its own neighbour. The concept case got a branch; the bundle case
            // never did, and the repaired copy is what hid the broken one.
            //
            // The fictional `bundle` key is DELETED rather than kept as a fallback:
            // a tolerated second wire shape is the same "two rules" defect the
            // cycle-80 classifier unification removed, and it is what let every
            // bundle fixture in the suite agree with the bug for so long.
            let decodedBundle = try c.decodeIfPresent(FeedBundle.self, forKey: .data)
            bundle = decodedBundle
            pairedMetricSet = decodedBundle?.pairedMetricSet
            visualForm = topLevelForm ?? decodedBundle?.visualForm
            event = nil
            futures = nil
            tournament = nil
            concept = nil
        } else if type == "concept" {
            // L2-179: event-concept marquee cards (Tour de France, World Cup, UFC
            // cards) carry a `data` shape with NO `id`/`name`-as-Int — decoding it
            // as FeedFuturesData throws, and the FeedResponse skip loop then silently
            // discarded EVERY concept card. That is why the native marquee never
            // appeared on device. Decode the real concept payload instead.
            concept = try c.decodeIfPresent(FeedConceptData.self, forKey: .data)
            event = nil
            futures = nil
            tournament = nil
            bundle = nil
            pairedMetricSet = nil
            visualForm = topLevelForm
        } else {
            futures = try c.decodeIfPresent(FeedFuturesData.self, forKey: .data)
            event = nil
            tournament = nil
            concept = nil
            bundle = nil
            pairedMetricSet = nil
            visualForm = topLevelForm
        }
    }

    /// Memberwise init supporting `withBundle` (C29 P2). All fields are copied
    /// verbatim; only bundle sanitization uses it today.
    init(
        type: String,
        score: Int,
        reason: String?,
        headline: String?,
        contextSummary: String?,
        event: FeedEventData?,
        futures: FeedFuturesData?,
        tournament: FeedTournamentData?,
        concept: FeedConceptData?,
        bundle: FeedBundle?,
        personalized: Bool?,
        baseScore: Double?,
        multiplier: Double?,
        personalizationReasons: [String]?,
        collection: ContainerHubCollection? = nil,
        pairedMetricSet: PairedMetricSet? = nil,
        visualForm: String? = nil
    ) {
        self.type = type
        self.score = score
        self.reason = reason
        self.headline = headline
        self.contextSummary = contextSummary
        self.event = event
        self.futures = futures
        self.tournament = tournament
        self.concept = concept
        self.bundle = bundle
        self.collection = collection
        self.pairedMetricSet = pairedMetricSet ?? bundle?.pairedMetricSet
        self.visualForm = visualForm ?? bundle?.visualForm
        self.personalized = personalized
        self.baseScore = baseScore
        self.multiplier = multiplier
        self.personalizationReasons = personalizationReasons
    }

    /// Return a copy of this feed item carrying a sanitized bundle (C29 P2). Only
    /// the bundle child list changes; type/score/headline/personalization and the
    /// bundle's own identity/title/kind/theme are preserved so grouping, rendering,
    /// and analytics stay stable.
    func withBundle(_ newBundle: FeedBundle) -> FeedItem {
        FeedItem(
            type: type,
            score: score,
            reason: reason,
            headline: headline,
            contextSummary: contextSummary,
            event: event,
            futures: futures,
            tournament: tournament,
            concept: concept,
            bundle: newBundle,
            personalized: personalized,
            baseScore: baseScore,
            multiplier: multiplier,
            personalizationReasons: personalizationReasons,
            collection: collection,
            pairedMetricSet: pairedMetricSet ?? newBundle.pairedMetricSet,
            visualForm: visualForm ?? newBundle.visualForm
        )
    }

    /// Converts a childless paired-metric bundle into a standalone `.single` `paired_metric` item
    /// so `DiscoverView` renders `DiscoverPairedMetricCardView` without dropping it on empty `items`.
    func asPairedMetricItem() -> FeedItem {
        FeedItem(
            type: "paired_metric",
            score: score,
            reason: reason,
            headline: headline ?? bundle?.title,
            contextSummary: contextSummary,
            event: nil,
            futures: nil,
            tournament: nil,
            concept: nil,
            bundle: nil,
            personalized: personalized,
            baseScore: baseScore,
            multiplier: multiplier,
            personalizationReasons: personalizationReasons,
            collection: nil,
            pairedMetricSet: pairedMetricSet ?? bundle?.pairedMetricSet,
            visualForm: visualForm ?? bundle?.visualForm
        )
    }
}

// MARK: - Feed Concept Data

/// Event-concept payload embedded inside a `concept`-type feed card — a marquee
/// hub (multi-day tournament / fight card / ceremony) that links to /event/{key}.
/// Probability-free: the card is a hub teaser, not a single market. Mirrors the
/// web `FeedConceptData` treatment (FeedCard.tsx `ConceptFeedCard`).
nonisolated struct FeedConceptData: Decodable, Identifiable, Sendable {
    let key: String
    let name: String
    /// ⚠️ ROUTING, NOT A CLAIM ABOUT THE SPORT. Every card the combat adapter
    /// emits carries `domain == "ufc"` — it is the adapter key, the URL segment
    /// and the gradient, never something a source said. Measured 2026-09-17:
    /// 8 of 8 concept cards on `GET /api/feed?limit=150` read `ufc`, including
    /// **Power Slap 23** (slap fighting) and Contender Series cards. Use
    /// ``sportLabel`` for anything a reader sees; use this only to route.
    let domain: String?
    /// What to CALL this card's sport — the only field here a source stands
    /// behind (#5603 / Brief 18). Absent, never blank, when the server has
    /// nothing to say. Values by evidence: `UFC` (a venue's own fight series, or
    /// every venue title names it), `Combat` (a venue title names another
    /// promotion), `MMA` (schedule rows only, no promoter named). Boxing is its
    /// own adapter and emits nothing here, as does every non-combat domain.
    let sportLabel: String?
    let status: String?
    let startDate: String?
    let isMajor: Bool?
    let fightCount: Int?
    let entryCount: Int?
    let isMarquee: Bool?
    /// True only in the post-settlement T+36h WHAT-HIT window — the card renders
    /// "what happened" (winner/result) instead of the live/countdown framing.
    let marqueeWhathit: Bool?
    /// Graded champion, present only when a settled concept has an unambiguous
    /// crown. Never fabricated — render gracefully when absent.
    let winner: String?
    let resultSummary: String?
    /// #1882: the favourite and its probability for a concept that is NOT settled.
    /// Mutually exclusive with `winner` by construction on the server — settled
    /// means settled, so a card with a result never also carries a live
    /// probability. Absent when the concept has no usable field, which is what
    /// keeps the honest-empty path (#1486) intact.
    let leader: FeedConceptLeader?

    var id: String { key }

    /// The sport chip a reader sees on a concept card.
    ///
    /// Mirrors web's `conceptDomainLabel` (`frontend/components/discover/utils.ts`)
    /// exactly, so the two surfaces cannot drift into labelling one card two ways.
    ///
    /// 🪤 **The fallback is the whole fix — it is NOT `sportLabel ?? domain`.**
    /// That spelling reinstates the defect for every payload without the field:
    /// every response served before the backend half released, every one sitting
    /// in a `URLCache`, and every device still running an older build. Those are
    /// exactly the cards nobody re-checks after the ship.
    ///
    /// So when the server has said nothing, `ufc` — the one mixed namespace —
    /// degrades to the honest **COMBAT** rather than asserting UFC. Power Slap
    /// and Contender Series cards ride that adapter, so `UFC` there is a claim no
    /// source made. Every other domain keeps the label it has always had: `boxing`
    /// is its own adapter and its own sport, so `BOXING` is true.
    ///
    /// A blank string falls through rather than winning, or the chip renders
    /// empty — the one outcome worse than either label.
    static func sportChip(sportLabel: String?, domain: String?) -> String {
        let declared = (sportLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !declared.isEmpty { return declared.uppercased() }
        let routing = (domain ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if routing.lowercased() == "ufc" { return "COMBAT" }
        return routing.isEmpty ? "EVENT" : routing.uppercased()
    }

    /// This card's chip.
    var sportChip: String { Self.sportChip(sportLabel: sportLabel, domain: domain) }
}

/// #1882: the favourite of an unsettled concept. Deliberately the same shape as
/// `FeedTournamentGolfer` so the concept card can reuse the tournament hero
/// rather than inventing a second probability treatment.
nonisolated struct FeedConceptLeader: Decodable, Sendable {
    let name: String
    let probability: Double
    let movement24h: Double?
    /// How many competitors the probability was chosen from — a two-way fight and
    /// a 20-car field mean different things at the same number.
    let fieldSize: Int?

    /// The `…24h` decode hazard L2-225 documented on `FeedTournamentGolfer`, met
    /// again here. `.convertFromSnakeCase` capitalises each component after an
    /// underscore with `String.capitalized`, and `"24h".capitalized` is `"24H"` —
    /// the digit is not a letter, so the `h` is treated as the word's first
    /// letter. The server's `movement_24h` therefore arrives as `movement24H`.
    ///
    /// Worth noting how this was caught: the class was already written down, in
    /// the sibling struct 300 lines below, and it still cost a build — the test
    /// asserting a real movement value is what found it, not the reading. A
    /// documented hazard is not a solved one, which is exactly why L2-225 called
    /// it "a CLASS, not an instance".
    enum CodingKeys: String, CodingKey {
        case name, probability, fieldSize
        case movement24h = "movement24H"
    }
}

// MARK: - Feed Event Data

/// Event payload embedded inside an event-type feed card.
nonisolated struct FeedEventData: Decodable, Identifiable, Sendable {
    let id: Int
    let externalId: String?
    let sport: String?
    let sportName: String?
    let homeTeam: String
    let awayTeam: String
    let commenceTime: String?
    /// #8841 — the server's word that `commenceTime` is a PLACEHOLDER the venue
    /// has not announced (StatPal lists MLB postseason games on the hour before
    /// MLB sets a time; the Red Sox @ Yankees Wild Card games sat at 20:00Z and
    /// printed "Sep 29 1:00 PM"). The day is real, the clock is not. Optional
    /// because an older server or cache omits it; absent reads as `false` — read
    /// it as `startIsTbd == true`, never as a third state.
    let startIsTbd: Bool?
    /// #10880 — the server's word that `commenceTime` was written by a sports
    /// schedule provider (ESPN, StatPal, The Odds API), decoded from
    /// `start_is_from_schedule`. False for a market's time: a Kalshi
    /// expiration, a Polymarket listing stamp. Absent (an older server, a
    /// cached payload, a card built from the detail route) reads as false.
    /// "Add to Calendar" is offered only on `true` (`CalendarEntry10880`).
    var startIsFromSchedule: Bool? = nil
    let status: String?
    var homeScore: Int?
    var awayScore: Int?
    /// Score observations order independently of probability folds (#10582).
    var scoreSource: String? = nil
    var scoreObservedAt: String? = nil
    /// #13000 (`250: A`) — `score_source_unavailable: bool` when no score source
    /// carries this match (distinguished from `"no score yet"` before kickoff).
    var scoreSourceUnavailable: Bool? = nil
    let blendFoldRevision: ServedFoldRevision?
    let heroProbabilitySource: String?
    let heroProbabilityObservedAt: String?
    /// `var` so Discover can print an admitted preview over a copy (#10090,
    /// `DiscoverCardPreviews`); the committed card store is never written.
    var currentOdds: CurrentOdds?
    let openingOdds: OpeningOdds?
    /// #8622 — see `PrematchOdds`. Read through `PrematchReading.resolve`.
    let prematchOdds: PrematchOdds?
    /// #11296 — the sportsbooks' last pair before the SCHEDULED start, decoded
    /// from `pregame_projection`; served on settled rows only. Read through
    /// `FinalForecastComparison11296.resolve`, never printed raw. Absent (an
    /// older server, a cached payload, a card built from the detail route)
    /// prints nothing.
    var pregameProjection: PregameProjection? = nil
    /// #11296 — the producer's reason a settled row has no `pregame_projection`
    /// (`format_unsupported`, `no_pregame_reading`, …). Decoded, and rendered
    /// NOWHERE: a card without a forecast looks exactly as it did (notice 34).
    var pregameProjectionUnavailable: String? = nil
    /// #11296 — the producer's word on what a settled row's actual score
    /// covers, decoded from `final_score_period`. Its one value is
    /// `"regulation"` (a soccer match the row's own period says ended at full
    /// time); extra time, penalties and an unknown finish serve no key. Read
    /// only through `FinalForecastComparison11296.actualPeriod`, never printed.
    /// Lenient: a value this build cannot read is nil — it withholds the
    /// forecast line, never the card.
    @LenientDecode var finalScorePeriod: String? = nil
    let highlight: Highlight?
    let homeTeamData: TeamData?
    let awayTeamData: TeamData?
    let metadata: EventMetadata?
    let espn: ESPNData?
    let ei: EIData?
    let pulse: EIData?
    let winProbabilitySources: [String: WinProbSource]?
    // #490 (L2-172 native half): confidence signal (1-3 bars). Decoded from
    // `confidence_tier`/`confidence_score` via the decoder's .convertFromSnakeCase.
    let confidenceTier: String?
    let confidenceScore: Double?
    /// Server-resolved participant imagery for INDIVIDUAL sports (#2919 /
    /// `utils/participant_images.py`), decoded from `home_image_url` /
    /// `away_image_url` / `home_flag_url` / `away_flag_url`. Every event carries
    /// all four keys and any of them may be null — deliberately, so "the server
    /// didn't say" and "there is no photo" cannot be confused. Team sports get
    /// nulls and keep their crests.
    ///
    /// The web has drawn these since 2026-09-03; the phone drew "A" and "Q" for
    /// the same match because these four keys were the only fields on the payload
    /// the native model did not decode.
    let homeImageUrl: String?
    let awayImageUrl: String?
    let homeFlagUrl: String?
    let awayFlagUrl: String?
    /// D109/#4676's whistle stamp, decoded from `ended_at`. The clock a finished
    /// card ages on (#4776 / #6440) — see `FeedLifecycle.finishedEventAgeAnchor`,
    /// which says why it is this field and not `commence_time`.
    ///
    /// OPTIONAL by the producer's own rule: absent on every unsettled row, and a
    /// cached payload can predate the stamp. NOT FOR DISPLAY — it is
    /// `completed_at` when StatPal reported no end, so it runs later than the
    /// true whistle by a variable margin and must never be printed as "ended at".
    let endedAt: String?
    /// Whether Discover kept this finished game on purpose — `discover_marquee_final`,
    /// stamped in `app/routes/feed.py` on finished event cards only, `false` as
    /// well as `true`. Absent means "this payload came from a surface that does
    /// not select marquee finals" (the Sports feed is one), which reads as the
    /// ordinary window. Never coalesce an absent flag into the long one.
    let discoverMarqueeFinal: Bool?
    /// #5811 — the venue CLOSED this contest with no winner (a draw, a no
    /// contest, a split settlement), decoded from `venue_closed_no_winner`.
    /// PRESENT ONLY WHEN TRUE: absent means "not established", never "still
    /// going". Read it through ``EventState/showsVenueClosedNoWinner(_:venueSettled:venueClosedNoWinner:commenceTime:now:)``.
    let venueClosedNoWinner: Bool?
    /// #12581 / #12926 / #12864 / #12865 / #12961 — server-owned source attribution
    /// marks for home (`sourceMark` / `pregameSourceMark`) and away (`awaySourceMark` /
    /// `awayPregameSourceMark`) probabilities.
    var sourceMark: SourceMark? = nil
    var awaySourceMark: SourceMark? = nil
    var pregameSourceMark: SourceMark? = nil
    var awayPregameSourceMark: SourceMark? = nil
    /// #13775 — server-resolved hero win probability pair (`hero_probability` /
    /// `hero_probability_away`) carried alongside `hero_probability_source`.
    /// Read through `CompactGameCard12616.currentOddsForCard` when `current_odds`
    /// is nil or carries no current probability (e.g. prediction-market-only upcoming
    /// games with `bookmaker_count == 0`).
    var heroProbability: Double? = nil
    var heroProbabilityAway: Double? = nil
}

/// What a card should draw in one participant's avatar slot, and how.
nonisolated struct ParticipantAvatar: Sendable, Equatable {
    /// Nil hands the decision back to the view's own ladder (client-derived flag →
    /// ESPN-by-name → coloured initials), i.e. exactly the pre-#2919 behaviour.
    let url: String?
    /// True ONLY for a served headshot. A headshot is a portrait; a crest and a
    /// flag are not. Fitting a portrait into a square slot letterboxes it into a
    /// sliver about half the width of the crest beside it — measured on the
    /// simulator the first time faces landed, and the reason this flag follows
    /// what is actually being drawn rather than what the sport usually gets.
    let isPhotograph: Bool

    static let none = ParticipantAvatar(url: nil, isPhotograph: false)
}

extension FeedEventData {
    /// The avatar for one side, in the web's precedence (`FeedCard.tsx`:394-400):
    /// served headshot → served flag → the team crest this card already had.
    ///
    /// Ordered this way on purpose: a served flag beats a crest only because the
    /// server sends flags for individual sports alone, where there is no crest to
    /// displace. A team card is therefore unchanged by these keys.
    func avatar(home: Bool) -> ParticipantAvatar {
        let face = home ? homeImageUrl : awayImageUrl
        if let face, !face.isEmpty { return ParticipantAvatar(url: face, isPhotograph: true) }
        let flag = home ? homeFlagUrl : awayFlagUrl
        if let flag, !flag.isEmpty { return ParticipantAvatar(url: flag, isPhotograph: false) }
        let crest = home ? homeTeamData?.logoSmall : awayTeamData?.logoSmall
        return ParticipantAvatar(url: crest, isPhotograph: false)
    }
}

// MARK: - Feed Futures Data

/// Futures-market payload embedded inside a futures-type feed card.
nonisolated struct FeedFuturesData: Decodable, Identifiable, Sendable {
    var fullFieldRendered: Bool? = nil
    var fieldPriceCoverageIncomplete: Bool? = nil
    /// Call 314 Part 2: set client-side when a painted card is absent from a fresh
    /// `/api/feed` answer so live chances are stripped and withheld immediately.
    var probabilityWithheld: Bool? = nil

    var isProbabilityWithheld: Bool {
        probabilityWithheld == true || (status == "open" && fieldPriceCoverageIncomplete == true)
    }

    var withdrawnProbabilityNotice: String? {
        if probabilityWithheld == true {
            return EventAtlasStates11666.noRecentPrice
        }
        guard status == "open", fieldPriceCoverageIncomplete == true else { return nil }
        return EventAtlasStates11666.noRecentPrice
    }

    let id: Int
    /// Fresh leaf identity; older cached feed bodies may omit it.
    var externalId: String? = nil
    let name: String
    let sport: String?
    let sportName: String?
    let llmSportCategory: String?
    let source: String?
    let sourceCount: Int?
    let sources: [String]?
    let marketTier: Int?
    let status: String?
    let resolutionDate: String?
    /// `var` so Discover can print an admitted market preview over a copy
    /// (#10090, `DiscoverMarketPreview`); the committed card store is never written.
    var topOutcomes: [FeedFuturesOutcome]?
    var previewOutcomeLimit: Int? = nil

    static func previewRowLimit(_ limit: Int?) -> Int {
        min(5, max(3, limit ?? 3))
    }
    /// #10090 — the divisor `topOutcomes` was printed on (`_feed_display_scale`).
    /// A venue preview is a raw price, so it is overlaid only when this is
    /// exactly 1; absent (an older payload) overlays nothing.
    var displayScale: Double? = nil
    let outcomeCount: Int?
    let canonicalMarketKey: String?
    let groupId: String?
    let groupType: String?
    var marketType: String? = nil
    var mutuallyExclusive: Bool? = nil
    let imageUrl: String?
    var imagePresentation: String? = nil
    var imageMonogram: DiscoverImageMonogram? = nil
    var hookDescription: String?
    let matchedOutcomes: [MatchedOutcome]?
    let discoverCard: FeedDiscoverCard?
    // #490 (L2-172 native half): confidence signal (1-3 bars). Decoded from
    // `confidence_tier`/`confidence_score` via the decoder's .convertFromSnakeCase.
    let confidenceTier: String?
    let confidenceScore: Double?
    /// L2-225: authoritative settlement, sent by the backend on every effectively
    /// resolved futures card (`routes/feed.py` :6692–6694) and read by web as three
    /// of the four settlement authorities (`discover/utils.ts` `_futuresIsSettled`).
    /// The native model dropped all three, so both native lifecycle predicates could
    /// only ever consult `status`. Decoded from `resolved` / `winner` /
    /// `winner_opening_probability` via the decoder's `.convertFromSnakeCase`.
    let resolved: Bool?
    let winner: String?
    let winnerOpeningProbability: Double?
    /// #1885: the server's story family for this market ("story:russia_ukraine",
    /// "story:foreign_local_elections"), promoted out of the backend's internal
    /// `_quality_story_key` in `routes/feed.py`. Nil when the market belongs to no
    /// named family — which is the majority, and is exactly why the interleave
    /// must degrade to plain category rather than treat nil as a family of its
    /// own. Decoded from `story_key` via `.convertFromSnakeCase`.
    let storyKey: String?
    /// #6343: when the prices this card PRINTS were last seen — the oldest of the
    /// printed legs, computed by `_card_price_observed_at` (`routes/feed.py`) and
    /// served by both futures serializers since #5752. NOT `resolutionDate`, which
    /// is when the question gets answered; the two were confused on the US Open
    /// final page, where a card an hour stale sat under a hero stamped 20s.
    ///
    /// The native model dropped it, so no phone surface could render an age at all
    /// while the web marked the same cards `● 3d ago`. Decoded from
    /// `price_observed_at` via the decoder's `.convertFromSnakeCase`; rendered by
    /// `PriceAgeMarkView`, dated by `SourceAge`.
    let priceObservedAt: String?
    /// Complete raw-leg vector, including outcomes outside the displayed leaders.
    var outcomeObservedAt: [String: String?]? = nil
    /// #2088: why this card's two printed percents do not total 100, decided once
    /// on the server (`graded_card.card_sum_reason`) and served by both futures
    /// serializers. Rendered as a sentence by `cardSumExplanation` (`CardSum.swift`).
    ///
    /// Taken VERBATIM — native derives no fallback. `nil` covers both "the server
    /// checked and they do total 100" and "this cached body predates the field";
    /// Swift's synthesized `decodeIfPresent` cannot tell those apart, and measured
    /// on production 2026-09-18 the key is absent on 0 of 98 carrying objects while
    /// the served answer agrees with a local derivation on all 98. `CardSum.swift`
    /// carries the full reasoning.
    let cardSumReason: String?
    /// #11920 / #12581 (137-A): server-owned source attribution mark for collection and feed cards.
    var sourceMark: SourceMark? = nil
    /// #12884: cumulative deadline member contract carrying independent `Yes` (`sourceMark`) and `No` (`noSourceMark`) attribution.
    var deadlineMember: FeedDeadlineMemberContract? = nil
    /// #14758: optional short label emitted on question-named sibling_family cards.
    var shortLabel: String? = nil
    /// #15187: parent board market id when hydrated from `FuturesMarketDetail.parentLadder`.
    var parentLadderId: Int? = nil

    /// Resolves the served `SourceMark` for a specific outcome (or the card's primary outcome when `outcome` is nil),
    /// checking outcome-level `sourceMark`, cumulative deadline `Yes`/`No` marks (`#12884`), and market-level `sourceMark`.
    func resolvedSourceMark(for outcome: FeedFuturesOutcome?) -> SourceMark? {
        if let mark = outcome?.sourceMark, mark.draws {
            return mark
        }
        if let dm = deadlineMember {
            if let outcome {
                let normalized = outcome.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                if normalized == "yes" {
                    return dm.sourceMark
                }
                if normalized == "no" || normalized.hasPrefix("not ") {
                    return dm.noSourceMark
                }
                if let p = outcome.probability,
                   let yesP = dm.yesProbability,
                   let noP = dm.noProbability,
                   abs(yesP - noP) > 1e-6 {
                    let dYes = abs(p - yesP)
                    let dNo = abs(p - noP)
                    if min(dYes, dNo) <= 0.025 {
                        return dYes <= dNo ? dm.sourceMark : dm.noSourceMark
                    }
                }
            } else {
                return dm.sourceMark
            }
        }
        if outcome == nil || (topOutcomes?.count ?? 0) <= 1 {
            return sourceMark
        }
        return nil
    }

    /// True when any rendered number on this futures card already carries a drawable `ⓘ` source mark (`#11920`).
    var hasDrawableSourceMark: Bool {
        if sourceMark?.draws == true { return true }
        if deadlineMember?.sourceMark?.draws == true || deadlineMember?.noSourceMark?.draws == true { return true }
        if topOutcomes?.contains(where: { $0.sourceMark?.draws == true }) == true { return true }
        if discoverCard?.distributionOutcomes?.contains(where: { $0.sourceMark?.draws == true }) == true { return true }
        return false
    }

    /// Call 314 Part 2: strips all cached probabilities/rendered percents so an absent
    /// painted card never continues showing a live chance while keeping its #11984 seat.
    func withholdingProbabilities() -> FeedFuturesData {
        var copy = self
        copy.probabilityWithheld = true
        copy.fieldPriceCoverageIncomplete = true
        copy.sourceMark = nil
        copy.deadlineMember = nil
        copy.outcomeObservedAt = nil
        copy.topOutcomes = topOutcomes?.map { row in
            FeedFuturesOutcome(
                id: row.id,
                name: row.name,
                probability: nil,
                rank: row.rank,
                movement: nil,
                priceObservedAt: nil,
                sourceMark: nil,
                sortKey: row.sortKey,
                isWinner: row.isWinner,
                resolutionSource: row.resolutionSource
            )
        }
        return copy
    }
}

/// #12884: cumulative deadline member attribution carried on `FeedFuturesData.deadline_member`.
nonisolated struct FeedDeadlineMemberContract: Decodable, Equatable, Sendable {
    let yesProbability: Double?
    let yesRenderedPercent: Int?
    let noProbability: Double?
    let sourceMark: SourceMark?
    let noSourceMark: SourceMark?
}

// MARK: - Discover Card Archetype

/// Structured card archetype attached to futures items in the Discover feed.
nonisolated struct FeedDiscoverCard: Decodable, Sendable {
    let suggestedFormat: String?
    let bundleCandidate: Bool?
    let comparisonTheme: String?
    let thresholdPoints: [FeedDiscoverThresholdPoint]?
    let distributionOutcomes: [FeedDiscoverDistributionOutcome]?
    let remainingOutcomeCount: Int?
    let qaSignals: [String]?
    let publicSourceDisagreement: Bool?
    let reasons: [String]?
    /// #10374 — `"chronological"` when every drawn row is a date (the Claude Haiku
    /// release board), else `"probability"`. Decided on the server, which also
    /// stamps each row's `date`; the list itself stays in probability order so a
    /// build that has not learnt this field still draws the leader on row 0.
    /// `var` with a default so the synthesized decoder reads it and a cached body
    /// without the key decodes as today's board.
    var distributionOrder: String? = nil
}

/// Single threshold point for heatmap-style cards.
nonisolated struct FeedDiscoverThresholdPoint: Decodable, Identifiable, Sendable {
    let source: String?
    let label: String
    let value: Double?
    let unit: String?
    let direction: String?
    let probability: Double?
    let needsSiblingMarkets: Bool?
    var movement: Double? = nil

    var id: String { label }

    init(
        source: String?,
        label: String,
        value: Double?,
        unit: String?,
        direction: String?,
        probability: Double?,
        needsSiblingMarkets: Bool?,
        movement: Double? = nil
    ) {
        self.source = source
        self.label = label
        self.value = value
        self.unit = unit
        self.direction = direction
        self.probability = probability
        self.needsSiblingMarkets = needsSiblingMarkets
        self.movement = movement
    }
}

/// Single outcome row for distribution-style cards.
nonisolated struct FeedDiscoverDistributionOutcome: Decodable, Sendable {
    var renderedPercent: Int? = nil
    let label: String
    let probability: Double?
    let movement: Double?
    /// #10374 — the row's calendar day (`yyyy-MM-dd`) on a chronological board;
    /// `nil` on the "No release by…" residual and on every other board. The year
    /// is the server's (venue labels read `October 27`), never guessed here.
    var date: String? = nil
    var sortKey: Double? = nil
    var sourceMark: SourceMark? = nil
    var art: MachinerySubjectArt? = nil
}

// MARK: - Feed Tournament Data

/// Tournament payload embedded inside a tournament-type feed card.
nonisolated struct FeedTournamentData: Decodable, Sendable {
    let key: String
    let name: String
    let slug: String?
    let tour: String?
    let tourLabel: String?
    let isMajor: Bool?
    let venue: String?
    let location: String?
    let startDate: String?
    let endDate: String?
    let scheduleStatus: String?
    let commenceTime: String?
    let resolutionDate: String?
    let golfers: [FeedTournamentGolfer]?
    let sourceCount: Int?
    /// #235 Item 4 / L2-159: calendar-flagged marquee tournament.
    let isMarquee: Bool?
    /// True only in the T+36h post-settlement WHAT-HIT window — the card leads with
    /// the result instead of a live leader line. L2-224: the backend has always sent
    /// this on every tournament card (`routes/feed.py` `_score_golf_tournaments`) and
    /// web has always read it (`FeedTournamentData.marquee_whathit`), but the native
    /// model dropped it — so a finished marquee rendered on iPhone with live framing
    /// and a "+Npp today" movement line. Decoded from `marquee_whathit` via the
    /// decoder's `.convertFromSnakeCase`.
    let marqueeWhathit: Bool?
    /// Optional `#16777` live tournament lifecycle & cut-line metadata.
    var liveState: GolfLiveState? = nil
    var currentRound: Int? = nil
    var cutLine: GolfCutLineData? = nil
    var playStatus: String? = nil
    var delayReason: String? = nil

    var isLiveOrDelayedSurfacing: Bool {
        GolfLiveSurfacing16771.isLiveOrDelayed(
            liveState: liveState,
            scheduleStatus: scheduleStatus,
            playStatus: playStatus,
            isSettled: marqueeWhathit == true
        )
    }

    init(
        key: String,
        name: String,
        slug: String?,
        tour: String?,
        tourLabel: String?,
        isMajor: Bool?,
        venue: String?,
        location: String?,
        startDate: String?,
        endDate: String?,
        scheduleStatus: String?,
        commenceTime: String?,
        resolutionDate: String?,
        golfers: [FeedTournamentGolfer]?,
        sourceCount: Int?,
        isMarquee: Bool?,
        marqueeWhathit: Bool?,
        liveState: GolfLiveState? = nil,
        currentRound: Int? = nil,
        cutLine: GolfCutLineData? = nil,
        playStatus: String? = nil,
        delayReason: String? = nil
    ) {
        self.key = key
        self.name = name
        self.slug = slug
        self.tour = tour
        self.tourLabel = tourLabel
        self.isMajor = isMajor
        self.venue = venue
        self.location = location
        self.startDate = startDate
        self.endDate = endDate
        self.scheduleStatus = scheduleStatus
        self.commenceTime = commenceTime
        self.resolutionDate = resolutionDate
        self.golfers = golfers
        self.sourceCount = sourceCount
        self.isMarquee = isMarquee
        self.marqueeWhathit = marqueeWhathit
        self.liveState = liveState
        self.currentRound = currentRound
        self.cutLine = cutLine
        self.playStatus = playStatus
        self.delayReason = delayReason
    }
}

/// Golfer entry in a tournament feed card.
nonisolated struct FeedTournamentGolfer: Decodable, Identifiable, Sendable {
    let name: String
    let probability: Double
    var renderedPercent: Int? = nil
    let rank: Int
    let movement24h: Double?
    var sourceMark: SourceMark? = nil

    var id: String { name }

    /// L2-225 — `movement24h` had **never decoded**, on any build.
    ///
    /// The client decodes with `.convertFromSnakeCase`, whose conversion capitalises
    /// each component after an underscore via `String.capitalized`. `"24h".capitalized`
    /// is `"24H"` — the digit is not a letter, so the *next* character is treated as
    /// the word's first letter and uppercased. The backend's `movement_24h` therefore
    /// arrives as the key `movement24H`, which never matched the property, and the
    /// tournament card's "+2.3pp today" mover line has been silently nil since it was
    /// written. Found by the L2-225 render fixture, which rasterised a live card whose
    /// movement line simply was not there.
    ///
    /// The explicit key below is matched against the CONVERTED key, hence the capital
    /// `H`. It looks wrong and is correct; the alternative (renaming the property to
    /// `movement24H`) hides the hazard instead of labelling it.
    ///
    /// This is a CLASS, not an instance — every `…24h` / `…7d` property decoded with
    /// this strategy is affected. The rest are on non-Discover surfaces and are routed
    /// rather than swept here; see the L2-225 report.
    enum CodingKeys: String, CodingKey {
        case name, probability, renderedPercent, rank
        case movement24h = "movement24H"
        case sourceMark
    }
}

/// Outcome matched to the user's followed team (from my_teams_only feed).
nonisolated struct MatchedOutcome: Decodable, Identifiable, Sendable {
    let name: String
    let probability: Double?
    let rank: Int?
    let movement: Double?
    var sourceMark: SourceMark? = nil
    var isWinner: Bool? = nil
    var resolutionSource: String? = nil

    var id: String { name }

    init(
        name: String,
        probability: Double?,
        rank: Int?,
        movement: Double?,
        sourceMark: SourceMark? = nil,
        isWinner: Bool? = nil,
        resolutionSource: String? = nil
    ) {
        self.name = name
        self.probability = probability
        self.rank = rank
        self.movement = movement
        self.sourceMark = sourceMark
        self.isWinner = isWinner
        self.resolutionSource = resolutionSource
    }
}

/// Top outcome summary shown on a futures feed card.
nonisolated struct FeedFuturesOutcome: Decodable, Identifiable, Sendable {
    var renderedPercent: Int? = nil
    let id: Int
    let name: String
    let probability: Double?
    let priceObservedAt: String?
    let rank: Int?
    let movement: Double?
    /// #11920 / #12581 (137-A): server-owned per-outcome source attribution mark.
    var sourceMark: SourceMark? = nil
    var sortKey: Double? = nil
    var isWinner: Bool? = nil
    var resolutionSource: String? = nil

    init(
        id: Int,
        name: String,
        probability: Double?,
        rank: Int?,
        movement: Double?,
        priceObservedAt: String? = nil,
        sourceMark: SourceMark? = nil,
        sortKey: Double? = nil,
        isWinner: Bool? = nil,
        resolutionSource: String? = nil
    ) {
        self.id = id; self.name = name; self.probability = probability
        self.rank = rank; self.movement = movement; self.priceObservedAt = priceObservedAt
        self.sourceMark = sourceMark; self.sortKey = sortKey
        self.isWinner = isWinner; self.resolutionSource = resolutionSource
    }

}

// MARK: - Feed Lifecycle (shared terminal-state semantics)

/// The single native source of truth for "is this card over?", mirroring the web
/// semantic in `frontend/components/discover/utils.ts` field for field (L2-225).
///
/// It exists because the same question was being answered in three different
/// places with three different answers: `DiscoverView.isStaleItem` consulted two
/// of the four futures authorities and had **no** tournament branch at all, while
/// `DiscoverViewModel.futuresIsSettled` consulted only one. Pure and `now`-injectable
/// so fixtures are deterministic (gotcha #44).
///
/// The two consumers read this fact with OPPOSITE polarity, and that is correct:
/// the Discover stale gate DROPS a settled card ("settled means settled", L2-191,
/// no restoration path), while the empty-envelope classifier KEEPS one (a settled
/// card carries an authoritative result, so it is not an empty envelope). Both are
/// asking the same question; only their answers differ.
nonisolated enum FeedLifecycle {
    /// Terminal MARKET status tokens — the same list web uses (`_SETTLED_STATUSES`).
    /// Deliberately excludes `completed`: markets never carry it, and matching web
    /// token-for-token is the point of this set.
    static let settledStatuses: Set<String> = [
        "resolved", "closed", "settled", "finalized", "final",
    ]

    /// Terminal SCHEDULE/EVENT status tokens. Tournaments and concepts speak the
    /// schedule vocabulary, not the market one — `_filter_stale_tournaments`
    /// (`routes/golf.py`) keys on exactly `schedule_status == "completed"`, and event
    /// concepts use the same `completed`/`closed` pair events do. Keeping the two
    /// sets separate is why this is a superset rather than an edit to the one above.
    static let terminalScheduleStatuses: Set<String> =
        settledStatuses.union(["completed"])

    /// Grace after a tournament's `end_date` before it counts as over. Mirrors the
    /// backend's own `_filter_stale_tournaments` (`routes/golf.py`), which drops a
    /// tournament once `end_date.date() < now.date() - 1 day` — i.e. somewhere
    /// between 24h and 48h past the end date. 48h is chosen so the client gate can
    /// never be MORE aggressive than the producer: it is containment for a
    /// stale-served golf base (#1475's `last_good` tier serves a base filtered when
    /// it was built, not when it is read), never a second opinion about liveness.
    static let tournamentEndGrace: TimeInterval = 48 * 3600

    /// Mirrors web `_futuresIsSettled` (`discover/utils.ts`): resolved flag, named
    /// winner, terminal status, or a resolution date already in the past. That last
    /// one is the authority that actually fires in production — gotcha #33 means a
    /// settled Kalshi market keeps `status='open'` forever.
    static func futuresIsSettled(_ d: FeedFuturesData, now: Date = Date()) -> Bool {
        if d.resolved == true { return true }
        if let winner = d.winner?.trimmingCharacters(in: .whitespacesAndNewlines),
           !winner.isEmpty { return true }
        if settledStatuses.contains((d.status ?? "").lowercased()) { return true }
        if let raw = d.resolutionDate, let date = raw.asDate, date < now { return true }
        return false
    }

    /// A tournament is over when the schedule says so, or when its end date has been
    /// past for longer than the producer's own grace. The T+36h WHAT-HIT window is
    /// NOT terminal for this purpose: that card is deliberately pinned to lead with
    /// the result (#235 Item 4 / L2-224), so it must survive the gate to be shown.
    static func tournamentIsSettled(_ d: FeedTournamentData, now: Date = Date()) -> Bool {
        if d.marqueeWhathit == true { return false }
        if terminalScheduleStatuses.contains((d.scheduleStatus ?? "").lowercased()) {
            return true
        }
        if let raw = d.endDate, let date = raw.asDate,
           now.timeIntervalSince(date) > tournamentEndGrace { return true }
        return false
    }

    /// A concept hub is over when its status says so and it is outside the WHAT-HIT
    /// window. (The empty-envelope classifier already fails a non-WHAT-HIT concept
    /// closed, so this is coherence rather than a second drop path.)
    static func conceptIsSettled(_ d: FeedConceptData, now: Date = Date()) -> Bool {
        if d.marqueeWhathit == true { return false }
        return terminalScheduleStatuses.contains((d.status ?? "").lowercased())
    }

    // MARK: - Finished games: how long a final may stay on a feed (#6440)

    /// Hours a finished game may still render before the client deletes it.
    /// Web's `COMPLETED_EVENT_MAX_AGE_HOURS` (`lib/discover/feedFreshness.ts`),
    /// pinned to it by `frontend/__tests__/lib/finishedCardAgeParity.test.ts`.
    static let completedEventMaxAgeHours: Double = 8

    /// The longer window for the one or two finished games Discover kept ON
    /// PURPOSE — web's `MARQUEE_FINAL_MAX_AGE_HOURS` (D118 = B, Alex, 2026-09-10).
    /// Eight hours from the whistle retired the NFL season opener at 4:26am
    /// Pacific; fourteen puts an 8:30pm final on the page with the morning coffee.
    /// It is scoped to the flagged cards because that is the promise Alex was
    /// given — widening the constant above would move `/sports`' window too.
    static let marqueeFinalMaxAgeHours: Double = 14

    /// How long THIS finished card may live. Mirrors web's
    /// `finishedEventMaxAgeHours`: `true` and nothing looser, because the
    /// expensive direction of the error is keeping a dead card.
    static func finishedEventMaxAgeHours(_ e: FeedEventData) -> Double {
        e.discoverMarqueeFinal == true ? marqueeFinalMaxAgeHours : completedEventMaxAgeHours
    }

    /// When that clock starts — the whistle, not the kickoff (#4776).
    ///
    /// Ageing from `commence_time` charges a finished card for its own duration:
    /// a measured median 2.26h across the 39 finished games served on 2026-09-10
    /// (2.78h MLB, 3.11h NFL), so the eight hours above were really 5.7. `ended_at`
    /// is optional — absent on unsettled rows, and a cached payload can predate it
    /// — so falling back to `commence_time` is the contract, not defensive dressing.
    static func finishedEventAgeAnchor(_ e: FeedEventData) -> Date? {
        if let raw = e.endedAt, let d = raw.asDate { return d }
        if let raw = e.commenceTime, let d = raw.asDate { return d }
        return nil
    }

    /// True when a client should delete this finished card before it paints — the
    /// single native answer to the question web answers in `isStale`'s event arm
    /// and the backend mirrors in `client_deletes_finished_card`.
    ///
    /// It exists because that one rule had three implementations and two of them
    /// were wrong (#6440): web ages a final out at 8h/14h from `ended_at`, native
    /// Discover aged it out at 8h from KICKOFF with no marquee exemption, and the
    /// native Sports tab had no age term at all — so the phone rendered finals that
    /// bainluck.com/sports deletes (four of them 17.3–20.2h old, 2026-09-15 22:06Z).
    ///
    /// Two details are load-bearing. The comparison is strict `>`, so a card at
    /// exactly the threshold is RENDERED. And an unreadable or absent anchor KEEPS
    /// the card: unknown age has never meant "old" here, matching web, where the
    /// same case yields `NaN > 8 === false`.
    static func finishedEventIsExpired(_ e: FeedEventData, now: Date = Date()) -> Bool {
        guard EventState.isFinished(e.status) else { return false }
        guard let anchor = finishedEventAgeAnchor(e) else { return false }
        return now.timeIntervalSince(anchor) > finishedEventMaxAgeHours(e) * 3600
    }

    // MARK: - Scheduled games whose kickoff ran out (#10094)

    /// How long past its kickoff a `scheduled` card may still be shown as upcoming.
    /// Web's `UPCOMING_GRACE_MS` (`frontend/lib/eventState.ts`), itself pinned to
    /// the backend's `UPCOMING_GRACE` (`utils/event_completion.py`) — the point at
    /// which web stops printing a start time and calls the row `startedWithoutResult`.
    static let scheduledKickoffGrace: TimeInterval = 2 * 3600

    /// The grace when the server says the kickoff is a PLACEHOLDER (#8841
    /// `startIsTbd`): StatPal parks an unannounced MLB postseason game on the hour
    /// before the real first pitch, which can be several hours later. The day is
    /// real and the clock is not, so the card keeps its whole day before it lapses.
    static let placeholderKickoffGrace: TimeInterval = 24 * 3600

    /// True when a card still says `scheduled` although its kickoff passed longer
    /// ago than the grace — Discover withholds it rather than print "vs" over a game
    /// that should already have been played.
    ///
    /// #10094: the phone painted an 8-day-old disk deck whose White Sox @ Royals
    /// card was `scheduled` for Sep 24, and `finishedEventIsExpired` opens on
    /// `isFinished`, so nothing ever aged it out. This is an ADMISSION rule, not a
    /// result: it never says the game ended, and it changes no status or score.
    ///
    /// Same edges as web's `startedWithoutResult`: `scheduled` only, so a live,
    /// suspended or unknown status is never dropped by kickoff age; an absent or
    /// unreadable kickoff KEEPS the card; and the comparison is strict `>`, so a
    /// card at exactly the grace is still shown.
    static func scheduledKickoffHasLapsed(_ e: FeedEventData, now: Date = Date()) -> Bool {
        guard e.status == "scheduled" else { return false }
        guard let raw = e.commenceTime, let kickoff = raw.asDate else { return false }
        let grace = e.startIsTbd == true ? placeholderKickoffGrace : scheduledKickoffGrace
        return now.timeIntervalSince(kickoff) > grace
    }
}

// MARK: - Pins Response

/// Server response listing pinned event and futures identifiers.
nonisolated struct PinsResponse: Decodable, Sendable {
    let events: [Int]
    let futures: [Int]
}

// MARK: - Pin Request Body

/// Request body for pinning or unpinning an event or futures market.
nonisolated struct PinRequest: Encodable, Sendable {
    let pinType: String
    let targetId: Int

    enum CodingKeys: String, CodingKey {
        case pinType = "pin_type"
        case targetId = "target_id"
    }
}

// MARK: - Grouped Feed Response

/// Paginated response for grouped feed sections such as props and playoff paths.
nonisolated struct GroupedFeedResponse: Decodable, Sendable {
    let feed: [GroupedFeedItem]
    let total: Int
    let limit: Int
    let offset: Int
}

// MARK: - Grouped Feed Item (Polymorphic)

/// Grouped feed entry representing either related prop lines or progression stages.
nonisolated struct GroupedFeedItem: Decodable, Identifiable, Sendable {
    let type: String
    let groupKey: String
    
    // Player stat props
    let playerName: String?
    let statCategory: String?
    let lines: [StatPropLine]?
    let marketCount: Int?
    let espnPlayerId: String?
    let sportKey: String?
    let eventMatchup: String?
    let eventTime: String?
    
    // Playoff progression
    let entityName: String?
    let stages: [ProgressionStage]?
    let logoUrl: String?
    let teamColors: TeamColors?
    
    var id: String { groupKey }
}

// MARK: - Stat Prop Line

/// Single threshold line within a grouped player-stat prop card.
nonisolated struct StatPropLine: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let probability: Double
    let thresholdValue: Int
    let thresholdDirection: String
    let source: String?
}

// MARK: - Progression Stage

/// One stage in a playoff or season-progression probability ladder.
nonisolated struct ProgressionStage: Decodable, Identifiable, Sendable {
    let id: Int
    let label: String
    let probability: Double?
    let status: String?
}

// MARK: - Team Colors

/// Team color pair supplied for grouped progression cards.
nonisolated struct TeamColors: Decodable, Sendable {
    let primary: String?
    let secondary: String?
}
