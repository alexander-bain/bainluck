import Combine
import Foundation
import Network

private final class DiscoverNetworkMonitorHolder13634 {
    let monitor: NWPathMonitor
    init(monitor: NWPathMonitor) { self.monitor = monitor }
    deinit { monitor.cancel() }
}

/// Narrow feed-fetch seam so `DiscoverViewModel` pagination can be exercised by
/// a deterministic fake client in tests (L2-192 Item 2). `APIClient` (an actor)
/// conforms via the extension at the bottom of this file; the default init arg
/// keeps production wiring unchanged.
protocol DiscoverFeedProviding: Sendable {
    nonisolated func fetchDiscoverFeed(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        cacheTTL: TimeInterval?
    ) async throws -> FeedResponse

    /// Initial-load fetch that ALSO resolves the request/namespace principal so the
    /// view model can gate publication on the resolved principal (L2-210 Item 1 /
    /// C72). Returns the decoded page plus whether THIS request carried a signed-in
    /// credential and whether the CURRENT expected feed namespace is signed-in.
    /// Defaulted below to a publish-always result for fakes that do not model a
    /// principal, so existing pagination/SWR fakes behave exactly as before.
    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult

    /// The CURRENT opaque feed principal (signed-in user namespace, else anonymous
    /// session namespace), resolved at the moment of the call (L2-212 Item 1 / C76).
    /// The view model reads this immediately before in-memory publication so a
    /// response can be bound to the EXACT dispatch identity that produced it — not a
    /// signed-in Boolean parity that would let one authenticated account's feed paint
    /// over another's (the `boolean_only_a_to_b_publish` counterexample).
    nonisolated func currentFeedPrincipal() async -> String

    /// #5102/#5105: the two fetches above, carrying an accepted edition token.
    /// `nil` means an unpinned request (new opening, manual replacement). Defaulted
    /// below to the token-less calls so every existing fake keeps compiling and
    /// behaving as before; only `APIClient` and edition-aware fakes see the token.
    nonisolated func fetchDiscoverFeed(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> FeedResponse

    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult

    /// Whether the optimistic last-good cache seed may be admitted for the CURRENT
    /// persisted identity before auth restore resolves (L2-212 Item 1 / C76). Reports
    /// whether the current namespace is signed-in and whether a credential is
    /// eligible for restore, so the divergent no-token cleanup can be serialized
    /// before cache admission while a valid returning user still paints immediately.
    nonisolated func optimisticSeedContext() async -> DiscoverOptimisticSeedContext
}

/// The result of a principal-resolving initial feed fetch (L2-210 Item 1 / C72;
/// L2-212 Item 1 / C76): the decoded page plus the signals `DiscoverViewModel`'s
/// publication gate needs to keep a response from painting under the wrong principal.
struct DiscoverFeedFetchResult: Sendable {
    let response: FeedResponse
    /// The OPAQUE feed principal that dispatched this request (a `user:<id>` or
    /// `anon:<session>` namespace). Publication compares this against the CURRENT
    /// identity so a mid-flight login/logout/account switch — even between two
    /// authenticated accounts — can never paint one identity's feed under another
    /// (the C76 `cross_identity_publish`/`cross_identity_store` counterexamples).
    let identityAtFetch: String
    /// Whether the request that produced `response` actually carried a signed-in
    /// credential (the token provider was installed when it left the client).
    let wasAuthenticated: Bool
    /// Whether the expected feed namespace at dispatch was signed-in (a `user:<id>`
    /// namespace, optimistic or resolved), as opposed to anonymous.
    let expectedSignedIn: Bool
}

/// The two signals that decide whether the optimistic last-good cache seed may be
/// admitted before auth restore resolves (L2-212 Item 1 / C76).
struct DiscoverOptimisticSeedContext: Sendable {
    /// Whether the current persisted feed namespace is signed-in (`user:<id>`).
    let signedInNamespace: Bool
    /// Whether a credential is eligible for restore for that namespace (a stored
    /// session credential exists). A valid returning user is `true`; the divergent
    /// no-token state (signed-in namespace, no restorable credential) is `false`.
    let credentialEligibleForRestore: Bool
}

extension DiscoverFeedProviding {
    /// Default: no principal modeled, so report `expected == authenticated` (both
    /// `false`), an empty dispatch identity, and the publication gate always
    /// publishes — behaviorally identical to pre-L2-210 for fakes that only
    /// implement `fetchDiscoverFeed`.
    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult {
        let response = try await fetchDiscoverFeed(
            limit: limit, offset: offset, eventPct: eventPct, cacheTTL: cacheTTL)
        return DiscoverFeedFetchResult(
            response: response, identityAtFetch: "",
            wasAuthenticated: false, expectedSignedIn: false)
    }

    /// Default: the neutral empty identity, so `identityAtFetch == currentIdentity`
    /// holds for principal-agnostic fakes and the publish/persist gate stays
    /// publish-always (same behavior as before this seam existed).
    nonisolated func currentFeedPrincipal() async -> String { "" }

    /// Default: a fake that does not model editions ignores the token.
    nonisolated func fetchDiscoverFeed(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> FeedResponse {
        try await fetchDiscoverFeed(
            limit: limit, offset: offset, eventPct: eventPct, cacheTTL: cacheTTL)
    }

    /// Default: a fake that does not model editions ignores the token.
    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult {
        try await fetchDiscoverFeedResolvingPrincipal(
            limit: limit, offset: offset, eventPct: eventPct, cacheTTL: cacheTTL)
    }

    /// Default: anonymous namespace, seed admissible — an unmodeled fake seeds its
    /// last-good exactly as before.
    nonisolated func optimisticSeedContext() async -> DiscoverOptimisticSeedContext {
        DiscoverOptimisticSeedContext(signedInNamespace: false, credentialEligibleForRestore: true)
    }
}

/// What ONE `load()` generation actually did to the feed on screen (#7170).
///
/// 🔴 THE DEFECT THIS TYPE EXISTS TO END. `DiscoverView.refreshFeed` inferred its
/// outcome from `vm.error == nil` after the await. But `load()` has NINE terminals
/// that publish nothing AND set no error — eight superseded-generation guards and
/// the cancellation catch — and on a feed that was already healthy (`error` nil
/// from the previous load) every one of them read as success. So a pull that
/// republished nothing told the reader **"Feed refreshed. Checked just now."**
/// Measured against an inert control on `D2DA47A0`: `FEED` (one bump per `items`
/// reassign) did not move, and the notice affirmed anyway.
///
/// **The absence of an error is not the presence of a refresh.** Only the load
/// knows which terminal it reached, so the load is what says — and it says it as a
/// value tied to its own generation, not as a flag a later load can overwrite
/// between the `return` and the caller's next statement.
///
/// Making this the return type is deliberate: the compiler then refuses a terminal
/// that forgets to declare itself, which is precisely the mistake that produced
/// nine silent exits.
enum DiscoverLoadOutcome: Equatable, Sendable {
    /// This generation PUBLISHED: `items` was reassigned from an admissible
    /// response.
    ///
    /// NOT a claim that the cards differ. A valid response carrying unchanged
    /// content is a correct, completed refresh and may honestly report "checked" —
    /// card difference is a property of the world, not a success criterion.
    /// Covers both reconcile paths (`.repaint` and `.reconcile`): each assigns
    /// `items`, so each is a publication.
    case published

    /// This generation reached an honest failure terminal and set `error`: every
    /// attempt failed, or the response was inadmissible (`mayReplaceRendered`
    /// refused a typed-UNAVAILABLE or degraded body). Whatever is on screen is the
    /// reader's prior content, deliberately kept.
    case failed

    /// A newer generation claimed the feed while this one was in flight, so this
    /// one no longer speaks for the screen — **including about its own outcome**.
    /// Its response was discarded by design (the identity/generation refusal that
    /// keeps an old signed-in request from painting over a newer identity), and
    /// reporting the newer load's result as this one's would be the same lie
    /// relocated.
    case superseded

    /// Abandoned quietly: task teardown (a torn-down `.task`/`.refreshable`) or a
    /// cancelled request. No error was shown and none should be — but nothing was
    /// refreshed either, which is exactly the pair the old `error == nil` read
    /// could not distinguish.
    case cancelled
}

/// #5105 — the internal switch for the seated Discover opening, the native twin
/// of the web's `DISCOVER_OPENING_EDITION_ENABLED`
/// (`frontend/lib/discover/openingEditionOption.ts`).
///
/// ON, page 0's edition is the deck the reader browses whether or not it has a
/// "Live events" continuation: later pages are pinned to it at its own page
/// size, a retired edition is replaced by one unpinned page 0, and the
/// continuation (when there is one) is drawn under its own heading.
///
/// OFF retains the prior Discover behavior: the same
/// unpinned 200-card pages, the same merge, one flat list.
///
/// A constant, not a launch argument or a server field: the wire cannot tell an
/// options-OFF page from a seated deck with no continuation (both are an
/// edition with `continuation_start` absent), so turning this on is a release
/// decision made beside the server switch, never inferred from a response.
nonisolated enum DiscoverOpeningEditionOption {
    static let enabled = true
}

final class DiscoverViewModel: ObservableObject {
    @Published private(set) var items: [FeedItem] = [] {
        didSet {
            itemsVersion &+= 1
            // #10090: an adopted revision is the preview reader's membership.
            if !eventPreviewViews.isEmpty { adoptPreviewMemberships() }
        }
    }

    /// Monotonic version bumped on every `items` reassignment (L2-202 / C42 P2).
    /// The feed only ever replaces `items` wholesale — cold load, cache seed,
    /// pull-to-refresh, account switch, pagination merge — so a counter is a
    /// cheaper, more reliable "did the feed change" signal than diffing the array.
    /// `DiscoverView` folds this into its presentation memo signature so the
    /// interleave+group pipeline rebuilds when the feed actually changes, not on
    /// every SwiftUI body pass. Not `@Published`: it always changes in lockstep
    /// with `items`, whose publish already re-runs any dependent view body.
    private(set) var itemsVersion = 0

    /// #7074 — has a NETWORK publication already completed this app session?
    ///
    /// Read by ONE caller: the `#if DEBUG` changed-response rig, to decide whether
    /// the payload in hand is the one the experiment measures against (the first)
    /// or the one it stages a change into (every later one). It is deliberately
    /// NOT `!items.isEmpty`: **the last-good cache seed is a paint**, so that read
    /// made the first network load of a warm container the "second" one, staged
    /// both sides of the experiment identically, and produced the sentence *the
    /// feed did not change* from an instrument that had not run the experiment.
    /// See `LaunchRig.changedRefreshKey`.
    ///
    /// Set at the publication terminal only — not by the cache seed, not by a
    /// pagination splice, and not by any terminal that keeps last-good behind a
    /// banner. Session-scoped by construction: a fresh launch has published
    /// nothing, which is what a cold container means.
    private(set) var hasPublishedNetworkFeed = false

    /// #7074 — how many cards the changed-response rig will withhold from the NEXT
    /// network publication. `0` means the experiment is NOT armed.
    ///
    /// 🔴 THE ARMED WITNESS, AND THE JOURNEY IS UNSOUND WITHOUT IT. An unarmed rig
    /// and a rig whose change never reached the screen produce the SAME
    /// observation — *the feed did not change* — and that sentence is the product
    /// verdict the arm exists to reach. It has now been produced twice by
    /// instruments that had not run the experiment: native/244's type-coercing
    /// argument read, and a run where the container's cache seeded the page, the
    /// first network load FAILED, and the reader's pull therefore became the first
    /// publication — correctly unstaged, and indistinguishable from a defect
    /// without this field.
    ///
    /// It carries BOTH halves of "armed", which is why one number is enough: it is
    /// written only at the publication terminal (so a non-zero value proves payload
    /// A exists) and its value is the drop the call site actually read (so a
    /// non-zero value proves the launch argument arrived).
    ///
    /// Always `0` in Release: the call site that computes the drop is compiled out.
    private(set) var rigChangedRefreshDropArmed = 0

    #if DEBUG
    /// #7074 — the changed-response drop, when a UNIT TEST supplies it instead of
    /// the launch argument. `nil` (the shipping-shaped default) falls through to
    /// `LaunchRig.changedRefreshDrop()`, so the simulator journey exercises the
    /// real argument read and this property changes nothing for it.
    ///
    /// It exists so the warm-container regression above is provable in the pure
    /// suite: the alternative is writing the key into `UserDefaults.standard`,
    /// which is shared process state that would leak a shortened feed into every
    /// test running beside it — the same class of confound as the cache seed, and
    /// codex's instruction on this repair is to keep unrelated tests' state out of
    /// the rig's decision. Compiled out of Release with the call site that reads it.
    var rigChangedRefreshDropOverride: Int?
    #endif

    /// #4110: the `edition` of the list currently on screen — which ordered list
    /// the reader is looking at, not how fresh it is. Set by every writer that
    /// paints, alongside `items`, so the next response can be compared against
    /// what was actually painted rather than against the last thing decoded.
    /// Nil means we painted a list whose ordering we cannot vouch for (an older
    /// cached body, or an empty refusal), which `DiscoverFeedReconcile.decision`
    /// treats as "not equal".
    private(set) var paintedEdition: String?
    /// #11984: true only when the current `items` order actually came from
    /// `paintedEdition` (cache seed with edition, `.repaint`, or same-edition
    /// `.reconcile`). False when a non-reordering load (`mayReorder: false`)
    /// merged a newer `staged.edition` behind an already-painted prefix, so
    /// `loadMoreIfNeeded()` can paginate `paintedEdition` seamlessly while the
    /// next pull-to-refresh (`mayReorder: true`) still takes `.repaint`.
    private var paintedOrderMatchesEdition = true

    /// #5105: whether this view model consumes the seated opening at all. The
    /// shipping value is `DiscoverOpeningEditionOption.enabled`; tests set it.
    /// Off, every request, merge and render is the pre-#5105 path.
    var openingEditionEnabled = DiscoverOpeningEditionOption.enabled

    /// #5105: the seated edition the reader is browsing, set ONLY by a network
    /// publication while `openingEditionEnabled` is on and the page carried an
    /// edition — with a usable boundary or with none (a deck whose opening has
    /// no "Live events" continuation is still one pinned edition). A
    /// cache-seeded preview, any page with the option off, and an empty refusal
    /// leave it nil, which keeps pagination on the legacy path exactly as
    /// before. While set, every page is requested pinned to this token at the
    /// edition's own page size.
    private(set) var acceptedSeatedEdition: String?
    /// #5105: the page size the accepted edition was minted at. The server binds
    /// an edition to its `limit`, so a page asked at any other size reads
    /// `superseded` by construction.
    private var acceptedSeatedLimit = 50
    /// #5105: the accepted edition's boundary — nil when the edition has no
    /// continuation. Every pinned page restates it (or its absence); a page that
    /// states another one is not the same deck.
    private var acceptedSeatedStart: Int?
    /// #5105: the section each card of the accepted edition was SERVED in, keyed
    /// like the page dedup (`itemKey`). Recorded from the server's raw positions
    /// before any client filter, first sight wins, reset with the edition — so a
    /// filtered or malformed card can never move the boundary. Empty on the
    /// legacy path. Written in the same main-actor turn as `items` at every
    /// terminal that changes both, so the view never reads one list against the
    /// other's record.
    private(set) var seatedSections: [String: FeedSection] = [:]
    /// #5105: a pinned page came back retired and the one replacement page 0 has
    /// not landed. Pagination then targets that replacement, never the old offset.
    @Published private(set) var awaitingEditionReplacement = false

    /// Provenance of the data that FIRST became renderable for the current load
    /// (L2-208 Item 2 / C67 P2): `true` when the last-good cache seed produced the
    /// first renderable cards, `false` when the network did. Captured ONCE per load
    /// — the moment `items` first goes non-empty — and never flipped by a later
    /// same-load network replacement, so the view's on-screen first-render event
    /// reports the source that actually produced first paint rather than whatever
    /// `isShowingCachedContent` happens to read at `onAppear` time (a fast network
    /// hit can flip that flag to false before SwiftUI emits the render callback).
    /// Nil until the first renderable data lands; reset at each `load()` start. Not
    /// `@Published`: it is read only in the render callback, never drives layout.
    private(set) var firstDataFromCache: Bool?

    /// Immutable snapshot of the generation that FIRST became renderable for the
    /// current load (L2-210 Item 2 / C72). Stamped ONCE — the moment `items` first
    /// goes non-empty, from the cache seed or the network — and never mutated by a
    /// later same-load replacement. The view's on-screen first-render telemetry
    /// reads this frozen token (its own provenance + bounded item count) instead of
    /// live `items`/`isShowingCachedContent`, so a later generation, a same-card-ID
    /// row reuse, navigation, or a model mutation between data-ready and the render
    /// callback can never make the emitted event describe another generation. Nil
    /// until first renderable data lands; reset at each `load()` start.
    ///
    /// `@Published` (L2-212 Item 2 / C76): the view acknowledges the rendered
    /// generation through `.onChange(of: firstRenderGeneration)`, so a retained
    /// same-card-ID refresh still emits its new generation without assuming the first
    /// card's `onAppear` re-fires (SwiftUI does not re-run `onAppear` for retained
    /// row IDs). Mirrors `FeedViewModel.firstRenderGeneration` (Sports).
    @Published private(set) var firstRenderGeneration: DiscoverRenderGeneration?

    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published private(set) var loadingMore = false
    /// Exposed so the feed can show an honest end-of-feed card once pagination
    /// is exhausted (#902 item 9). Stays true until loadMoreIfNeeded confirms
    /// the API has no more pages.
    @Published private(set) var hasMore = true

    /// #14346: why this deck is short, for a reader who hid sports. The end card prints it.
    @Published private(set) var hiddenSportsNotice: String?

    /// #14346: the whole deck is hidden by the reader's own choices. That page says so with
    /// the end card, and is never blank. A load in flight or a failed one keeps its own words.
    var everyCardIsHidden14346: Bool {
        items.isEmpty && !loading && error == nil && !isRecovering && hiddenSportsNotice != nil
    }

    /// True while the currently rendered `items` came from the last-good disk
    /// cache and have not yet been replaced by a fresh server response (#1465).
    /// Lets the view stay honest that content is being revalidated.
    @Published private(set) var isShowingCachedContent = false

    /// True when a revalidation failed while last-good content is still on screen
    /// (#1465). The view surfaces a small, honest "showing recent — couldn't
    /// refresh" banner instead of silently presenting stale data as current.
    @Published private(set) var refreshFailedShowingCache = false

    /// When the currently shown last-good payload was stored, for honest staleness
    /// framing. Nil once fresh content replaces the cache.
    @Published private(set) var lastGoodStoredAt: Date?

    private var nextOffset = 0
    private let client: DiscoverFeedProviding
    /// Wall clock injectable so launch-freshness and background-return tests run without sleeping.
    private let now: @Sendable () -> Date
    private var backgroundedAt: Date?
    /// Read seam for the last-good disk cache (#1465). Nil in tests that only
    /// exercise pagination so those stay hermetic and network-only.
    private let lastGood: DiscoverLastGoodReading?
    /// Sink for stale-while-revalidate telemetry (#1465). Defaults to Firebase;
    /// injectable so tests can assert emitted events deterministically.
    private let telemetry: (@Sendable (DiscoverFeedTelemetry) -> Void)?

    /// Total wall-clock budget for transient retries of the initial load
    /// (L2-201 / #1472). One budget across ALL retries — NOT a fresh timeout per
    /// attempt — so a slow/timing-out request that consumes the budget yields a
    /// single attempt rather than multiplying one load into many long requests
    /// (C42 P3). Injectable so tests drive it deterministically.
    private let retryBudget: TimeInterval
    /// Total wall-clock budget for the initial load when a last-good cache seed is
    /// ALREADY painted (Q425, #2143).
    ///
    /// The 6s `retryBudget` exists to bound how long a user stares at a SPINNER.
    /// Behind a painted cache seed there is no spinner — the revalidate is silent
    /// (`if items.isEmpty { loading = true }` above), so the only thing the short
    /// budget buys is giving up on the fresh board sooner and keeping older bytes.
    /// For a personalized principal that trade is strictly bad, and it is the
    /// measured cause of the two-card screen:
    ///
    ///   Production, 2026-08-28, `limit=50&offset=0&event_pct=0.15`, same minute:
    ///     fresh session id (inert principal) → `shared_stale_hit`  0.49s
    ///     a real principal's session id      → `miss` (cold build) 4.48s, 50 cards
    ///
    /// A known principal cannot take the #2203 inert-principal share (its gate is
    /// `ctx == PersonalizationContext()`), and its response-cache entry is fresh
    /// for 5s / stale-servable for 300s — so essentially every app open pays the
    /// full private cold build. The server HAS a full 50-card board for that
    /// principal; a 6s ceiling in front of a ~4–6.5s build is what throws it away
    /// and settles the screen back to weeks-old disk bytes.
    ///
    /// This does NOT fix the build cost — that is #2143, owned by the latency
    /// lane. It stops the client from discarding a board it very nearly had.
    /// Bounded above by URLSession's 30/60s timeouts and the server's own 25s
    /// `FEED_TOTAL_BUDGET_MS`, so it cannot hang.
    private let seededRetryBudget: TimeInterval
    /// Backoff between transient retries, clamped to the remaining budget.
    private let retryBackoff: TimeInterval

    /// Delays between BACKGROUND recovery attempts made AFTER the initial load has
    /// already settled to the honest error with nothing on screen (#3180).
    ///
    /// This is not a longer budget — Q425's short empty-screen budget stands, and the
    /// reader still gets told the truth within it. It fixes the other half: that the
    /// truth was TERMINAL. Measured 2026-09-05 on master, first cold launch after a
    /// simulator erase: `GET /api/feed?limit=50` answered **200 in 7.08s**, one second
    /// past the 6s budget, so the phone drew "Couldn't load feed" over a response that
    /// was already on its way — and then sat there until someone tapped. The very next
    /// launch on the same build loaded normally, because the server's response cache
    /// was warm by then. That is precisely the failure a spaced retry heals, and it is
    /// invisible server-side: the request returned 200.
    ///
    /// Bounded on purpose. Three attempts over ~17s of waiting is enough to cover a
    /// slow cold build; a genuinely dark network settles to the same terminal error it
    /// reaches today, without a retry storm. Injectable so tests drive it
    /// deterministically, and so the existing deadline/SWR suites keep asserting the
    /// synchronous terminal state by passing an empty ladder.
    private let autoRecoveryDelays: [TimeInterval]

    /// The in-flight background recovery ladder, if one is running. At most one:
    /// scheduling cancels its predecessor, and any caller-initiated `load()`
    /// (pull-to-refresh, the Retry button, an identity rebind) cancels it outright —
    /// the newest load owns the feed and schedules its own recovery if it needs one.
    private var recoveryTask: Task<Void, Never>?

    /// #14346: listens for a changed interest that reached the account.
    private var savedInterestsObserver14346: AnyCancellable?

    /// True while the background recovery ladder is running, so the view can say the
    /// app is still trying instead of implying it has given up (#3180). The error card
    /// stays put while this is true — a recovery attempt must not flicker the screen
    /// back to a full-page spinner every few seconds.
    @Published private(set) var isRecovering = false

    /// Monotonic load identity (L2-201 / #1472). Each `load()` claims the next
    /// value; a load whose generation is superseded by a newer `load()` (pull to
    /// refresh, account switch, rapid re-entry) discards its late response instead
    /// of overwriting the current session's feed. Prevents a stale in-flight
    /// response from one identity clobbering another's.
    private var loadGeneration = 0
    /// 1.0.8 Item 3 — bounded single skew recovery per top-level load so an
    /// unseated continuation edition mismatch triggers replacement instead of
    /// collapsing to `hasMore = false` ("You're all caught up" at item 19).
    private var editionSkewRecoveries = 0

    /// Matches the Sports tab's live refresh pace (#13634 / FeedViewModel.autoRefreshInterval).
    static let liveRefreshInterval: TimeInterval = FeedViewModel.autoRefreshInterval

    // #9513: price delivery owns no editorial, pagination or impression state.
    private let priceClient: DiscoverPriceCardsProviding?
    private let makePriceMarketHandle: MarketStreamSubscription.Factory?
    private let makePriceEventHandle: (@MainActor (Int) throws -> LiveStreamHandle)?
    private let priceTickInterval: TimeInterval
    private let liveRefreshInterval: TimeInterval
    private let marketStreamDebounce: TimeInterval
    private let monitorNetworkPath: Bool
    private var visiblePriceCards: [String: [FeedItem]] = [:]
    private var priceDeliveryActive = false
    private var priceDeliveryGeneration = 0
    private var priceRequestTask: Task<Void, Never>?
    private var priceTickTask: Task<Void, Never>?
    private var priceRequestPending = false
    private var acceptedPriceCards: [String: FeedItem] = [:]
    /// Call 314 Part 2 / Call 320: item IDs for painted cards kept in seat when absent from fresh `/api/feed`.
    @Published private(set) var absentSeatedItemIds: Set<String> = []
    private var absentWithheldMarketIDs: Set<Int> = []
    private var absentRetryMarketIDs: Set<Int> = []
    private var deferredAbsentMarketIDs: Set<Int> = []
    private var absentVerificationTask: Task<Void, Never>?
    private let absentPriceTimeout: TimeInterval
    private var priceReadSequence = 0
    private var priceReadPacer = DiscoverPriceReadPacer()
    private var priceEpochs: [String: Double] = [:]
    private var priceFences: [String: DiscoverPriceRefresh.MarketFence] = [:]
    private var marketPriceStreams: [MarketStreamSubscription] = []
    private var marketPriceIDs: [Int] = []
    private var marketStreamReconcileTask: Task<Void, Never>?
    private var eventPriceStreams: [Int: LiveStreamController] = [:]
    private var lastPriceRefreshFailed = false
    private var networkPathSatisfied = true
    private var networkMonitorHolder: DiscoverNetworkMonitorHolder13634?

    /// #13634 — True ONLY while live price refresh is running and healthy for Discover.
    /// When paused, offline, cached-on-failure, or stopped, cards print whole percents
    /// rather than a frozen tenth.
    @Published private(set) var livePriceRefreshRunning = false

    /// #10090 — what a card in view shows of its venue's move at arrival: the
    /// streamed game cards' shown blend previews and the held markets' admitted
    /// legs. Never part of `items` (the committed store, which the price book,
    /// adoption and the feed cache read): the view lays it over the card it
    /// draws (`previewed(_:)`). Empty when the server sends no preview.
    @Published private(set) var cardPreviews = DiscoverCardPreviews()
    /// #10090 — one v3 reader per streamed game card (`DiscoverEventPreview`).
    private var eventPreviewViews: [Int: DiscoverEventPreview] = [:]
    /// #10090 — the held markets' preview states (`DiscoverMarketPreview`).
    private var marketPreviewStates: [Int: DiscoverMarketPreviewState] = [:]
    /// Monotonic, like the event page's `previewNow`; injectable for tests.
    private let previewNow: () -> TimeInterval
    private var previewExpiry: Task<Void, Never>?


    /// First useful deck: request the 20 cards initially displayed by Discover.
    /// Ranking still happens on the server; the existing cursor and short-page
    /// refill fetch the rest after these cards can render. This keeps another 30
    /// cards' transfer, decoding and presentation off the first network paint.
    static let firstPageLimit = 20

    /// Upper bound on how many consecutive duplicate-only / ineligible server
    /// pages a single loadMore pass will scan before surfacing a retryable
    /// error instead of spinning forever (L2-192 Item 2). Each page is up to
    /// `limit` rows, so this is a wide-but-finite forward window.
    private static let maxPageScans = 6

    @MainActor
    func setPriceCardsVisible(owner: String, cards: [FeedItem], visible: Bool) {
        if visible { visiblePriceCards[owner] = DiscoverPriceRefresh.leaves(cards) }
        else { visiblePriceCards.removeValue(forKey: owner) }
        reconcilePriceSubscriptions()
        if visible && !deferredAbsentMarketIDs.isEmpty {
            let newlyVisibleDeferred = Array(Set(
                visiblePriceLeaves.compactMap { leaf -> Int? in
                    guard let mid = leaf.futures?.id, deferredAbsentMarketIDs.contains(mid) else { return nil }
                    return mid
                }
            )).sorted()
            if !newlyVisibleDeferred.isEmpty {
                deferredAbsentMarketIDs.subtract(newlyVisibleDeferred)
                let gen = loadGeneration
                Task { @MainActor [weak self] in
                    await self?.verifyAbsentPaintedMarkets(newlyVisibleDeferred, generation: gen)
                }
            }
        }
    }

    @MainActor
    func updateVisiblePriceCards(owner: String, cards: [FeedItem]) {
        guard visiblePriceCards[owner] != nil else { return }
        setPriceCardsVisible(owner: owner, cards: cards, visible: true)
    }

    @MainActor
    private var visiblePriceLeaves: [FeedItem] {
        let keys = Set(visiblePriceCards.values.flatMap { $0 }.map(\.id))
        var seen = Set<String>()
        return DiscoverPriceRefresh.leaves(items).filter { keys.contains($0.id) && seen.insert($0.id).inserted }
    }

    @MainActor
    private func updateLivePriceRefreshRunning() {
        let running = priceDeliveryActive
            && priceClient != nil
            && networkPathSatisfied
            && !lastPriceRefreshFailed
            && !isShowingCachedContent
            && !refreshFailedShowingCache
        if livePriceRefreshRunning != running {
            livePriceRefreshRunning = running
        }
    }

    @MainActor
    private func startNetworkPathMonitorIfNeeded() {
        guard monitorNetworkPath, networkMonitorHolder == nil else { return }
        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { [weak self] path in
            let satisfied = path.status == .satisfied
            Task { @MainActor [weak self] in
                self?.handleNetworkPathSatisfied(satisfied)
            }
        }
        monitor.start(queue: DispatchQueue(label: "com.bainluck.discover.netpath"))
        networkMonitorHolder = DiscoverNetworkMonitorHolder13634(monitor: monitor)
    }

    @MainActor
    private func stopNetworkPathMonitor() {
        networkMonitorHolder = nil
    }

    @MainActor
    private func handleNetworkPathSatisfied(_ satisfied: Bool) {
        let changed = networkPathSatisfied != satisfied
        networkPathSatisfied = satisfied
        updateLivePriceRefreshRunning()
        if changed, satisfied, priceDeliveryActive {
            reconcilePriceSubscriptions()
            requestPriceRefresh()
        }
    }

    @MainActor
    func setPriceDeliveryActive(_ active: Bool) {
        guard active != priceDeliveryActive else { return }
        priceDeliveryActive = active
        priceDeliveryGeneration += 1
        if !active {
            priceRequestTask?.cancel(); priceRequestTask = nil
            priceTickTask?.cancel(); priceTickTask = nil
            priceRequestPending = false
            stopNetworkPathMonitor()
            marketStreamReconcileTask?.cancel(); marketStreamReconcileTask = nil
            marketPriceStreams.forEach { $0.stop() }; marketPriceStreams = []; marketPriceIDs = []
            eventPriceStreams.values.forEach { $0.stop() }; eventPriceStreams = [:]
            // #10090: no socket vouches for any preview now.
            eventPreviewViews = [:]; marketPreviewStates = [:]
            publishPreviews()
            updateLivePriceRefreshRunning()
            return
        }
        guard priceClient != nil else {
            updateLivePriceRefreshRunning()
            return
        }
        startNetworkPathMonitorIfNeeded()
        if networkPathSatisfied {
            lastPriceRefreshFailed = false
        }
        updateLivePriceRefreshRunning()
        reconcilePriceSubscriptions()
        requestPriceRefresh()
        let tickSeconds = max(priceTickInterval, 0.01)
        let tickNs = UInt64(tickSeconds * 1_000_000_000)
        let ticksPerRefresh = max(1, Int((liveRefreshInterval / tickSeconds).rounded()))
        priceTickTask = Task { @MainActor [weak self] in
            var ticks = 0
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: tickNs)
                guard !Task.isCancelled, let self, self.priceDeliveryActive else { return }
                self.eventPriceStreams.values.forEach { $0.tick() }
                ticks += 1
                // Reconcile lost pubsub/terminal frames at Sports tab pace (#13634).
                if ticks % ticksPerRefresh == 0 {
                    self.reconcilePriceSubscriptions()
                    self.requestPriceRefresh()
                }
                if !self.absentRetryMarketIDs.isEmpty, !self.loading, !self.loadingMore {
                    let retryIDs = Array(self.absentRetryMarketIDs).sorted()
                    let gen = self.loadGeneration
                    Task { @MainActor [weak self] in
                        await self?.verifyAbsentPaintedMarkets(retryIDs, generation: gen)
                    }
                }
            }
        }
    }

    @MainActor
    private func visibleOpenMarketIDs(from leaves: [FeedItem]? = nil) -> [Int] {
        let source = leaves ?? visiblePriceLeaves
        return Array(Set(source.compactMap { item -> Int? in
            guard let market = item.futures,
                  !DiscoverPriceRefresh.marketIsResolved(market),
                  market.probabilityWithheld != true,
                  !absentWithheldMarketIDs.contains(market.id) else { return nil }
            return market.id
        })).sorted()
    }

    /// Expands the active visible market set up to `MAX_MARKETS` (50) using other
    /// open futures markets already in the loaded deck so scrolling across cards
    /// keeps the same SSE connection open rather than reopening on every card.
    @MainActor
    private func desiredMarketStreamIDs(for visibleMarkets: [Int]) -> [Int] {
        guard !visibleMarkets.isEmpty else { return [] }
        var combined = Set(visibleMarkets)
        if combined.count < 50 {
            for item in DiscoverPriceRefresh.leaves(items) {
                guard let market = item.futures,
                      !DiscoverPriceRefresh.marketIsResolved(market),
                      market.probabilityWithheld != true,
                      !absentWithheldMarketIDs.contains(market.id) else { continue }
                combined.insert(market.id)
                if combined.count >= 50 { break }
            }
        }
        return Array(combined).sorted()
    }

    @MainActor
    private func applyMarketStreamIDs(_ markets: [Int], visibleSet: Set<Int>) {
        marketStreamReconcileTask?.cancel()
        marketStreamReconcileTask = nil
        dropMarketPreviews(marketPreviewStates.keys.filter { !visibleSet.contains($0) })
        guard markets != marketPriceIDs else { return }
        marketPriceStreams.forEach { $0.stop() }; marketPriceStreams = []
        marketPriceIDs = markets
        for start in stride(from: 0, to: markets.count, by: 50) {
            let subscription = MarketStreamSubscription(makeHandle: makePriceMarketHandle,
                onInvalidate: { [weak self] _ in self?.requestPriceRefresh() },
                onPreview: { [weak self] frame in self?.receiveMarketPreview(frame) },
                onPreviewReset: { [weak self] ids in self?.dropMarketPreviews(ids) })
            marketPriceStreams.append(subscription)
            subscription.start(ids: Array(markets[start..<min(start + 50, markets.count)]))
        }
    }

    @MainActor
    private func reconcilePriceSubscriptions() {
        guard priceDeliveryActive, priceClient != nil else { return }
        let visible = visiblePriceLeaves
        let visibleMarkets = visibleOpenMarketIDs(from: visible)
        let visibleSet = Set(visibleMarkets)
        // #10090: a market out of view drops its preview immediately even when the
        // surrounding deck keeps the shared SSE stream open across scroll steps.
        dropMarketPreviews(marketPreviewStates.keys.filter { !visibleSet.contains($0) })

        if visibleMarkets.isEmpty {
            applyMarketStreamIDs([], visibleSet: visibleSet)
        } else if marketPriceIDs.isEmpty || marketStreamDebounce <= 0 {
            if marketPriceIDs.isEmpty || !visibleSet.isSubset(of: Set(marketPriceIDs)) {
                applyMarketStreamIDs(desiredMarketStreamIDs(for: visibleMarkets), visibleSet: visibleSet)
            }
        } else if visibleSet.isSubset(of: Set(marketPriceIDs)) {
            marketStreamReconcileTask?.cancel()
            marketStreamReconcileTask = nil
        } else {
            let generation = priceDeliveryGeneration
            let debounce = marketStreamDebounce
            marketStreamReconcileTask?.cancel()
            marketStreamReconcileTask = Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: UInt64(debounce * 1_000_000_000))
                guard !Task.isCancelled, let self, self.priceDeliveryActive,
                      generation == self.priceDeliveryGeneration else { return }
                self.marketStreamReconcileTask = nil
                let currentVisible = self.visibleOpenMarketIDs()
                let currentSet = Set(currentVisible)
                guard !currentSet.isSubset(of: Set(self.marketPriceIDs)) else { return }
                self.applyMarketStreamIDs(
                    self.desiredMarketStreamIDs(for: currentVisible),
                    visibleSet: currentSet
                )
            }
        }
        let events = Set(visible.compactMap { item -> Int? in
            guard let event = item.event, ["live", "scheduled", "suspended"].contains(event.status ?? "") else { return nil }
            return event.id
        })
        for id in Array(eventPriceStreams.keys) where !events.contains(id) {
            eventPriceStreams.removeValue(forKey: id)?.stop()
        }
        // #10090: a card out of view drops its reader, and its preview, with its stream.
        for id in Array(eventPreviewViews.keys) where !events.contains(id) {
            eventPreviewViews.removeValue(forKey: id)
        }
        for id in events where eventPriceStreams[id] == nil || eventPriceStreams[id]?.state.stopped == true {
            openEventPriceStream(id)
        }
        publishPreviews()
        // New visible cards reconcile from REST too; opening a socket does not
        // claim that the stale feed-cache body was a current quote.
        requestPriceRefresh()
    }

    /// One visible game card's stream. #10090: it opts into authority-v3, the
    /// only protocol the preview producer reaches, and wires the card's reader
    /// exactly as the event page wires its own (`DiscoverEventPreview`). The
    /// card's revision is adopted as membership first, so the v3 open that
    /// follows is admitted.
    @MainActor
    private func openEventPriceStream(_ id: Int) {
        eventPriceStreams.removeValue(forKey: id)?.stop()
        var view = eventPreviewViews[id] ?? DiscoverEventPreview()
        _ = view.adoptMembership(of: previewCard(id))
        eventPreviewViews[id] = view
        let factory = makePriceEventHandle
        let stream = LiveStreamController(open: {
            if let factory { return try factory(id) }
            let transport = try LiveEventStreamTransport(eventId: id, authorityPreviews: true)
            transport.connect()
            return transport
        }, now: { Date().timeIntervalSince1970 }, onFrame: { [weak self] frame in
            self?.requestPriceRefresh()
            self?.updateEventPreview(id) { view, card, now in view.frame(frame, eventId: id, card: card, now: now) }
        }, onDeliveringChange: { [weak self] delivering in
            self?.requestPriceRefresh()
            if !delivering { self?.updateEventPreview(id) { view, _, _ in view.handover = nil } }
        }, onReconcile: { [weak self] control in
            self?.updateEventPreview(id) { view, _, _ in view.reconcile(control, eventId: id) }
        }, onPreviewFloor: { [weak self] raw in
            self?.updateEventPreview(id) { view, card, now in view.floorControl(raw, eventId: id, card: card, now: now) }
        }, onPreviewInvalidate: { [weak self] in
            self?.updateEventPreview(id) { view, _, _ in view.invalidate() }
        }, onPreviewOpenV3: { [weak self] raw in
            self?.updateEventPreview(id) { view, _, _ in view.open(raw, eventId: id) }
        }, onPreviewV3: { [weak self] raw, receivedAt in
            // The wait between assembly and this handler comes out of its lifetime.
            let waited = receivedAt.map { max(0, ProcessInfo.processInfo.systemUptime - $0) } ?? 0
            self?.updateEventPreview(id) { view, _, now in view.preview(raw, eventId: id, now: now - waited) }
        }, onPreviewReset: { [weak self] in
            self?.updateEventPreview(id) { view, _, _ in view.reset() }
        })
        eventPriceStreams[id] = stream
        stream.start()
    }

    // MARK: - #10090 card previews

    /// `item` as the screen draws it: its admitted preview overlaid, or `item`
    /// itself. Never written back into `items`.
    @MainActor
    func previewed(_ item: FeedItem) -> FeedItem { cardPreviews.overlay(item) }

    @MainActor
    private func previewCard(_ id: Int) -> FeedEventData? {
        DiscoverPriceRefresh.leaves(items).lazy.compactMap(\.event).first { $0.id == id }
    }

    /// Apply `change` to a streamed card's reader; publish only what is shown.
    @MainActor
    private func updateEventPreview(_ id: Int,
                                    _ change: (inout DiscoverEventPreview, FeedEventData?, TimeInterval) -> Void) {
        guard var view = eventPreviewViews[id] else { return }
        change(&view, previewCard(id), previewNow())
        eventPreviewViews[id] = view
        publishPreviews()
    }

    /// Every streamed card re-adopts its revision; a changed membership closes
    /// and reopens that card's stream, as on the event page.
    @MainActor
    private func adoptPreviewMemberships() {
        var reopen: [Int] = []
        for (id, var view) in eventPreviewViews {
            if view.adoptMembership(of: previewCard(id)) { reopen.append(id) }
            eventPreviewViews[id] = view
        }
        for id in reopen where eventPriceStreams[id] != nil { openEventPriceStream(id) }
        publishPreviews()
    }

    @MainActor
    private func receiveMarketPreview(_ frame: DiscoverMarketPreviewFrame) {
        // Ignore previews for markets subscribed on the shared deck stream but currently off screen:
        // keeps `seq` gating aligned with `visiblePriceLeaves` until the card scrolls into view.
        let visibleMarketIDs = Set(visibleOpenMarketIDs())
        guard visibleMarketIDs.contains(frame.marketId),
              marketPriceIDs.contains(frame.marketId),
              !absentWithheldMarketIDs.contains(frame.marketId) else { return }
        let next = DiscoverMarketPreview.apply(marketPreviewStates, frame, receivedAt: previewNow())
        guard next != marketPreviewStates else { return }
        marketPreviewStates = next
        publishPreviews()
    }

    @MainActor
    private func dropMarketPreviews(_ ids: [Int]) {
        let next = DiscoverMarketPreview.drop(marketPreviewStates, ids)
        guard next != marketPreviewStates else { return }
        marketPreviewStates = next
        publishPreviews()
    }

    /// Publishes the shown previews when they change, and re-renders once when
    /// the next one's lifetime ends, so an expired provisional value gives way
    /// to the committed one without a frame.
    @MainActor
    private func publishPreviews() {
        var shown = DiscoverCardPreviews(events: eventPreviewViews.compactMapValues(\.shown),
                                         markets: marketPreviewStates, now: cardPreviews.now)
        guard shown.events != cardPreviews.events || shown.markets != cardPreviews.markets else { return }
        shown.now = previewNow()
        cardPreviews = shown
        schedulePreviewExpiry()
    }

    @MainActor
    private func schedulePreviewExpiry() {
        previewExpiry?.cancel()
        previewExpiry = nil
        guard let due = cardPreviews.nextExpiry else { return }
        // Capped at a minute: the producer's ttl ceiling.
        let wait = min(max(0, due - previewNow()), 60)
        previewExpiry = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000) + 1_000_000)
            guard !Task.isCancelled, let self else { return }
            self.cardPreviews.now = self.previewNow()
            self.schedulePreviewExpiry()
        }
    }

    @MainActor
    private func requestPriceRefresh() {
        guard priceDeliveryActive, !visiblePriceLeaves.isEmpty, priceClient != nil else { return }
        priceRequestPending = true
        guard priceRequestTask == nil, !loading, !loadingMore else { return }
        let generation = priceDeliveryGeneration
        priceRequestTask = Task { @MainActor [weak self] in
            guard let self else { return }
            while !Task.isCancelled, self.priceDeliveryActive, self.priceRequestPending,
                  generation == self.priceDeliveryGeneration, !self.loading, !self.loadingMore {
                self.priceRequestPending = false
                await self.refreshPricesInPlace()
            }
            guard generation == self.priceDeliveryGeneration else { return }
            self.priceRequestTask = nil
        }
    }

    /// A fresh bounded projection of exactly the visible cards. The feed cache,
    /// ranking, pagination offsets and impression-generation state are untouched.
    @MainActor
    func refreshPricesInPlace() async {
        guard let priceClient, priceDeliveryActive, !loading, !loadingMore else { return }
        if !absentRetryMarketIDs.isEmpty || !deferredAbsentMarketIDs.isEmpty {
            let visibleDeferred = visiblePriceLeaves.compactMap { leaf -> Int? in
                guard let mid = leaf.futures?.id, deferredAbsentMarketIDs.contains(mid) else { return nil }
                return mid
            }
            let absentCheckIDs = Array(absentRetryMarketIDs.union(visibleDeferred)).sorted()
            if !absentCheckIDs.isEmpty {
                deferredAbsentMarketIDs.subtract(absentCheckIDs)
                await verifyAbsentPaintedMarkets(absentCheckIDs, generation: loadGeneration)
            }
        }
        priceReadSequence += 1
        let sequence = priceReadSequence
        let generation = priceDeliveryGeneration
        let load = loadGeneration
        let principal = await client.currentFeedPrincipal()
        let leaves = visiblePriceLeaves
        do {
            for start in stride(from: 0, to: leaves.count, by: 50) {
                let requestedBatch = Array(leaves[start..<min(start + 50, leaves.count)])
                // Space every HTTP batch, including bursts from several event
                // sockets. Keep the pending trailing invalidation while asleep.
                while priceReadPacer.delay(at: Date().timeIntervalSince1970) > 0 {
                    let wait = min(60, priceReadPacer.delay(at: Date().timeIntervalSince1970))
                    try await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                    guard !Task.isCancelled, priceDeliveryActive, generation == priceDeliveryGeneration,
                          load == loadGeneration, sequence == priceReadSequence else { return }
                }
                guard !Task.isCancelled, priceDeliveryActive, generation == priceDeliveryGeneration,
                      load == loadGeneration, sequence == priceReadSequence else { return }
                let stillVisible = Set(visiblePriceLeaves.map(\.id))
                let batch = requestedBatch.filter { stillVisible.contains($0.id) }
                guard !batch.isEmpty else { continue }
                priceReadPacer.didDispatch(at: Date().timeIntervalSince1970)
                let response = try await priceClient.fetchDiscoverPriceCards(
                    eventIds: batch.compactMap { $0.event?.id }, marketIds: batch.compactMap { $0.futures?.id })
                let currentPrincipal = await client.currentFeedPrincipal()
                guard !Task.isCancelled, priceDeliveryActive, generation == priceDeliveryGeneration,
                      load == loadGeneration, sequence == priceReadSequence, principal == currentPrincipal else { return }
                // Never let an unsolicited identity or a card that has since
                // scrolled away consume this response's price authority.
                let requested = Set(batch.map(\.id)).intersection(Set(visiblePriceLeaves.map(\.id)))
                let bounded = DiscoverPriceCards(items: response.items.filter { requested.contains($0.id) },
                    dispositions: response.dispositions, builtAt: response.builtAt)
                items = DiscoverPriceRefresh.apply(bounded, to: items, epochs: &priceEpochs, fences: &priceFences)
                for item in DiscoverPriceRefresh.leaves(items) where priceEpochs[item.id] != nil {
                    acceptedPriceCards[item.id] = item
                }
                lastPriceRefreshFailed = false
                updateLivePriceRefreshRunning()
            }
        } catch {
            guard !Task.isCancelled, priceDeliveryActive, generation == priceDeliveryGeneration,
                  sequence == priceReadSequence else { return }
            lastPriceRefreshFailed = true
            updateLivePriceRefreshRunning()
            if priceReadPacer.observe(error, at: Date().timeIntervalSince1970) {
                priceRequestPending = true
                requestPriceRefresh()
            }
            // Keep last-good prices. Rate limits retry after their cooldown;
            // other failures flip live tenths off until refresh recovers.
        }
    }

    /// Call 314 Part 2 / Call 320: asks `/api/feed/price-cards` for painted market
    /// cards omitted from a fresh `/api/feed` answer without blocking `load()`.
    @MainActor
    private func verifyAbsentPaintedMarkets(_ marketIDs: [Int], generation: Int) async {
        guard !marketIDs.isEmpty, let priceClient, generation == loadGeneration else { return }
        var didMutate = false
        for start in stride(from: 0, to: marketIDs.count, by: 50) {
            guard generation == loadGeneration, !Task.isCancelled else { return }
            let batch = Array(marketIDs[start..<min(start + 50, marketIDs.count)])
            let batchSet = Set(batch)
            if let response = await fetchAbsentPriceCardsWithTimeout(priceClient: priceClient, marketIds: batch) {
                guard generation == loadGeneration, !Task.isCancelled else { return }
                let resolution = DiscoverPriceRefresh.applyAbsentResolution(
                    response,
                    queriedMarketIDs: batchSet,
                    to: items,
                    accepted: &acceptedPriceCards,
                    epochs: &priceEpochs,
                    fences: &priceFences
                )
                items = resolution.items
                absentWithheldMarketIDs.subtract(resolution.resolvedIDs)
                absentRetryMarketIDs.subtract(resolution.resolvedIDs)
                deferredAbsentMarketIDs.subtract(resolution.resolvedIDs)
                absentWithheldMarketIDs.formUnion(resolution.terminallyWithheldIDs)
                absentRetryMarketIDs.subtract(resolution.terminallyWithheldIDs)
                deferredAbsentMarketIDs.subtract(resolution.terminallyWithheldIDs)
                if !resolution.terminallyWithheldIDs.isEmpty {
                    dropMarketPreviews(Array(resolution.terminallyWithheldIDs))
                }
                didMutate = true
            } else {
                guard generation == loadGeneration, !Task.isCancelled else { return }
                for mid in batchSet {
                    let key = "futures-\(mid)"
                    acceptedPriceCards.removeValue(forKey: key)
                    priceEpochs.removeValue(forKey: key)
                    priceFences.removeValue(forKey: key)
                }
                dropMarketPreviews(batch)
                items = DiscoverPriceRefresh.withholdingProbabilities(forMarketIDs: batchSet, in: items)
                absentWithheldMarketIDs.formUnion(batchSet)
                absentRetryMarketIDs.formUnion(batchSet)
                deferredAbsentMarketIDs.subtract(batchSet)
                didMutate = true
            }
        }
        if didMutate && generation == loadGeneration {
            reconcilePriceSubscriptions()
        }
    }

    private func fetchAbsentPriceCardsWithTimeout(
        priceClient: DiscoverPriceCardsProviding,
        marketIds: [Int]
    ) async -> DiscoverPriceCards? {
        let timeout = max(absentPriceTimeout, 0.01)
        return await withTaskGroup(of: DiscoverPriceCards??.self) { group in
            group.addTask {
                do {
                    return try await priceClient.fetchDiscoverPriceCards(eventIds: [], marketIds: marketIds)
                } catch {
                    return .some(nil)
                }
            }
            group.addTask {
                try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
                return .some(nil)
            }
            defer { group.cancelAll() }
            guard let first = await group.next() else { return nil }
            return first ?? nil
        }
    }

    init(
        client: DiscoverFeedProviding = APIClient.shared,
        priceClient: DiscoverPriceCardsProviding? = nil,
        makePriceMarketHandle: MarketStreamSubscription.Factory? = nil,
        makePriceEventHandle: (@MainActor (Int) throws -> LiveStreamHandle)? = nil,
        previewNow: (() -> TimeInterval)? = nil,
        now: (@Sendable () -> Date)? = nil,
        lastGood: DiscoverLastGoodReading? = APIClient.shared,
        telemetry: (@Sendable (DiscoverFeedTelemetry) -> Void)? = { AnalyticsService.trackDiscoverFeedCache($0) },
        retryBudget: TimeInterval = 6,
        seededRetryBudget: TimeInterval = 20,
        retryBackoff: TimeInterval = 1,
        autoRecoveryDelays: [TimeInterval] = [2, 5, 10],
        priceTickInterval: TimeInterval = 5,
        liveRefreshInterval: TimeInterval = DiscoverViewModel.liveRefreshInterval,
        marketStreamDebounce: TimeInterval = 1.5,
        absentPriceTimeout: TimeInterval = 3.0,
        monitorNetworkPath: Bool = true
    ) {
        self.client = client
        self.priceClient = priceClient ?? (client as? DiscoverPriceCardsProviding)
        self.makePriceMarketHandle = makePriceMarketHandle
        self.makePriceEventHandle = makePriceEventHandle
        self.previewNow = previewNow ?? { ProcessInfo.processInfo.systemUptime }
        self.now = now ?? Date.init
        self.lastGood = lastGood
        self.telemetry = telemetry
        self.retryBudget = retryBudget
        self.seededRetryBudget = seededRetryBudget
        self.retryBackoff = retryBackoff
        self.autoRecoveryDelays = autoRecoveryDelays
        self.priceTickInterval = priceTickInterval
        self.liveRefreshInterval = liveRefreshInterval
        self.marketStreamDebounce = marketStreamDebounce
        self.absentPriceTimeout = absentPriceTimeout
        self.monitorNetworkPath = monitorNetworkPath
        savedInterestsObserver14346 = NotificationCenter.default
            .publisher(for: .savedInterestsDidChange14346)
            .sink { [weak self] _ in
                guard let self else { return }
                Task { await self.reloadForSavedInterests14346() }
            }
    }

    /// #1883: one set, shared with the view (they were byte-identical copies).
    private static var sportsCategories: Set<String> { DiscoverCategory.sportsCategories }

    /// - Parameter isRecoveryAttempt: true only when the background recovery ladder
    ///   (#3180) drove this load. Such a load neither cancels the ladder that is
    ///   awaiting it nor schedules a second one; the ladder owns both decisions. Every
    ///   caller-initiated load (cold start, pull-to-refresh, Retry, identity rebind)
    ///   leaves this false and therefore supersedes any ladder already running.
    /// - Returns: what THIS generation did — see ``DiscoverLoadOutcome``. Callers
    ///   that only want the side effects (cold start, Retry, the recovery ladder,
    ///   identity rebind) may discard it; `refreshFeed` must not, because "nobody
    ///   set an error" is not "the feed was refreshed" (#7170).
    @discardableResult
    @MainActor
    func load(
        isRecoveryAttempt: Bool = false,
        mayReorder: Bool = true,
        allowCacheSeed: Bool = true
    ) async -> DiscoverLoadOutcome {
        // A caller-initiated load owns the feed from here: stop any recovery ladder
        // still counting down behind the error card. If this load also ends with
        // nothing to show, its own terminal schedules a fresh one.
        if !isRecoveryAttempt { cancelColdStartRecovery() }
        // Claim a load identity so a superseded (older) load discards its late
        // response instead of overwriting a newer session's feed (L2-201 / #1472).
        loadGeneration &+= 1
        if mayReorder { editionSkewRecoveries = 0 }
        let generation = loadGeneration
        defer {
            if generation == loadGeneration, !loading { reconcilePriceSubscriptions() }
        }
        let loadStart = Date()
        // Re-arm first-render provenance for this load (L2-208 Item 2): the next
        // data to become renderable — cache seed or network — stamps it once.
        firstDataFromCache = nil
        // Re-arm the immutable render-generation token (L2-210 Item 2): the next
        // data to become renderable stamps it once, frozen for this load.
        firstRenderGeneration = nil

        // Serialize the no-token divergent cleanup before cache admission (L2-212
        // Item 1 / C76). At cold launch the optimistic namespace is seeded from the
        // last-known signed-in id BEFORE auth restore resolves. When that id has no
        // restorable credential (the credential store and last-known-id store
        // diverged — id present, token gone), painting the `user:<id>` last-good
        // would surface a signed-in user's personalized cache to someone who is
        // effectively anonymous, in the window before AuthManager's cleanup flips the
        // namespace to anonymous. Gate the seed on that resolution: a signed-in
        // namespace admits its personalized last-good ONLY when a credential is
        // eligible for restore — the valid returning user still paints immediately,
        // with no added delay — while the divergent no-token state skips the seed and
        // lets the cleanup resolve the namespace to anonymous first.
        let seedContext = await client.optimisticSeedContext()
        guard generation == loadGeneration else { return .superseded }
        let seedAdmissible = Self.shouldSeedOptimisticCache(
            signedInNamespace: seedContext.signedInNamespace,
            credentialEligibleForRestore: seedContext.credentialEligibleForRestore)

        // Stale-while-revalidate (#1465): on a cold view model, seed the last
        // successful payload from disk so a first card renders immediately instead
        // of blocking on the 9–13s cold `/api/feed` miss (#1459). The view re-runs
        // its `now`-relative eligibility gate on this content, so nothing here
        // extends how long a settled/aged card may survive.
        if items.isEmpty, allowCacheSeed, seedAdmissible, let lastGood {
            let t0 = now()
            let cached = await lastGood.loadLastGoodFeed()
            // A newer load() started while we read the disk cache — its identity
            // owns the feed now; do not seed stale content over it.
            guard generation == loadGeneration else { return .superseded }
            let nowDate = now()
            if let cached, cached.isFreshForLaunch(now: nowDate) {
                let renderable = Self.renderable(cached.response.items)
                if renderable.isEmpty {
                    telemetry?(DiscoverFeedTelemetry(
                        outcome: .cacheMiss, cacheDecodeMs: Self.elapsedMs(since: t0),
                        itemCount: 0))
                } else {
                    let mergeStart = now()
                    items = DiscoverPriceRefresh.retainingPrices(Self.interleave(renderable), accepted: &acceptedPriceCards, fences: &priceFences)
                    // #4110: record WHICH ordered list this paint is, so the
                    // network response that follows can tell whether it is the
                    // same one. A pre-`edition` cached body leaves this nil, which
                    // the decision reads as "not equal" — the safe direction.
                    paintedEdition = cached.response.edition
                    paintedOrderMatchesEdition = cached.response.edition != nil
                    // #5105: a saved preview is never an accepted seated edition.
                    acceptedSeatedEdition = nil
                    acceptedSeatedStart = nil
                    seatedSections = [:]
                    // First paint provenance: the cache seed produced first paint.
                    if firstDataFromCache == nil { firstDataFromCache = true }
                    // Freeze the render-generation token from the cache seed
                    // (L2-210 Item 2; L2-212 Item 2 / C76): the canonical token
                    // {generation, started_at, provenance, item_count}, provenance
                    // cache, count = the seeded cards, started_at anchored to this
                    // load's frozen start.
                    if firstRenderGeneration == nil {
                        firstRenderGeneration = DiscoverRenderGeneration(
                            generation: generation, startedAt: loadStart,
                            provenance: "cache", itemCount: items.count)
                    }
                    let mergeMs = Self.elapsedMs(since: mergeStart)
                    hasMore = cached.response.hasMore
                    hiddenSportsNotice = cached.response.hiddenSportsNotice
                    nextOffset = Self.pageBoundary(cached.response, from: 0)
                    loading = false
                    error = nil
                    isShowingCachedContent = true
                    refreshFailedShowingCache = false
                    lastGoodStoredAt = cached.storedAt
                    updateLivePriceRefreshRunning()
                    telemetry?(DiscoverFeedTelemetry(
                        outcome: .cacheHitServed, cacheDecodeMs: Self.elapsedMs(since: t0),
                        itemCount: renderable.count,
                        cacheAgeSeconds: cached.age(now: nowDate),
                        mergeMs: mergeMs,
                        dataReadyMs: Self.elapsedMs(since: loadStart)))
                }
            } else {
                telemetry?(DiscoverFeedTelemetry(
                    outcome: .cacheMiss, cacheDecodeMs: Self.elapsedMs(since: t0),
                    itemCount: 0,
                    cacheAgeSeconds: cached?.age(now: nowDate)))
            }
        }

        // Only show the blocking loading state when there is nothing to render.
        // When last-good seeded content, revalidation happens silently behind it.
        if items.isEmpty {
            loading = true
            error = nil
        }
        // Whether a first card is already on screen from the cache seed. When
        // false, the network success below is what makes the data ready, so its
        // `dataReadyMs` is the cold time-to-data-ready (the on-screen first render
        // is tracked separately by the view — L2-206 Item 3).
        let seededFromCache = !items.isEmpty

        // One bounded first-page fetch with deadline-aware, classified retries
        // (L2-201 / #1472). The prior code re-issued a normalized-identical
        // `event_pct: nil` fallback (a no-op the backend collapses to the same
        // Discover page) and retried EVERY error — decode/4xx included — up to a
        // six-request ceiling. This makes a single attempt, retries only transient
        // transport / 5xx / 429 failures, and only while one shared budget remains.
        let netStart = Date()
        // Q425: the budget is chosen by WHAT IS ON SCREEN, not by the request.
        // Empty screen → the short budget, because the user is watching a spinner
        // and is owed an honest error quickly. Seeded screen → the long budget,
        // because the revalidate is silent and giving up early only means keeping
        // staler content. See `seededRetryBudget` for the production measurement.
        let deadline = Date().addingTimeInterval(
            seededFromCache ? seededRetryBudget : retryBudget)
        // Whether the ONE guaranteed initial attempt has been admitted yet
        // (L2-208 Item 2 / C67 P1). The first attempt always runs (bounded by the
        // budget); once admitted, any later loop that finds the budget exhausted
        // throws `DeadlineExceededError` from `fetchWithinDeadline` instead of
        // starting a new unbounded request.
        var admittedFirstAttempt = false
        var lastRateLimitCooldown: TimeInterval = 0
        while true {
            do {
                // One REAL cancellable deadline for the whole initial load (L2-206
                // Item 2). The bare `fetchDiscoverFeed` is only bounded by
                // URLSession's 30/60s timeouts, so a suspended request would hang
                // far past the nominal budget. Racing it against the remaining
                // budget cancels a stuck request AT the budget — and because each
                // attempt is bounded by the time LEFT (not a fresh per-attempt
                // timeout), a slow request that burns the budget yields no retry.
                let fetch = try await fetchWithinDeadline(
                    deadline: deadline, isFirstAttempt: !admittedFirstAttempt)
                admittedFirstAttempt = true
                // A newer load() superseded this one mid-flight (refresh / account
                // switch) — drop this response rather than overwrite (C42, races).
                guard generation == loadGeneration else { return .superseded }

                // Principal publication gate (L2-210 Item 1 / C72): never publish an
                // anonymous network response over a signed-in user's optimistic
                // cache. The returning-user race fires a tokenless revalidation
                // before auth restore installs the provider; its anonymous response
                // must not paint over the personalized cache seed. When the expected
                // namespace is signed-in but this response came back anonymous,
                // discard it and retry within the SAME bounded budget — by the next
                // attempt the provider is installed (authenticated → publishes) or
                // restore has resolved to anonymous (expected namespace anon →
                // publishes). Mirrors `shouldPersistFeed` so the screen and disk
                // admit under identical principal rules.
                // Resolve the CURRENT opaque principal immediately before publication
                // (L2-212 Item 1 / C76) so the gate binds to the EXACT dispatch
                // identity, not a signed-in Boolean parity that would let one
                // authenticated account's response paint over another's.
                let currentIdentity = await client.currentFeedPrincipal()
                guard generation == loadGeneration else { return .superseded }
                if !Self.shouldPublishFeed(
                    identityAtFetch: fetch.identityAtFetch,
                    expectedSignedIn: fetch.expectedSignedIn,
                    wasAuthenticated: fetch.wasAuthenticated,
                    currentIdentity: currentIdentity
                ) {
                    telemetry?(DiscoverFeedTelemetry(
                        outcome: .principalDiscarded,
                        networkMs: Self.elapsedMs(since: netStart),
                        itemCount: fetch.response.items.count))
                    let remaining = deadline.timeIntervalSinceNow
                    // Budget spent — settle to the optimistic cache (or honest
                    // error) rather than start a new unbounded request.
                    guard remaining > 0 else { break }
                    try? await Task.sleep(for: .seconds(min(retryBackoff, remaining)))
                    guard generation == loadGeneration else { return .superseded }
                    continue
                }

                let response = fetch.response

                // L2-238: a typed-UNAVAILABLE response is not an empty feed. The
                // backend returns `items: []` / `has_more: false` with
                // `cache.status = "unavailable"` when a singleflight waiter runs
                // out of budget with no last-good to serve — it knows nothing.
                // Publishing it here blanked whatever the cache seed had already
                // painted, closed pagination, cleared the staleness flags and
                // reported `.revalidateSuccess`, so the reader saw a confident
                // "all caught up" built out of no data at all (C129's
                // UNAVAILABLE_MASQUERADES_AS_EMPTY + CLIENT_DROPS_UNAVAILABLE_STATE).
                //
                // Route it to the SAME honest terminals a failed revalidation
                // already uses — last-good kept behind the "couldn't refresh"
                // banner, or the retryable error screen when there is nothing to
                // keep. No new copy, no new state. `hasMore` and `nextOffset` are
                // deliberately left untouched: an unavailable page cannot speak
                // to pagination in either direction.
                //
                // The same guard covers a DEGRADED build that decoded to nothing
                // (C129's DEGRADED_REPLACED_LAST_GOOD): the backend already
                // refuses to publish those as shared truth, so an empty one must
                // not blank the generation on screen either. A genuinely empty,
                // genuinely COMPLETE page still applies — that is real exhaustion.
                //
                // #5105: and, with the opening-edition option on, a page that
                // states a seated boundary it cannot back (malformed, out of
                // range, or with no edition to bind it) is refused the same way.
                // The server only sends the field when seating is on, so
                // flattening it into the legacy single list would paint a deck
                // whose sections we know we cannot draw.
                if !response.mayReplaceRendered(hasRenderedItems: !items.isEmpty)
                    || Self.seatedBoundary(response, enabled: openingEditionEnabled) == .refused {
                    loading = false
                    if items.isEmpty {
                        error = "Couldn't load feed"
                        telemetry?(DiscoverFeedTelemetry(
                            outcome: .revalidateFailedNoCache,
                            networkMs: Self.elapsedMs(since: netStart), itemCount: 0))
                        if !isRecoveryAttempt {
                            scheduleColdStartRecovery(after: generation)
                        }
                    } else {
                        refreshFailedShowingCache = true
                        error = "Showing recent markets — couldn't refresh"
                        updateLivePriceRefreshRunning()
                        telemetry?(DiscoverFeedTelemetry(
                            outcome: .revalidateFailedKeptCache,
                            networkMs: Self.elapsedMs(since: netStart),
                            itemCount: items.count,
                            cacheAgeSeconds: lastGoodStoredAt.map { Date().timeIntervalSince($0) }))
                    }
                    return .failed
                }

                // #7074: the rig's controlled changed response, and NOTHING in a
                // shipping build. `rigDrop` is a compile-time `nil` in Release —
                // not a flag that happens to be off — so `rigStagedRefresh` is a
                // pass-through the optimiser can see through and a TestFlight
                // reader cannot reach by passing the argument. Placed here, at the
                // one point where the decoded payload becomes the thing we render,
                // so the gesture, the network, the reconcile decision and the
                // screen downstream of it are all the real ones.
                #if DEBUG
                let rigDrop = rigChangedRefreshDropOverride ?? LaunchRig.changedRefreshDrop()
                #else
                let rigDrop: Int? = nil
                #endif
                // The witness is a completed NETWORK publication, never
                // `!items.isEmpty`. A warm container's cache seed paints before
                // this line has ever run, so the paint read staged the FIRST
                // network load and the journey compared two staged lists —
                // see `hasPublishedNetworkFeed`.
                let staged = Self.rigStagedRefresh(
                    items: Self.renderable(response.items),
                    edition: response.edition,
                    hasPublishedNetworkFeed: hasPublishedNetworkFeed,
                    drop: rigDrop
                )
                let renderable = staged.items
                // L2-215 Item 1 (#1486): count the empty predictive envelopes this
                // page dropped, identity-free, on the network path only.
                reportSuppressedEnvelopes(response.items)
                let mergeStart = Date()
                // #5105: the cursor, order and membership reset together at this
                // terminal, so the accepted seated edition and its section record
                // are decided here too — before the repaint, whose spacing pass
                // must run inside each section rather than across the boundary.
                let seating = Self.acceptedSeating(
                    response, paintedEdition: staged.edition, enabled: openingEditionEnabled)
                let allowReorder = (mayReorder && !isRecoveryAttempt) || items.isEmpty
                let hadAcceptedSeatedEdition = acceptedSeatedEdition != nil
                if allowReorder {
                    acceptedSeatedEdition = seating?.edition
                    acceptedSeatedStart = seating?.start
                    if let seating { acceptedSeatedLimit = seating.limit }
                    seatedSections = seating?.sections ?? [:]
                } else if hadAcceptedSeatedEdition {
                    // #11984 Path 2 (`replaceRetiredEdition`): keep painted cards'
                    // sections in place so no painted card crosses the heading,
                    // adopt the replacement edition token/cursor for subsequent
                    // pages, and assign newly appended cards `.continuation` once
                    // continuation has already begun.
                    acceptedSeatedEdition = seating?.edition
                    acceptedSeatedStart = seating?.start
                    if let seating {
                        acceptedSeatedLimit = seating.limit
                        let continuationBegun = seatedSections.values.contains(.continuation)
                        for (k, v) in seating.sections where seatedSections[k] == nil {
                            seatedSections[k] = continuationBegun ? .continuation : v
                        }
                    } else {
                        seatedSections = [:]
                    }
                }
                awaitingEditionReplacement = false
                let decisionPaintedEdition = paintedOrderMatchesEdition ? paintedEdition : nil
                // #4110 / #11984: THE FIX. This used to be an unconditional
                // `items = Self.interleave(renderable)`, which re-derived the
                // whole order from a different input than the boot seed had — so
                // a card the reader was mid-way through could move or vanish the
                // moment the network answered. Now the server's own edition token
                // and `mayReorder` decide whether a reorder is legal at all.
                let absentMarketIDs: [Int]
                switch DiscoverFeedReconcile.decision(
                    paintedCount: items.count,
                    mayReorder: allowReorder,
                    paintedEdition: decisionPaintedEdition,
                    incomingEdition: staged.edition
                ) {
                case .repaint:
                    items = DiscoverPriceRefresh.retainingPrices(Self.interleave(renderable, within: seatedSections), accepted: &acceptedPriceCards, fences: &priceFences)
                    absentMarketIDs = []
                    absentSeatedItemIds.removeAll()
                    absentWithheldMarketIDs.removeAll()
                    absentRetryMarketIDs.removeAll()
                    deferredAbsentMarketIDs.removeAll()
                    absentVerificationTask?.cancel(); absentVerificationTask = nil
                case .reconcile:
                    let absentList = !allowReorder
                        ? DiscoverPriceRefresh.absentPaintedFuturesIDs(painted: items, incoming: renderable)
                        : []
                    let merged = DiscoverFeedReconcile.merge(
                        painted: items, incoming: renderable, preservePainted: !allowReorder, key: Self.itemKey)
                    items = DiscoverPriceRefresh.retainingPrices(merged, accepted: &acceptedPriceCards, fences: &priceFences)
                    if !absentList.isEmpty {
                        let absentSet = Set(absentList)
                        for topItem in items {
                            let leaves = DiscoverPriceRefresh.leaves([topItem])
                            if leaves.contains(where: { leaf in leaf.futures.map { absentSet.contains($0.id) } ?? false }) {
                                absentSeatedItemIds.insert(Self.itemKey(topItem))
                            }
                        }
                        for mid in absentList {
                            absentSeatedItemIds.insert("futures-\(mid)")
                        }
                        let orderedLeaves = DiscoverPriceRefresh.leaves(items)
                        let visibleKeySet = Set(visiblePriceLeaves.map(\.id))
                        let lastVisibleIndex = orderedLeaves.indices.last { visibleKeySet.contains(orderedLeaves[$0].id) }
                        let immediateCutoff = min(orderedLeaves.count, (lastVisibleIndex ?? -1) + 51)
                        var immediate: [Int] = []
                        var deferred = Set<Int>()
                        var seenImmediate = Set<Int>()
                        for (idx, leaf) in orderedLeaves.enumerated() {
                            guard let mid = leaf.futures?.id, absentSet.contains(mid) else { continue }
                            if idx < immediateCutoff {
                                if seenImmediate.insert(mid).inserted {
                                    immediate.append(mid)
                                    deferred.remove(mid)
                                }
                            } else if !seenImmediate.contains(mid) {
                                deferred.insert(mid)
                            }
                        }
                        absentMarketIDs = immediate
                        deferredAbsentMarketIDs.formUnion(deferred)
                        deferredAbsentMarketIDs.subtract(immediate)
                        absentRetryMarketIDs.subtract(absentSet)
                    } else {
                        absentMarketIDs = []
                    }
                }
                if !allowReorder, hadAcceptedSeatedEdition, seating != nil {
                    let continuationBegun = seatedSections.values.contains(.continuation)
                    for item in items {
                        let k = Self.itemKey(item)
                        if seatedSections[k] == nil {
                            seatedSections[k] = continuationBegun ? .continuation : .opening
                        }
                    }
                }
                if allowReorder {
                    paintedOrderMatchesEdition = staged.edition != nil
                } else if !paintedOrderMatchesEdition || paintedEdition != staged.edition || staged.edition == nil {
                    paintedOrderMatchesEdition = false
                }
                paintedEdition = staged.edition
                // First paint provenance: only stamp network when the cache seed
                // did NOT already produce first paint this load — a background
                // revalidation behind a served cache must not relabel the render
                // that already happened from cache (C67 P2).
                if firstDataFromCache == nil { firstDataFromCache = false }
                // Freeze the render-generation token from the network (L2-210 Item
                // 2; L2-212 Item 2 / C76), but only if the cache seed did not already
                // freeze it — the generation that FIRST rendered owns the token. The
                // canonical token {generation, started_at, provenance, item_count}
                // anchors started_at to this load's frozen start.
                if firstRenderGeneration == nil {
                    firstRenderGeneration = DiscoverRenderGeneration(
                        generation: generation, startedAt: loadStart,
                        provenance: "network", itemCount: items.count)
                }
                let mergeMs = Self.elapsedMs(since: mergeStart)
                hasMore = response.hasMore
                hiddenSportsNotice = response.hiddenSportsNotice
                // Advance by the SERVER page boundary (offset + limit), not the
                // decoded item count — the tolerant decoder drops malformed rows,
                // so initial and incremental loads must share one contract (C29).
                nextOffset = Self.pageBoundary(response, from: 0)

                // Fresh server content replaces last-good without blanking or a
                // local reorder — the server order is preserved as decoded (#1465).
                error = nil
                loading = false
                isShowingCachedContent = false
                refreshFailedShowingCache = false
                lastPriceRefreshFailed = false
                lastGoodStoredAt = nil
                updateLivePriceRefreshRunning()
                // #7074: the rig's witness, set at the ONE terminal that published
                // a list the server actually sent. Every other exit from this
                // function leaves it alone — a cache seed, a kept-last-good banner
                // and a cancellation have all painted or preserved something, and
                // none of them is a payload the experiment can measure against.
                hasPublishedNetworkFeed = true
                // Written HERE, after the flag, so a non-zero value proves both
                // halves of "armed": payload A exists, and the launch argument
                // reached the call site. See `rigChangedRefreshDropArmed`.
                rigChangedRefreshDropArmed = rigDrop ?? 0
                telemetry?(DiscoverFeedTelemetry(
                    outcome: .revalidateSuccess,
                    networkMs: Self.elapsedMs(since: netStart), itemCount: items.count,
                    mergeMs: mergeMs,
                    dataReadyMs: seededFromCache ? nil : Self.elapsedMs(since: loadStart)))
                if !absentMarketIDs.isEmpty {
                    let targetIDs = absentMarketIDs
                    absentVerificationTask?.cancel()
                    absentVerificationTask = Task { @MainActor [weak self] in
                        await self?.verifyAbsentPaintedMarkets(targetIDs, generation: generation)
                    }
                }
                return .published
            } catch let cancel where Self.isCancellation(cancel) {
                // Raw OR wrapped cancellation (task teardown, superseded generation,
                // or the deadline race cancelling the loser): abandon quietly — keep
                // prior content, no error banner, no failure telemetry (L2-214 Item 2).
                //
                // #7170: quiet to the SCREEN, never quiet to the CALLER. This is the
                // one non-generation terminal that leaves `error` untouched, so
                // under the old `error == nil` read it was indistinguishable from
                // the success five lines above.
                //
                // #7074: only the CURRENT generation may end the load. A cancelled
                // older load whose transport terminal lands after a newer cold load
                // started would otherwise clear THAT load's `loading` while its
                // request is still out — no spinner, no error, no cards.
                guard generation == loadGeneration else { return .superseded }
                loading = false
                return .cancelled
            } catch {
                // The attempt ran (and failed) — it counts as admitted, so any
                // further loop is a retry that must respect the exhausted-budget
                // throw rather than start a new unbounded request (L2-208 Item 2).
                admittedFirstAttempt = true
                // A newer load() owns the feed — stop silently, let it drive state.
                guard generation == loadGeneration else { return .superseded }
                print("DiscoverView load error: \(error)")
                // Only transient transport / 5xx / 429 self-heal; decode and
                // non-retryable 4xx cannot, so never spend a retry on them. And a
                // retry happens only while the ONE shared budget still has time —
                // a request that itself burned the budget yields no further attempt.
                let remaining = deadline.timeIntervalSinceNow
                guard Self.isRetryable(error), remaining > 0 else { break }
                let waitSeconds: TimeInterval
                if let rateLimitSeconds = FuturesPriceReadCooldown.seconds(for: error) {
                    lastRateLimitCooldown = max(lastRateLimitCooldown, rateLimitSeconds)
                    guard rateLimitSeconds <= remaining else { break }
                    waitSeconds = rateLimitSeconds
                } else {
                    waitSeconds = min(retryBackoff, remaining)
                }
                try? await Task.sleep(for: .seconds(waitSeconds))
                guard generation == loadGeneration else { return .superseded }
            }
        }

        // All network attempts failed. Never blank last-good content — keep it and
        // tell the truth that the refresh failed (#1465). With nothing cached, fall
        // to the honest error state exactly as before.
        guard generation == loadGeneration else { return .superseded }
        loading = false
        if !items.isEmpty {
            refreshFailedShowingCache = true
            error = "Showing recent markets — couldn't refresh"
            updateLivePriceRefreshRunning()
            telemetry?(DiscoverFeedTelemetry(
                outcome: .revalidateFailedKeptCache,
                networkMs: Self.elapsedMs(since: netStart), itemCount: items.count,
                cacheAgeSeconds: lastGoodStoredAt.map { Date().timeIntervalSince($0) }))
        } else {
            error = "Couldn't load feed"
            updateLivePriceRefreshRunning()
            telemetry?(DiscoverFeedTelemetry(
                outcome: .revalidateFailedNoCache,
                networkMs: Self.elapsedMs(since: netStart), itemCount: 0))
            // The honest error is drawn — and it is no longer the end of the road
            // (#3180). Keep trying quietly behind it, honoring any server Retry-After.
            if !isRecoveryAttempt {
                scheduleColdStartRecovery(after: generation, minimumFirstDelay: lastRateLimitCooldown)
            }
        }
        // Both branches above set `error` and neither published, so this terminal
        // is honest in the reader's direction already — it is the caller-facing
        // half that #7170 was missing.
        return .failed
    }

    /// Keep trying, quietly, after the initial load has already settled to the honest
    /// error with an empty screen (#3180).
    ///
    /// The contract, which the guard tests pin:
    ///   • it runs ONLY with nothing on screen — a kept last-good cache already has its
    ///     own honest "couldn't refresh" banner and must never be reloaded from under
    ///     the reader;
    ///   • it is bounded by `autoRecoveryDelays` and stops the moment cards land;
    ///   • it defers to any newer load: a pull-to-refresh, a Retry tap or an identity
    ///     rebind cancels it, and a load it did not itself start ends it;
    ///   • at most one ladder exists at a time.
    @MainActor
    private func scheduleColdStartRecovery(after generation: Int, minimumFirstDelay: TimeInterval = 0) {
        guard !autoRecoveryDelays.isEmpty else { return }
        // Only the empty-screen terminal recovers. Anything on screen — including a
        // last-good seed behind the "showing recent" banner — is the reader's content.
        guard items.isEmpty else { return }
        // A newer load already claimed the feed while this one was settling; it will
        // schedule its own ladder if it needs one.
        guard generation == loadGeneration else { return }

        recoveryTask?.cancel()
        isRecovering = true
        let delays = autoRecoveryDelays
        recoveryTask = Task { @MainActor [weak self] in
            // The generation this ladder is allowed to speak for. Advances to each
            // recovery load's own generation so the next rung can still tell "my
            // attempt" from "somebody else's load".
            var owned = generation
            for (idx, delay) in delays.enumerated() {
                let effectiveDelay = idx == 0 ? max(delay, minimumFirstDelay) : delay
                try? await Task.sleep(for: .seconds(effectiveDelay))
                guard !Task.isCancelled, let self else { return }
                // Superseded while we waited — the newer load owns the screen.
                guard owned == self.loadGeneration else { break }
                // Cards arrived some other way; there is nothing left to recover.
                guard self.items.isEmpty else { break }

                // `load()` claims the next generation as its first act, so the load we
                // are about to start is ours iff the counter lands exactly one past
                // where it was. Anything else means a caller-initiated load overtook
                // us mid-flight and now owns the feed.
                let before = self.loadGeneration
                await self.load(isRecoveryAttempt: true, mayReorder: false)
                guard !Task.isCancelled else { return }
                guard self.loadGeneration == before &+ 1 else { break }
                owned = self.loadGeneration
                // Healed — the feed is on screen.
                if !self.items.isEmpty { break }
            }
            guard let self, !Task.isCancelled else { return }
            self.isRecovering = false
            self.recoveryTask = nil
        }
    }

    /// Stop the recovery ladder and clear its "still trying" state (#3180).
    @MainActor
    private func cancelColdStartRecovery() {
        recoveryTask?.cancel()
        recoveryTask = nil
        isRecovering = false
    }

    /// Whether a fetched network response may be PUBLISHED to the on-screen feed
    /// (L2-210 Item 1 / C72; L2-212 Item 1 / C76). Mirrors `APIClient.shouldPersistFeed`
    /// EXACTLY so the screen and the disk admit under identical terms — publication and
    /// persistence bind to the same opaque dispatch identity, not a signed-in Boolean:
    ///   • the dispatch identity must be UNCHANGED since the request left
    ///     (`identityAtFetch == currentIdentity`), so a mid-flight login/logout/account
    ///     switch — including a switch between two AUTHENTICATED accounts (the
    ///     `boolean_only_a_to_b_publish` counterexample) — never paints one identity's
    ///     feed under another;
    ///   • a signed-in namespace admits only an authenticated response, an anonymous
    ///     namespace only an unauthenticated one (`expectedSignedIn == wasAuthenticated`).
    /// The returning-user race — an anonymous response arriving while the expected
    /// namespace is still `user:<id>` — therefore resolves to "do not publish", so the
    /// anonymous feed never paints over the personalized cache seed.
    static func shouldPublishFeed(
        identityAtFetch: String,
        expectedSignedIn: Bool,
        wasAuthenticated: Bool,
        currentIdentity: String
    ) -> Bool {
        guard identityAtFetch == currentIdentity else { return false }
        return expectedSignedIn == wasAuthenticated
    }

    /// Whether the optimistic last-good cache seed may be admitted for the current
    /// persisted identity before auth restore resolves (L2-212 Item 1 / C76). An
    /// anonymous namespace always admits its own last-good; a signed-in namespace
    /// admits its personalized last-good ONLY when a credential is eligible for
    /// restore — the valid returning user paints immediately with no added delay,
    /// while the divergent no-token state (signed-in namespace, no restorable
    /// credential) does not seed, so the cleanup that resolves the namespace to
    /// anonymous is serialized before any signed-in cache is painted.
    static func shouldSeedOptimisticCache(
        signedInNamespace: Bool,
        credentialEligibleForRestore: Bool
    ) -> Bool {
        signedInNamespace ? credentialEligibleForRestore : true
    }

    /// Whether a pagination response fetched under `capturedGeneration` may still
    /// mutate feed state, given the CURRENT load generation (C78 Item 1). The load
    /// generation is captured before pagination's first await and re-checked after
    /// every await: a logout, login, account switch, pull-refresh, or superseding
    /// load bumps `loadGeneration` (see `load()`/`rebindForIdentityChange()`), so a
    /// response that returns after such a transition belongs to a DEAD generation
    /// and must be dropped before it appends items, advances the offset, flips
    /// `hasMore`/`error`, or emits analytics — otherwise a prior identity's page
    /// would paint into, and advance the paging cursor of, the new identity (the
    /// `reject_stale_append_and_offset` counterexample). A same-generation response
    /// (`captured == current`) applies normally.
    static func shouldApplyPaginationResult(
        capturedGeneration: Int,
        currentGeneration: Int
    ) -> Bool {
        capturedGeneration == currentGeneration
    }

    /// Whether a failed fetch should be retried (L2-201 / #1472). Only transient
    /// transport failures, 5xx, and 429 can self-heal; decoding/schema failures,
    /// non-retryable 4xx, invalid URLs, and cancellation cannot, so retrying them
    /// only multiplies work (C42 P3). Handles both `APIError` (production) and the
    /// raw `URLError`/`CancellationError` deterministic fakes throw in tests.
    /// True for every cancellation form — a raw `CancellationError`, a
    /// `URLError.cancelled`, or a cancellation WRAPPED as `APIError.networkError`
    /// (feed requests wrap URLSession errors, so a torn-down `.task`/`.refreshable`
    /// or a superseded deadline race surfaces cancellation wrapped, bypassing the
    /// raw checks). Cancellation is not a failure: callers route it to a quiet exit
    /// — no error banner, no failure telemetry — never the error path (L2-214 Item 2).
    static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        if let url = error as? URLError { return url.code == .cancelled }
        if let api = error as? APIError { return api.isCancellation }
        return false
    }

    static func isRetryable(_ error: Error) -> Bool {
        if error is CancellationError { return false }
        if let api = error as? APIError {
            switch api {
            case .networkError:
                return !api.isCancellation
            case .httpError(let code, _):
                return code == 429 || (500...599).contains(code)
            case .decodingError, .invalidURL:
                return false
            }
        }
        if let url = error as? URLError {
            return url.code != .cancelled
        }
        if error is DeadlineExceededError { return false }
        return false
    }

    /// Thrown when the total initial-load budget elapses before a response
    /// arrives (L2-206 Item 2). Non-retryable: the deadline is the whole-load
    /// budget, so once it fires there is no time left to retry.
    struct DeadlineExceededError: Error {}

    /// Run one bounded fetch of the offset-0 first page, cancelled at `deadline`
    /// (L2-206 Item 2). The bare fetch is only bounded by URLSession's 30/60s
    /// timeouts; racing it against the remaining budget makes the six-second
    /// deadline REAL — a suspended request is cancelled at the budget instead of
    /// hanging, and because the sleep uses the time LEFT (not a fresh per-attempt
    /// timeout) the total load can never exceed the budget across retries.
    private func fetchWithinDeadline(deadline: Date, isFirstAttempt: Bool) async throws -> DiscoverFeedFetchResult {
        let remaining = deadline.timeIntervalSinceNow
        let client = self.client
        guard remaining > 0 else {
            // Budget already spent. A RETRY reaching here must NEVER start a new
            // request — a bare `fetchDiscoverFeed` is bounded only by URLSession's
            // 30/60s timeouts, so admitting one after the deadline recreates exactly
            // the unbounded hang the total budget exists to prevent (C67 P1 /
            // L2-208 Item 2). Throw the non-retryable deadline error instead and let
            // the loop settle to last-good/error.
            //
            // Only the very FIRST attempt is admitted with a non-positive budget,
            // and solely for a degenerate/zero CONFIGURED budget that production
            // never uses (prod budget is 6s) — so the feed still makes one attempt
            // rather than refusing to load at all. It cannot multiply into many
            // requests because the loop only re-enters here on a retry, which now
            // throws.
            guard isFirstAttempt else { throw DeadlineExceededError() }
            return try await client.fetchDiscoverFeedResolvingPrincipal(
                limit: Self.firstPageLimit, offset: 0, eventPct: 0.15, cacheTTL: nil)
        }
        return try await withThrowingTaskGroup(of: DiscoverFeedFetchResult.self) { group in
            group.addTask {
                try await client.fetchDiscoverFeedResolvingPrincipal(
                    limit: Self.firstPageLimit, offset: 0, eventPct: 0.15, cacheTTL: nil)
            }
            group.addTask {
                try await Task.sleep(for: .seconds(remaining))
                throw DeadlineExceededError()
            }
            // Cancel the loser on exit: when the deadline wins, cancelAll() cancels
            // the stuck fetch (its URLSession task is cancelled); when the fetch
            // wins, it cancels the pending sleep.
            defer { group.cancelAll() }
            guard let first = try await group.next() else { throw DeadlineExceededError() }
            return first
        }
    }

    /// Rebind the feed to a NEW auth identity (login, logout, account switch, or a
    /// failed restore that drops back to anonymous) — L2-206 Item 1. The caller
    /// (DiscoverView) has already rebound `APIClient`'s cache namespace; this
    /// clears the prior identity's in-memory cards and resets load state BEFORE
    /// reloading, so another account's items are never presented under the new
    /// identity. `load()` then claims a fresh generation (superseding any in-flight
    /// load — its late response is discarded, never overwriting the new identity)
    /// and seeds the new identity's own last-good cache.
    @MainActor
    func didEnterBackground() {
        if backgroundedAt == nil {
            backgroundedAt = now()
        }
    }

    /// Call 314 Part 1: returning to foreground after more than 30 minutes away
    /// reloads Discover as if opened (fresh feed replaces the deck); under 30
    /// minutes, #11984 holds the painted deck.
    @MainActor
    @discardableResult
    func didBecomeActive() async -> Bool {
        let departedAt = backgroundedAt
        backgroundedAt = nil
        guard let departedAt else { return false }
        let awaySeconds = now().timeIntervalSince(departedAt)
        guard awaySeconds > CachedDiscoverFeed.maxLaunchFreshnessSeconds else { return false }
        _ = await resetDeckAndLoad(clearVisiblePriceCards: false, allowCacheSeed: false)
        return true
    }

    /// #14346: the reader changed how much of a sport they want, and the account has it.
    /// Only a load that may reorder drops painted cards, so this asks for one: a sport just
    /// hidden is gone when the reader comes back, and one no longer hidden fills an empty
    /// deck again. An unopened deck loads fresh anyway.
    @MainActor
    func reloadForSavedInterests14346() async {
        guard !items.isEmpty || hiddenSportsNotice != nil else { return }
        await load()
    }

    @MainActor
    func rebindForIdentityChange() async {
        _ = await resetDeckAndLoad(clearVisiblePriceCards: true, allowCacheSeed: true)
    }

    @MainActor
    private func resetDeckAndLoad(
        clearVisiblePriceCards: Bool,
        allowCacheSeed: Bool
    ) async -> DiscoverLoadOutcome {
        let resumePrices = priceDeliveryActive
        setPriceDeliveryActive(false)
        acceptedPriceCards = [:]; priceEpochs = [:]; priceFences = [:]
        if clearVisiblePriceCards {
            visiblePriceCards = [:]
        }
        absentVerificationTask?.cancel(); absentVerificationTask = nil
        absentSeatedItemIds = []; absentWithheldMarketIDs = []
        absentRetryMarketIDs = []; deferredAbsentMarketIDs = []
        items = []
        // #4110: the painted edition belongs to the list being cleared. Leaving
        // it set would let the next response compare against
        // the previous deck's ordering.
        paintedEdition = nil
        paintedOrderMatchesEdition = true
        acceptedSeatedEdition = nil
        acceptedSeatedStart = nil
        acceptedSeatedLimit = 50
        seatedSections = [:]
        awaitingEditionReplacement = false
        nextOffset = 0
        hasMore = true
        hiddenSportsNotice = nil
        isShowingCachedContent = false
        refreshFailedShowingCache = false
        lastPriceRefreshFailed = false
        lastGoodStoredAt = nil
        hasPublishedNetworkFeed = false
        error = nil
        loading = true
        updateLivePriceRefreshRunning()
        let outcome = await load(mayReorder: true, allowCacheSeed: allowCacheSeed)
        if resumePrices { setPriceDeliveryActive(true) }
        return outcome
    }

    /// Cards the feed can actually render, admitted through ONE shared
    /// predicate (L2-201 / #1472 — C42 P1). Previously this dropped `bundle`
    /// cards even though `DiscoverView` has a full comparison-bundle render path,
    /// so feed-driven bundles were silently discarded from the initial page AND
    /// dragged the renderable count below the old fallback threshold. A bundle is
    /// admitted only when it carries at least one renderable child; an empty /
    /// all-ineligible bundle contributes no card (matching DiscoverView's bundle
    /// sanitization) and must not seed a first card or inflate the page.
    private static func renderable(_ items: [FeedItem]) -> [FeedItem] {
        items.filter(isRenderable)
    }

    static func isRenderable(_ item: FeedItem) -> Bool {
        suppressionReason(item) == nil
    }

    /// #7074 — the payload the RIG asked us to pretend the server sent, so a
    /// journey with a real finger can perform a **controlled** changed-response
    /// experiment. See `LaunchRig.changedRefreshKey` for why the arm needs one
    /// and why its only call site is `#if DEBUG`.
    ///
    /// Generic over the element, and taking `drop` as an argument rather than
    /// reading `LaunchRig` itself, so the whole rule is decidable in a unit test
    /// without a `FeedItem` graph, a `UserDefaults` suite or a build
    /// configuration. The call site supplies `nil` in Release.
    ///
    /// Three refusals, and each is a state the journey must not be able to
    /// mistake for its own success:
    ///
    /// - **no drop asked for** ⇒ unchanged. This is every reader, and it is the
    ///   assertion that makes the affordance an affordance rather than a defect.
    /// - **nothing PUBLISHED yet** ⇒ unchanged. The first network publication is
    ///   payload A, the thing the change will be measured *against*. Shortening it
    ///   too would leave the journey comparing two shortened lists and calling the
    ///   difference between them evidence.
    ///   🪤 The witness is a publication and not a PAINT, and the distinction is
    ///   not pedantry — it is the defect native/247 repaired. A warm container's
    ///   last-good cache seed paints, so `!items.isEmpty` was already true when the
    ///   first network response arrived; both sides of the experiment were staged
    ///   and the journey reported `SERVED 20 → 20`, i.e. *the feed did not change*,
    ///   about a refresh that published perfectly well.
    /// - **the drop would empty the feed** ⇒ keep one card. An empty payload is
    ///   not a smaller payload: it is `mayReplaceRendered`'s refusal terminal and
    ///   Discover's empty state, so the rig would manufacture a different defect
    ///   and the journey would photograph that instead.
    ///
    /// The edition is restamped because withholding cards changes ordered
    /// MEMBERSHIP, and `DiscoverFeedReconcile` is entitled to assume the server's
    /// token moves when membership does. Handing back the original token would
    /// assert the opposite of what the rig just did — the list would reconcile in
    /// place as "same cards, same order", which is the branch a changed response
    /// does NOT take. Restamping keeps the rig honest with the contract instead
    /// of quietly testing the wrong branch.
    static func rigStagedRefresh<Item>(
        items: [Item], edition: String?, hasPublishedNetworkFeed: Bool, drop: Int?
    ) -> (items: [Item], edition: String?) {
        guard let drop, drop > 0, hasPublishedNetworkFeed, !items.isEmpty else {
            return (items, edition)
        }
        let withheld = Swift.min(drop, items.count - 1)
        guard withheld > 0 else { return (items, edition) }
        return (Array(items.dropFirst(withheld)), "\(edition ?? "none")+rig-withheld-\(withheld)")
    }

    /// L2-215 Item 1 (#1486) — fail-closed empty-envelope classifier. Returns an
    /// identity-free machine reason when a card is an empty predictive envelope
    /// (a bare colored tile + title + Like/Share, nothing to predict), or `nil`
    /// when it carries a renderable outcome/probability OR an authoritative result.
    /// Mirrors the web `feedItemSuppressionReason` rules so both surfaces admit the
    /// same cards:
    ///  - `event`: always renderable — a real matchup + status/score, never a bare tile.
    ///  - `futures`: needs ≥1 outcome row OR a settled status; else `empty_futures`.
    ///  - `tournament`: needs ≥1 golfer OR a settled marquee result (`marquee_whathit`);
    ///    else `empty_tournament`.
    ///  - `concept`: a probability-free hub card, renderable ONLY with an authoritative
    ///    result (WHAT-HIT + a winner/summary); else `empty_concept` (the TdF / Belgian
    ///    GP class). Previously a live/upcoming concept was admitted (L2-166) — #1486
    ///    fails it closed until it can render a real outcome.
    ///  - `bundle`: needs ≥1 renderable member; else `empty_bundle`.
    ///  - unknown shape → `unknown_type`.
    static func suppressionReason(_ item: FeedItem, depth: Int = 0) -> String? {
        if item.type == "collection" {
            return DiscoverCollectionFeed.entry(for: item.collection) == nil ? "invalid_collection" : nil
        }
        if item.event != nil { return nil }
        if let futures = item.futures {
            if let outcomes = futures.topOutcomes, !outcomes.isEmpty { return nil }
            if futuresIsSettled(futures) { return nil }
            return "empty_futures"
        }
        if let tournament = item.tournament {
            // Renderable on its golfer field OR — L2-224 — on an authoritative
            // settled result. The previous comment here asserted "the native
            // tournament payload carries no whathit/result field"; it does (the
            // backend sends `marquee_whathit` on every tournament card), the MODEL
            // just dropped it. Now that it decodes, this matches web exactly
            // (`feedItemSuppressionReason`, discover/utils.ts): golfers OR whathit.
            if let golfers = tournament.golfers, !golfers.isEmpty { return nil }
            // #1935: the WHAT-HIT arm no longer admits a card that cannot render
            // its own result. `DiscoverTournamentCard`'s champion hero is
            // `if let leader = golfers.first` — with an empty field there is no
            // champion branch and no probability branch, so the card is a
            // gradient, a title and a FINAL badge. Since the arm above already
            // admits every tournament WITH golfers, this arm only ever fired for
            // the golferless case, which is precisely the one that renders
            // nothing. It was pure leak.
            //
            // Left as an explicit clause rather than deleted: "settled means
            // settled" says a result-carrying card must survive the gate, and the
            // day a tournament payload can name a champion without a golfer row,
            // this is where that reads.
            return "empty_tournament"
        }
        if let concept = item.concept {
            // #1882: now EXACTLY the tournament rule above — a leader OR a settled
            // result — because the payload finally carries the same thing the
            // tournament payload does.
            //
            // The old rule ("WHAT-HIT only") was the right call for the payload it
            // was written against: #1486 failed live concepts closed because the
            // card had nothing to predict, and an honest-empty is better than a
            // bare tile. That premise is what changed. `_score_event_concepts` now
            // serialises the favourite off the same envelope the champion already
            // came from, so an upcoming F1 GP or UFC card CAN lead with a
            // probability, and suppressing it would now be withholding a real
            // answer rather than declining to invent one.
            //
            // Order matters and is not cosmetic: the settled check is not needed
            // first here (the server never sends both), but the leader check is
            // written second so that if that invariant ever breaks, a settled card
            // still renders its result. Settled means settled.
            // #1935: WHAT-HIT admits the card only when it can NAME the result.
            //
            // This arm used to be `marqueeWhathit == true` alone, and a settled
            // concept whose champion could not be graded reaches the renderer
            // with no winner and no summary — `_resolve_concept_champion`
            // returns nil for an absent or ambiguous crown, by design. The card
            // then prints "Final result — see the recap" under a FINAL badge:
            // a settled card that cannot say what happened, which is the same
            // empty predictive envelope #1486 fails closed, arriving through the
            // one arm that never checked.
            //
            // The probability arm below is NOT a substitute here and must stay
            // second — "settled means settled": a card with a result leads with
            // the result, and a card that is settled but resultless must not
            // fall back to a probability that is now history. It gets suppressed.
            if concept.marqueeWhathit == true {
                let named = (concept.winner ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let summary = (concept.resultSummary ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                return (named.isEmpty && summary.isEmpty) ? "empty_concept" : nil
            }
            if concept.leader != nil { return nil }
            return "empty_concept"
        }
        if let bundle = item.bundle {
            // Recursion backstop — bundles are not expected to nest.
            if depth > 3 { return "empty_bundle" }
            if let paired = bundle.pairedMetricSet, !paired.entries.isEmpty { return nil }
            if bundle.kind == "roundup" {
                return bundle.admitsRoundupCard ? nil : "invalid_roundup"
            }
            let anyRenderable = bundle.items.contains { suppressionReason($0, depth: depth + 1) == nil }
            return anyRenderable ? nil : "empty_bundle"
        }
        return "unknown_type"
    }

    /// L2-225: this used to check terminal STATUS only — one of the four authorities
    /// web's `_futuresIsSettled` consults (`discover/utils.ts`). A futures card that
    /// was settled by `resolved` / `winner` / a past `resolution_date` but still
    /// carried `status='open'` (gotcha #33, the normal Kalshi shape) was therefore
    /// classified `empty_futures` here and dropped, while web admitted it as a
    /// result-carrying card. Both surfaces now read the same shared predicate.
    private static func futuresIsSettled(_ d: FeedFuturesData) -> Bool {
        FeedLifecycle.futuresIsSettled(d)
    }

    /// Emit identity-free suppression telemetry (card type + machine reason + count,
    /// surface `discover`) for the empty predictive envelopes dropped from a fetched
    /// page. Fired only on the network publish path so a served cache seed does not
    /// double-count. Carries no ids, names, sessions, or market text (L2-215 Item 1).
    private func reportSuppressedEnvelopes(_ items: [FeedItem]) {
        var counts: [String: Int] = [:]
        for item in items {
            if let reason = Self.suppressionReason(item) {
                counts["\(item.type):\(reason)", default: 0] += 1
            }
        }
        for (key, count) in counts {
            let parts = key.split(separator: ":", maxSplits: 1).map(String.init)
            guard parts.count == 2 else { continue }
            AnalyticsService.trackFeedEnvelopeSuppressed(
                type: parts[0], reason: parts[1], count: count, surface: "discover")
        }
    }

    private static func elapsedMs(since start: Date) -> Double {
        Date().timeIntervalSince(start) * 1000
    }

    /// Advance pagination toward fresh content, always terminating in one of
    /// three honest states: new cards appended, honest exhaustion (`hasMore =
    /// false`), or a retryable `error`. Never spins on a duplicate-only or
    /// decoded-empty page (C26 P2): the offset advances by the server's page
    /// boundary even when a page yields no new IDs, so the loop can never refetch
    /// the same page forever, and a bounded scan surfaces a retry rather than an
    /// indefinite "Finding fresh markets…" spinner.
    @MainActor
    func loadMoreIfNeeded() async {
        guard hasMore || awaitingEditionReplacement, !loading, !loadingMore else { return }
        loadingMore = true
        defer { loadingMore = false; reconcilePriceSubscriptions() }

        // Capture the active load generation BEFORE the first await (C78 Item 1).
        // Re-checked after every await below so a response that returns after an
        // identity change / refresh / superseding load never mutates the new
        // generation's paging state.
        let generation = loadGeneration

        // #5105: a retired edition's Retry is the replacement page 0, never the
        // old offset of a list that no longer exists.
        if awaitingEditionReplacement {
            await replaceRetiredEdition(generation: generation)
            return
        }
        // Read once: the whole scan belongs to the edition accepted when it began.
        let seatedToken = acceptedSeatedEdition
        let seatedStart = acceptedSeatedStart

        var scans = 0
        while hasMore, scans < Self.maxPageScans {
            scans += 1

            let requestedOffset = nextOffset
            let response: FeedResponse
            do {
                response = try await client.fetchDiscoverFeed(
                    limit: seatedToken == nil ? 200 : acceptedSeatedLimit,
                    offset: requestedOffset,
                    eventPct: 0.15,
                    edition: seatedToken,
                    cacheTTL: nil
                )
            } catch let cancel where Self.isCancellation(cancel) {
                // Raw OR wrapped cancellation — pagination was abandoned; keep
                // content, no "couldn't load more" banner, no failure event (L2-214).
                return
            } catch {
                // A response (or failure) from a superseded generation must not
                // paint an error over the new identity (C78 Item 1) — drop it
                // silently, exactly as a successful stale page is dropped below.
                guard Self.shouldApplyPaginationResult(
                    capturedGeneration: generation, currentGeneration: loadGeneration
                ) else { return }
                // Surface a retryable error instead of swallowing it into a
                // permanent progress state (C26 P2). The view offers a retry
                // control that calls back into loadMoreIfNeeded.
                print("DiscoverView loadMore error: \(error)")
                self.error = "Couldn't load more markets"
                return
            }

            // Drop a response that belongs to a superseded load generation (C78
            // Item 1): an identity change (rebindForIdentityChange → load),
            // pull-refresh, or any superseding load bumped loadGeneration while
            // this page was in flight. Appending, advancing nextOffset, flipping
            // hasMore/error, or emitting analytics here would corrupt the new
            // generation's feed — so return before ANY state mutation.
            guard Self.shouldApplyPaginationResult(
                capturedGeneration: generation, currentGeneration: loadGeneration
            ) else { return }

            // L2-238: an UNAVAILABLE page cannot end the feed. Before this, its
            // `has_more: false` fell through to the exhaustion branch below and
            // permanently closed pagination on a transient no-data terminal —
            // the reader hit "you're all caught up" and could not get past it
            // without relaunching. Surface the SAME retryable error pagination
            // already uses for a failed page, keep every loaded card, and leave
            // `hasMore` / `nextOffset` exactly where they were so a retry
            // resumes at the same boundary. The view's existing Retry control
            // calls straight back into this method.
            if response.isUnavailable {
                self.error = "Couldn't load more markets"
                return
            }

            // #5105: decide expiry BEFORE anything moves. A page that does not
            // continue the accepted edition belongs to a different list: it must
            // not append, must not advance the cursor, and must not be scanned
            // past. The current cards stay; exactly one unpinned page 0 replaces
            // the whole deck (order, membership and cursor together) or, failing
            // that, Retry asks for that page 0 again.
            if let seatedToken, !Self.continuesSeatedEdition(
                response, token: seatedToken, start: seatedStart, requestedOffset: requestedOffset
            ) {
                await replaceRetiredEdition(generation: generation)
                return
            }

            // Advance by the SERVER page boundary FIRST, not the decoded item
            // count. The tolerant FeedResponse decoder silently drops malformed
            // rows (FeedModels), so `items.count` is NOT the number of server
            // slots consumed (C29 P1) — the backend paginates
            // `feed_items[offset : offset + limit]` with
            // `has_more = (offset + limit) < total`, so the next page always
            // begins at `offset + limit`. Advancing by decoded count would
            // overlap the prior server page on a partially-malformed page
            // (burning the scan budget on duplicates) or, on a
            // fully-malformed/decoded-empty page, fail to advance and falsely
            // declare exhaustion while later pages still exist.
            let pageEnd = Self.pageBoundary(response, from: nextOffset)
            let advanced = pageEnd > nextOffset
            nextOffset = pageEnd

            // #1773: apply the SAME fail-closed empty-envelope filter the initial
            // load applies (L2-215 Item 1 / #1486, `renderable` at the cache-seed
            // and network-publish paths). It was missing here, so page 1 was
            // filtered and every page after it was not — a live/upcoming `concept`
            // card is probability-free by construction (its payload carries only
            // `entry_count`/`fight_count`, no outcomes) and was correctly dropped
            // from the first page, then admitted from the second onward. Report
            // #144 is exactly that: scrolled past page 1 into unfiltered territory,
            // six consecutive concept cards, "none of these cards show
            // probabilities". `empty_futures` and `empty_tournament` leaked by the
            // same hole.
            //
            // Filter BEFORE the dedup so an envelope cannot occupy a slot, and
            // note this does not disturb offset advancement: `pageBoundary` above
            // already advances by the SERVER page width, never by decoded or
            // retained item count (C29 P1). A page that is ALL envelopes therefore
            // yields `fresh == []` and falls through to the duplicate-only branch,
            // which keeps scanning on the server's own `has_more` rather than
            // declaring a false exhaustion.
            // #5105: a continuing page's sections are read off the server's raw
            // positions NOW, before the renderable filter and the dedup below
            // compact the page. A card already held keeps the section it was
            // first served in.
            if seatedToken != nil {
                Self.recordSections(response, start: seatedStart, into: &seatedSections)
            }
            let renderable = Self.renderable(response.items)
            // The suppression metric had the same first-page-only blind spot
            // (`reportSuppressedEnvelopes` fired only on initial network publish),
            // which is why this leak was invisible in telemetry. Pagination is a
            // network path too, so count it here as well.
            reportSuppressedEnvelopes(response.items)
            let loadedIds = Set(items.map(Self.itemKey))
            var fresh = renderable.filter { !loadedIds.contains(Self.itemKey($0)) }

            // #4110: page N's token must match the list it is being merged into.
            // If it does not, the edition rolled mid-scroll and these cards belong
            // to a DIFFERENT ordered list, so they cannot be spliced into this one.
            //
            // Routed into the existing duplicate-only path rather than given a
            // terminal of its own: that path advances the offset and keeps
            // scanning FORWARD on the server's own `has_more`, bounded by
            // `maxPageScans`. So a transient roll costs one page and recovers by
            // itself, a permanent one ends the scroll honestly at the bound, and
            // neither drops a card into a list it does not belong to.
            var editionSkewed = false
            if let pageEdition = response.edition, pageEdition != paintedEdition {
                fresh = []
                editionSkewed = !renderable.isEmpty
            }

            if !fresh.isEmpty {
                // Real new content (may be lifecycle-stale — the view's stale
                // gate filters it and, if the whole page was rot, re-triggers
                // this method because items.count changed). Either way this is a
                // terminating, honest step forward.
                //
                // #4110: appended, never re-interleaved. This was
                // `interleave(items + fresh)`, which re-derived the order of every
                // already-painted card on every scroll — the same wholesale-reorder
                // defect as the network path, just triggered by the reader instead
                // of by the clock. The new page is interleaved among ITSELF so the
                // page keeps its category diversity; the painted prefix does not move.
                items = items + DiscoverPriceRefresh.retainingPrices(Self.interleave(fresh, within: seatedSections), accepted: &acceptedPriceCards, fences: &priceFences)
                hasMore = response.hasMore
                error = nil
                return
            }

            // 1.0.8 Item 3 — when continuation lands on a different edition than
            // the painted prefix (`page_base_stale_hit` vs newer page), recover
            // once via `replaceRetiredEdition` instead of falsely declaring exhaustion.
            if editionSkewed, editionSkewRecoveries < 1 {
                editionSkewRecoveries += 1
                await replaceRetiredEdition(generation: generation)
                return
            }

            // No new IDs this page (duplicate-only, decoded-empty, or fully
            // malformed). Only the SERVER's own signal ends the feed.
            if !response.hasMore {
                hasMore = false
                error = nil
                return
            }

            // Defensive: the server claims more but the offset could not advance
            // (a misbehaving `limit <= 0` AND a decoded-empty page). Stop rather
            // than refetch the same page forever; treat as caught-up.
            if !advanced {
                hasMore = false
                error = nil
                return
            }

            // The server claims more and the offset advanced past this page —
            // even a fully-malformed/decoded-empty page. Keep scanning FORWARD
            // (bounded by maxPageScans) toward the next server page instead of
            // falsely ending the feed on decode loss (C29 P1).
            hasMore = response.hasMore
        }

        // Exhausted the scan budget while the server still claims more but keeps
        // returning nothing new: surface a retry instead of spinning forever.
        // Still gated on the captured generation (C78 Item 1) so a supersession on
        // the final scan's await never writes a retry error over the new identity.
        if hasMore, Self.shouldApplyPaginationResult(
            capturedGeneration: generation, currentGeneration: loadGeneration
        ) {
            self.error = "Couldn't find fresh markets"
        }
    }

    /// The offset the NEXT server page begins at, given a decoded response and
    /// the current monotonic offset floor (C29 P1). The server page boundary is
    /// `response.offset + response.limit` — the contract the backend paginates on
    /// (`feed_items[offset : offset + limit]`). Decoded item count is used only
    /// as a floor so a misbehaving server that under-reports `limit` still can't
    /// stall behind a nonempty decoded page, and the result never regresses below
    /// the current offset (monotonic guarantee).
    private static func pageBoundary(_ response: FeedResponse, from currentOffset: Int) -> Int {
        let serverPageEnd = response.offset + response.limit
        let decodedPageEnd = response.offset + response.items.count
        return max(currentOffset, serverPageEnd, decodedPageEnd)
    }

    /// #5105: what a page lets the client do with the seated opening.
    enum SeatedBoundary: Equatable {
        /// No section opinion: the option is off, or the page carries no
        /// edition to pin (an older backend, an empty refusal).
        case legacy
        /// A seated edition: the page's token, with the GLOBAL position where
        /// its continuation begins — nil when the composed deck has none (no
        /// heading, every card opening). Heading presence is not participation:
        /// both pin, page at the edition's size and expire the same way.
        case seated(Int?)
        /// A boundary present but unusable: malformed, outside `0..<total`, or
        /// with no edition to bind it. Never guessed into a boundary or flattened.
        case refused
    }

    /// #5105: read a page's seating. With the option off nothing is read, so
    /// the legacy path is byte-for-byte today's. On, the server's own bound
    /// applies (`0 <= start < total`, and only beside an edition token).
    ///
    /// The wire cannot tell an options-OFF page from a seated deck with no
    /// continuation — both are an edition token with `continuation_start`
    /// absent — so the CLIENT option decides, exactly as the web's
    /// `DISCOVER_OPENING_EDITION_ENABLED` does. It is turned on only beside the
    /// server switch.
    static func seatedBoundary(_ response: FeedResponse, enabled: Bool) -> SeatedBoundary {
        guard enabled else { return .legacy }
        let hasEdition = !(response.edition ?? "").isEmpty
        switch response.continuationStart {
        case .absent:
            return hasEdition ? .seated(nil) : .legacy
        case .invalid:
            return .refused
        case .at(let start):
            guard start < response.total, hasEdition else { return .refused }
            return .seated(start)
        }
    }

    /// #5105: the seated edition a network page 0 opts the reader into — the
    /// painted token, its boundary (nil = no continuation), its page size and
    /// its section record — or nil for a legacy page (which keeps every existing
    /// path unchanged).
    static func acceptedSeating(
        _ response: FeedResponse, paintedEdition: String?, enabled: Bool
    ) -> (edition: String, start: Int?, limit: Int, sections: [String: FeedSection])? {
        guard case .seated(let start) = seatedBoundary(response, enabled: enabled),
              let paintedEdition, !paintedEdition.isEmpty else { return nil }
        var sections: [String: FeedSection] = [:]
        recordSections(response, start: start, into: &sections)
        return (paintedEdition, start, response.limit, sections)
    }

    /// #5105: record each decoded card's section from its RAW server position
    /// (`offset + rawPositions[i] >= start`; every card is opening when the
    /// edition has no continuation). First sight wins: a card the edition
    /// already placed is never re-sectioned by a later page.
    static func recordSections(
        _ response: FeedResponse, start: Int?, into sections: inout [String: FeedSection]
    ) {
        for (item, raw) in zip(response.items, response.rawPositions) {
            let key = itemKey(item)
            if sections[key] == nil {
                if let start, response.offset + raw >= start {
                    sections[key] = .continuation
                } else {
                    sections[key] = .opening
                }
            }
        }
    }

    /// #5105: the section the accepted seated edition served `item` in, or nil
    /// on the legacy path (and for a card the edition never served).
    func seatedSection(of item: FeedItem) -> FeedSection? {
        guard acceptedSeatedEdition != nil else { return nil }
        return seatedSections[Self.itemKey(item)]
    }

    /// #5105: whether a pinned page continues the accepted edition: the server
    /// held the order (`pinned`), for THIS token and boundary (or its absence),
    /// at the offset that was asked. A page restating a different, newly
    /// present or unusable boundary is not the same deck, so it is refused like
    /// a retired one — never flattened. Only an accepted edition reaches here,
    /// so the option is on by construction.
    static func continuesSeatedEdition(
        _ response: FeedResponse, token: String, start: Int?, requestedOffset: Int
    ) -> Bool {
        response.editionStatus == FeedResponse.pinnedEditionStatus
            && response.edition == token
            && response.offset == requestedOffset
            && seatedBoundary(response, enabled: true) == .seated(start)
    }

    /// #5105: one unpinned page 0 through `load()`, which already owns every
    /// publication fence (generation, principal, renderability, price retention)
    /// and resets order, membership and cursor at one terminal. With cards on
    /// screen it never re-seeds the saved preview and never blanks the deck.
    private func replaceRetiredEdition(generation: Int) async {
        guard Self.shouldApplyPaginationResult(
            capturedGeneration: generation, currentGeneration: loadGeneration
        ) else { return }
        awaitingEditionReplacement = true
        // Only a network publication clears the flag (at the same terminal that
        // reconciles the replacement deck). A refusal, failure or cancellation
        // leaves it set, so the existing Retry asks for page 0 again; a newer
        // load that publishes clears it there instead.
        // #11984 Path 2: pagination is never a pull-to-refresh — keep already
        // painted cards in their seats and append unseen replacement cards below.
        _ = await load(mayReorder: false)
    }

    /// Page-merge spacing: delegates to the shared pass (#8415), which keeps
    /// the served ranking and only defers cards the spacing rules hold back.
    /// The core handles 0/1/2 items itself.
    private static func interleave(_ items: [FeedItem]) -> [FeedItem] {
        FeedInterleave.spaced(
            items, sportsCategories: sportsCategories,
            category: category(for:), family: family(for:)
        )
    }

    /// #5105: the same spacing pass, run inside each served section so it can
    /// never carry a card across the boundary. An empty record is the legacy
    /// path: one pass over the whole list, exactly as before.
    private static func interleave(
        _ items: [FeedItem], within sections: [String: FeedSection]
    ) -> [FeedItem] {
        guard !sections.isEmpty else { return interleave(items) }
        let continuation = items.filter { sections[itemKey($0)] == .continuation }
        guard !continuation.isEmpty else { return interleave(items) }
        let opening = items.filter { sections[itemKey($0)] != .continuation }
        return interleave(opening) + interleave(continuation)
    }

    /// #1885: the page-merge interleave's finer run token. Same default
    /// first-child bundle rule as `category(for:)` — production paths sanitize
    /// bundles upstream, so the two agree.
    private static func family(for item: FeedItem) -> String {
        DiscoverCollectionFeed.family(of: item)
    }

    /// #1883: delegates to the one shared classifier. This copy previously had no
    /// `bundle` branch (so every bundle classified `"other"`) and no `tournament`
    /// branch, which is two of the four measured divergences against the view's
    /// copy. Bundles resolve through the default first-child rule — production
    /// paths sanitize bundles upstream, so that agrees with the view's
    /// eligibility-gated resolver.
    private static func category(for item: FeedItem) -> String {
        DiscoverCollectionFeed.category(of: item)
    }

    private static func itemKey(_ item: FeedItem) -> String {
        if let event = item.event { return "event-\(event.id)" }
        if let futures = item.futures { return "futures-\(futures.id)" }
        // Bundles dedup on their stable bundle id so a comparison card cannot
        // duplicate across pages (matches DiscoverView's key) — L2-201 / #1472.
        if let bundle = item.bundle { return "bundle-\(bundle.id)" }
        // tournament/concept fall through to FeedItem.id ("tournament-<key>" /
        // "concept-<key>"), which is already stable and unique.
        return item.id
    }
}

// MARK: - Production feed-fetch conformance

extension APIClient: DiscoverFeedProviding {
    /// Thin adapter mapping the narrow Discover pagination seam onto the full
    /// feed surface (L2-192). The offset-0 page routes through
    /// `fetchFeedPersistingLastGood` so its raw body is cached as last-good for
    /// the next launch (#1465); pagination pages stay transient. Production
    /// behavior is otherwise identical, and tests inject a deterministic fake.
    nonisolated func fetchDiscoverFeed(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        cacheTTL: TimeInterval?
    ) async throws -> FeedResponse {
        try await fetchFeedPersistingLastGood(
            limit: limit, offset: offset, eventPct: eventPct, cacheTTL: cacheTTL).response
    }

    /// Principal-resolving initial fetch (L2-210 Item 1 / C72): returns the decoded
    /// page plus the real request/namespace principal signals so the view model can
    /// gate publication. The offset-0 persist path already computes both; pagination
    /// offsets report the neutral publish-always pair.
    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult {
        try await fetchFeedPersistingLastGood(
            limit: limit, offset: offset, eventPct: eventPct, cacheTTL: cacheTTL)
    }

    /// The current opaque feed principal (L2-212 Item 1 / C76): resolved on the
    /// actor so a mid-flight identity change is reflected at publication time.
    nonisolated func currentFeedPrincipal() async -> String {
        await resolvedFeedIdentity()
    }

    /// #5105: the edition-carrying twins route through the same two builders, so
    /// the token reaches pagination AND the principal-resolving offset-0
    /// revalidation with the identity-at-dispatch fences unchanged.
    nonisolated func fetchDiscoverFeed(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> FeedResponse {
        try await fetchFeedPersistingLastGood(
            limit: limit, offset: offset, eventPct: eventPct, edition: edition,
            cacheTTL: cacheTTL).response
    }

    nonisolated func fetchDiscoverFeedResolvingPrincipal(
        limit: Int,
        offset: Int,
        eventPct: Double?,
        edition: String?,
        cacheTTL: TimeInterval?
    ) async throws -> DiscoverFeedFetchResult {
        try await fetchFeedPersistingLastGood(
            limit: limit, offset: offset, eventPct: eventPct, edition: edition,
            cacheTTL: cacheTTL)
    }

    /// The optimistic-seed admission context for the current identity (L2-212 Item 1
    /// / C76): signed-in-ness of the current namespace plus whether a stored session
    /// credential is eligible for restore.
    nonisolated func optimisticSeedContext() async -> DiscoverOptimisticSeedContext {
        await resolvedOptimisticSeedContext()
    }
}

// MARK: - Last-good read conformance (#1465)

extension APIClient: DiscoverLastGoodReading {}
