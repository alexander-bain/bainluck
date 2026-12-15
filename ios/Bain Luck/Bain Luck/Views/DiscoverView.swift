import SwiftUI
import Combine

enum DiscoverGroupedItem: Identifiable {
    case single(FeedItem)
    case group(title: String, items: [FeedItem], kind: String? = nil, theme: String? = nil, sharedQuestion: String? = nil, collectionRef: FeedThemeCollectionRef? = nil)

    var priceCards: [FeedItem] {
        switch self {
        case .single(let item): return [item]
        case .group(_, let items, _, _, _, _): return items
        }
    }

    var id: String {
        switch self {
        case .single(let item): return item.id
        case .group(let title, _, let kind, let theme, _, _): return "group-\(kind ?? "related")-\(theme ?? title)"
        }
    }
}

/// #1221: the profile itself now lives in `DiscoverInteractionProfile` (decaying,
/// testable). This alias keeps the call sites below reading as they did.
private typealias NativeDiscoverAction = DiscoverInteractionProfile.Action

nonisolated struct NativeDiscoverDebugCard: Codable {
    let itemType: String
    let itemId: String
    let itemName: String?
    let category: String
    let rank: Int?
    let score: Int
}

nonisolated struct NativeDiscoverDebugInteraction: Codable {
    let action: String
    let itemType: String
    let itemId: String
    let itemName: String?
    let category: String
    let source: String
    let timestamp: String
}

enum NativeDiscoverDebugState {
    private static let visibleCardsKey = "discover_debug_visible_cards"
    private static let recentInteractionsKey = "discover_debug_recent_interactions"
    private static let currentCardKey = "discover_debug_current_card"
    private static let encoder = JSONEncoder()
    private static let decoder = JSONDecoder()
    private static let iso = ISO8601DateFormatter()

    static func recordVisibleCard(_ card: NativeDiscoverDebugCard) {
        var cards = visibleCards()
        cards.removeAll { $0.itemType == card.itemType && $0.itemId == card.itemId }
        cards.append(card)
        cards = Array(cards.suffix(20))
        save(cards, key: visibleCardsKey)
        save(card, key: currentCardKey)
    }

    static func recordInteraction(_ interaction: NativeDiscoverDebugInteraction) {
        var interactions = recentInteractions()
        interactions.append(interaction)
        interactions = Array(interactions.suffix(20))
        save(interactions, key: recentInteractionsKey)
    }

    static func appStateFields() -> [String: String] {
        var fields: [String: String] = [:]
        fields["discover_visible_cards"] = UserDefaults.standard.string(forKey: visibleCardsKey) ?? "[]"
        fields["discover_recent_interactions"] = UserDefaults.standard.string(forKey: recentInteractionsKey) ?? "[]"
        fields["discover_current_card"] = UserDefaults.standard.string(forKey: currentCardKey) ?? "{}"
        return fields
    }

    static func timestamp() -> String {
        iso.string(from: Date())
    }

    private static func visibleCards() -> [NativeDiscoverDebugCard] {
        guard
            let raw = UserDefaults.standard.string(forKey: visibleCardsKey),
            let data = raw.data(using: .utf8),
            let cards = try? decoder.decode([NativeDiscoverDebugCard].self, from: data)
        else { return [] }
        return cards
    }

    private static func recentInteractions() -> [NativeDiscoverDebugInteraction] {
        guard
            let raw = UserDefaults.standard.string(forKey: recentInteractionsKey),
            let data = raw.data(using: .utf8),
            let interactions = try? decoder.decode([NativeDiscoverDebugInteraction].self, from: data)
        else { return [] }
        return interactions
    }

    private static func save<T: Encodable>(_ value: T, key: String) {
        guard
            let data = try? encoder.encode(value),
            let raw = String(data: data, encoding: .utf8)
        else { return }
        UserDefaults.standard.set(raw, forKey: key)
    }
}

nonisolated protocol MachineryPreviewLoading12288: Sendable {
    nonisolated func loadPreview(user: AuthUser?) async throws -> [MachineryPreviewEntry]
}

nonisolated struct APIMachineryPreviewLoader12288: MachineryPreviewLoading12288 {
    let client: APIClient
    init(client: APIClient = .shared) { self.client = client }

    func loadPreview(user: AuthUser?) async throws -> [MachineryPreviewEntry] {
        guard GroupingMachineryGate12288.canAccessMachinery(user: user) else {
            return []
        }
        return try await client.fetchMachineryPreview(user: user)
    }
}

struct DiscoverView: View {
    @StateObject private var vm: DiscoverViewModel

    /// #10878 — the Mac window's kept place for this screen: the feed (the view
    /// model), the open detail, how many cards were revealed and the scroll
    /// offset. `nil` everywhere else, which is today's behaviour.
    private let macPlace: MacReadingPlace<DiscoverViewModel>?
    private let machineryPreviewLoader: any MachineryPreviewLoading12288

    init(
        macPlace: MacReadingPlace<DiscoverViewModel>? = nil,
        machineryPreviewLoader: any MachineryPreviewLoading12288 = APIMachineryPreviewLoader12288(),
        initialMachineryPreviewItems: [MachineryPreviewEntry] = []
    ) {
        self.macPlace = macPlace
        self.machineryPreviewLoader = machineryPreviewLoader
        _vm = StateObject(wrappedValue: macPlace?.models(orMake: { DiscoverView.makeViewModel() }) ?? DiscoverView.makeViewModel())
        _visibleCount = State(initialValue: macPlace?.revealedCount ?? 20)
        _navigationPath = State(initialValue: macPlace?.path ?? NavigationPath())
        _machineryPreviewItems = State(initialValue: initialMachineryPreviewItems)
    }

    /// The view model this launch runs. Production: the ordinary client, network
    /// feed and last-good cache. A DEBUG launch passing `-launch_fixed_feed`
    /// (#9648's controlled acceptance) gets `FixedDiscoverFeed` with no last-good
    /// and no price client instead — unless it also armed #10399's restored-deck
    /// runtime, whose FIXTURE seed is the last-good; the `#if` makes that branch
    /// absent from a Release binary, not merely unreached.
    private static func makeViewModel() -> DiscoverViewModel {
        #if DEBUG
        if let fixed = FixedDiscoverFeed.launchClient() {
            return DiscoverViewModel(client: fixed, lastGood: fixed.restored?.lastGood)
        }
        #endif
        return DiscoverViewModel()
    }
    @Environment(\.scenePhase) private var priceScenePhase
    @State private var priceViewVisible = false

    private var shouldDeliverLivePrices: Bool {
        priceViewVisible && priceScenePhase == .active && navigationPath.isEmpty
    }
    @EnvironmentObject private var authManager: AuthManager
    @EnvironmentObject private var navCoordinator: NavigationCoordinator
    @StateObject private var likedStore = DiscoverLikedStore420D()
    @State private var visibleCount: Int
    @State private var machineryPreviewItems: [MachineryPreviewEntry]
    @State private var machineryProposalVerdicts: [String: MachineryProposalVerdict14353] = [:]
    @State private var machineryGateRevision: Int = 0
    @State private var feedScrollTapGuard = DiscoverSwipeTapGuard13668()

    /// Width available to the card area, in points. 0 until the first
    /// geometry pass resolves, which `DiscoverMasonry.discoverColumnCount`
    /// seeds from `measuredContainerWidth` and falls back to one column (#3651, #13914).
    @State private var gridWidth: CGFloat = 0
    @State private var measuredContainerWidth: CGFloat = 0

    // First-render attribution (L2-206 Item 3 / L2-210 Item 2 / L2-212 Item 2):
    // `lastEmittedRenderGenerationId` guards a single `discover_feed_first_render`
    // event PER RENDER GENERATION (keyed on the view model's immutable generation id,
    // not a boolean a same-card-ID row reuse could leave desynced), so the ON-SCREEN
    // first card time is measured separately from the data-ready milestone and always
    // attributed to the exact generation that produced first paint. The elapsed time
    // is anchored to the frozen token's own `startedAt` — never a mutable view-level
    // load-start — so a newer load's start can't skew a prior generation's report.
    // Monotonic generation ids are never reused, so a new load never matches the
    // last-emitted id — no per-load reset is needed.
    @State private var lastEmittedRenderGenerationId: Int?
    // Soft, decaying dismiss store (#1221): id -> dismissedAt (epoch seconds).
    // Left/right swipe is a downrank input, not a permanent client-side
    // blackhole — entries expire after `dismissTTL` (matching web's 14-day
    // story-key suppression), the store is capped, and the feed floor below
    // backfills the least-recently-dismissed rather than let the visible feed
    // collapse to ~2 cards.
    @State private var dismissedAt: [String: TimeInterval] = [:]

    // Never let a SUBTRACTIVE client filter (dismiss, category cooldown) shrink
    // the rendered feed below this many cards when the API returned more
    // (#1221). This is SHOWABLE-1 gate G1: "Discover shows the feed the API
    // sends". `/api/feed?limit=50` serves 50 cards on page one (110 available,
    // measured 2026-09-04) and a clean install renders all 50 — the defect only
    // ever appeared on an install with swipe history, where these two stages
    // were allowed to throw ~84% of a healthy page away.
    //
    // Why this is safe to set high: `applyFloor` appends the backfill AFTER the
    // kept cards, so raising the floor does not resurrect a card into a good
    // slot — it turns "delete the card" into "sink the card", which is what a
    // personalization signal is supposed to do. It also can never invent cards
    // the API did not send (`testShortPageIsNotInflated`).
    static let feedFloor = 28

    // A dismissal younger than this is never backfilled by the floor (#5453).
    //
    // The floor above turns "delete the card" into "sink the card", and for a
    // dismissal that has aged that is exactly right — an old swipe has earned
    // its way back. But `backfillPriority` orders the backfill
    // LEAST-RECENTLY-DISMISSED FIRST, so when the floor engages it returns the
    // reader's OLDEST reject first. That is Alex's report verbatim: "I can
    // quickly get into a loop of just swiping away the boring cards, and they
    // quickly loop, so that I see the original one again."
    //
    // The card he swiped away seconds ago is his CURRENT intent, not a decayed
    // preference, and re-showing it reads as the app ignoring him. So the
    // backfill skips dismissals inside this window and the page is allowed to
    // run short — the reader is then served by the server (`hideForSession`
    // asks for another page) or by the honest end state, never by his own
    // rejects.
    //
    // 30 minutes, not `dismissTTL` (14 days) and not a handful of seconds: it
    // has to outlast a whole sitting, because the loop Alex hit is a single
    // sitting, while still being short enough that tomorrow's session treats
    // today's swipe as the decaying downrank #1221 designed. Both edges are
    // pinned by tests — a shorter window lets the loop back in, a
    // `dismissTTL`-length one turns the soft dismiss into the permanent
    // blackhole #1221 removed.
    static let backfillGraceWindow: TimeInterval = 30 * 60

    // The group-collapse escape hatch is a DIFFERENT floor and deliberately
    // stays where it was. `enforceGroupFloor` meets its floor by expanding
    // futures groups back into singles, so raising it to `feedFloor` would spray
    // ladder/bucket markets ("Trump 2024: …" × 6) across page one — the exact
    // thing the feed audit bans (`ladder/bucket-rate@20=0`). Collapsing a ladder
    // into one card is the feed working, not a filter starving it.
    static let groupExpansionFloor = 8

    /// Which appearing card asks for the next page, given how many are drawn
    /// (#6444, Alex's 2026-09-15 phone walkthrough).
    ///
    /// `max(pageCount - lookahead, 0)`, never the bare subtraction. The two
    /// prefetch triggers were written `idx == pageGrouped.count - 3` and
    /// `idx == pageGrouped.count - 5`, which are NEGATIVE on a page shorter than
    /// the lookahead — and no index equals a negative number, so both triggers
    /// were dead on exactly the short pages that need them. A reader looking at
    /// three cards has nothing to scroll and no reason to swipe, and the only
    /// other refill path is swipe-driven (`hideForSession`), so the page could
    /// not grow: pull-to-refresh re-fetched page ONE, relaunch re-fetched page
    /// ONE, force-quit re-fetched page ONE. Alex's words were "only 3 cards
    /// load … there's no obvious way to get more", and his own client-reported
    /// impression ranks that session never exceeded 3, across two different
    /// feed payloads, while the footer drew neither the end card nor a spinner
    /// — the signature of `hasMore == true` with page two never requested.
    ///
    /// Clamping to 0 makes the first card the trigger on any page below the
    /// lookahead, which is the reading the `- lookahead` form already had for
    /// every page above it.
    static func prefetchTriggerIndex(pageCount: Int, lookahead: Int) -> Int {
        max(pageCount - lookahead, 0)
    }

    /// Does the drawn page still owe the reader a server request? (#6444)
    ///
    /// The index trigger above fires from `onAppear`, which SwiftUI runs once
    /// per card identity — so when page two lands and is ALSO filtered short,
    /// the already-mounted first card does not re-appear and nothing asks for
    /// page three. This rule is the standing one: while the server says it has
    /// more and the drawn page is under `feedFloor`, keep asking. It terminates
    /// on the server's own `has_more`, and `loadMoreIfNeeded` is a no-op while a
    /// load is in flight and caps its own scan budget, so it cannot spin.
    ///
    /// `feedFloor` and not `groupExpansionFloor`: this is the same quantity the
    /// dismiss floor defends — how many cards the reader can actually browse —
    /// and #6444's acceptance is "10–15 genuinely varied cards".
    static func needsMorePages(drawn: Int, hasMore: Bool, loadingMore: Bool) -> Bool {
        hasMore && !loadingMore && drawn < feedFloor
    }

    private static let dismissTTL: TimeInterval = 14 * 24 * 3600
    private static let dismissCap = 500
    @State private var scrollTarget: String? = nil
    @State private var dailyGuesses: Int = Self.loadDailyGuesses()
    @State private var showOnboarding = !UserDefaults.standard.bool(forKey: "discover_onboarded")
    @State private var showFeedbackSignIn = false
    @State private var guestFeedbackGate = DiscoverGuestFeedbackGate()
    @State private var resolutions: [Resolution] = []
    @State private var interactionProfile: DiscoverInteractionProfile?
    @State private var orderingProfile: DiscoverInteractionProfile?
    @State private var seenImpressions: Set<String> = []
    @State private var navigationPath: NavigationPath
    @State private var showSwipeHint = !UserDefaults.standard.bool(forKey: "discover_swipe_hinted")
    @State private var showChallenge = false
    @State private var challengeIndex = 0
    @State private var challengeComplete = false

    // Presentation memo (L2-202 / C42 P2): a reference-type cache held in @State
    // so mutating its contents is invisible to SwiftUI's invalidation. Rebuilds
    // the interleave+group pipeline only when `presentationSignature` changes.
    @State private var presentationCache = MemoizedPresentation<GroupedPresentation>()
    // Monotonic stamps bumped by the view-owned semantic inputs so the memo
    // signature changes exactly when they do (the feed itself is tracked by
    // `vm.itemsVersion`). #11984: `orderingProfileVersion` and `pullEpoch` move
    // ONLY on initial load, auth change, or pull-to-refresh — never when a
    // reader opens, expands, likes, or shares a card mid-session.
    @State private var dismissVersion = 0
    @State private var profileVersion = 0
    @State private var orderingProfileVersion = 0
    @State private var pullEpoch = 0
    @State private var firstRunPreferences = FirstRunPreferences212A.load()
    @State private var firstRunPrefsVersion = 0

    /// How many times the reader's pull-to-refresh has actually run.
    ///
    /// Drawn ONLY in the rig badge (`-launch_debug_counts`), and it exists
    /// because pull-to-refresh had no witness at all. Both obvious ones are
    /// blind, measured 2026-09-14 rather than assumed:
    ///
    ///   * **The spinner is not in the accessibility tree.** Zero activity and
    ///     zero progress indicators over a four-second sample taken WHILE the
    ///     finger was down — not just here but on Sports and Browse, which are
    ///     `List`s, where `.refreshable` is the canonical case. So "no spinner"
    ///     is a fact about the tree, not about the feature, and a test asserting
    ///     on one files a defect against a working page.
    ///   * **The content offset springs straight back on every surface**,
    ///     Discover and the two `List`s alike, so the refreshing-hold signature
    ///     is not observable either.
    ///   * `vm.itemsVersion` looked like a witness and is not a VALIDATED one:
    ///     its positive control failed, because the feed arrives complete (48
    ///     served) and scrolling to the end reloads nothing, so the version
    ///     sitting still proves nothing about whether a refresh ran.
    ///
    /// A counter incremented inside the refresh closure has no such ambiguity:
    /// it can only move if the closure ran. Invisible to a reader.
    @State private var rigRefreshCount = 0

    /// Which terminal the last refresh's `load()` actually reached (#7170).
    ///
    /// Drawn ONLY in the rig badge, beside `PULLS`, and it is the witness that was
    /// missing when #7170 was filed: the issue could prove the feed was not
    /// republished (`FEED` sat still) but had to REASON about which of `load()`'s
    /// nine silent terminals did it, and named supersession. That was a hypothesis
    /// about a function with nine exits, and codex was right to refuse it — "the
    /// exact overlapping caller in the observed run is still a diagnosis to
    /// establish".
    ///
    /// So the build says instead of the reader guessing. `nil` until a refresh
    /// completes, which is itself informative: a pull whose load never returns
    /// leaves this empty rather than showing a stale verdict from the pull before.
    ///
    /// Written by every refresh that RETURNS, including a superseded one — that is
    /// the terminal most worth seeing, so it is deliberately not filtered out by
    /// the footer-generation guard below it. The consequence, stated rather than
    /// discovered: with two refreshes overlapping, the last to RETURN wins the
    /// field, which need not be the one that published. `FEED` next to it settles
    /// that case, and a one-pull journey cannot produce it.
    @State private var rigLastLoadOutcome: DiscoverLoadOutcome? = nil

    /// What a refresh tells the reader it is doing (#1472, #7074).
    ///
    /// Unlike `rigRefreshCount` above, this one IS for the reader, and it exists
    /// because none of the three signals a refresh normally produces reaches the
    /// bottom of the feed — see `NativeFeedRefreshPhase` for which three and why.
    ///
    /// **TWO READERS NOW, AND THE NAME IS OLDER THAN THE SECOND ONE.** #1472 gave
    /// this to the end card. #7074 found the pull reader had the identical defect
    /// at the opposite end of the same scroll view — every outcome of a pull
    /// rendering exactly like no pull — and the repair is the top-of-feed
    /// `DiscoverPullRefreshNoticeRow`, reading THIS value. One refresh, one phase,
    /// two places a reader may be standing; no second state to keep in step.
    /// Deliberately not renamed to `refreshPhase`: #1472's call-site scan pins the
    /// literal `phase: footerRefreshPhase` at three end-card sites, and editing
    /// another issue's guard to improve a name is a poor trade.
    @State private var footerRefreshPhase: NativeFeedRefreshPhase = .idle

    /// Which refresh owns `footerRefreshPhase`.
    ///
    /// Two refreshes can overlap (a tap on the end card, then a pull at the top,
    /// or the reverse), and without this the SLOWER one writes the control's last
    /// word — so a failure that has already been superseded by a success stays on
    /// screen offering a retry for a feed that is current. Each run claims the
    /// control by stamping this and refuses to write the phase if a later run has
    /// claimed it since.
    @State private var footerRefreshGeneration = 0

    /// How long "Checked just now" stays true enough to keep saying.
    ///
    /// A success confirmation that never expires becomes a lie by sitting still;
    /// only `.refreshed` decays, because `.failed` is the reader's sole notice of
    /// the failure and carries the retry.
    static let refreshConfirmationWindow: TimeInterval = 4

    /// #1883: was a second, drifted copy of the classifier. Both copies now
    /// delegate to `DiscoverCategory`, so they cannot disagree (gotcha #129).
    private var sportsCats: Set<String> { DiscoverCategory.sportsCategories }

    static func classifyItemCategory(_ item: FeedItem) -> String {
        DiscoverCollectionFeed.category(of: item) { bundle in
            eligibleBundleItems(bundle).first ?? bundle.items.first
        }
    }

    static func classifyItemFamily(_ item: FeedItem) -> String {
        DiscoverCollectionFeed.family(of: item) { bundle in
            eligibleBundleItems(bundle).first ?? bundle.items.first
        }
    }

    private func itemCategory(_ item: FeedItem) -> String {
        Self.classifyItemCategory(item)
    }

    /// #1885: the interleave's finer run token — category narrowed by the story
    /// key. Uses the SAME eligibility-gated bundle resolver as `itemCategory`, so
    /// a bundle's family and its category always describe the same child.
    private func itemFamily(_ item: FeedItem) -> String {
        Self.classifyItemFamily(item)
    }

    /// Pure, testable staleness predicate powering the Discover stale gate
    /// (L2-191). Only AUTHORITATIVE lifecycle/date evidence settles a card:
    /// resolved/closed futures, past-resolution futures, expired FINAL games, and
    /// `scheduled` games whose kickoff ran out (#10094).
    /// Probability alone NEVER settles a card (L2-214) — a near-certain but open
    /// market at 0.99 with a future resolution date is still a valid prediction;
    /// inferring settlement from price produced false "stale" hides. Unknown
    /// authority stays unknown (surfaces). `now` is injectable so tests are
    /// deterministic and don't straddle a date boundary (gotcha #44).
    static func isStaleItem(_ item: FeedItem, now: Date = Date()) -> Bool {
        // L2-225: futures terminality now runs through the shared `FeedLifecycle`
        // predicate, so this gate reads the SAME four authorities web does
        // (`resolved` / `winner` / terminal status / past resolution date) instead
        // of the two it used to.
        if let f = item.futures {
            if FeedLifecycle.futuresIsSettled(f, now: now) { return true }
        }
        // #6440: the finished-game age-out now runs through the SAME shared
        // predicate the Sports tab reads, which is web's rule rather than this
        // gate's third opinion — 8h from the whistle (`ended_at`), 14h for a
        // marquee final Discover kept on purpose, falling back to kickoff when
        // the payload carries no whistle. Ageing from kickoff charged every card
        // for its own duration and dropped a marquee final six hours early.
        // #10094: a card still `scheduled` more than 2h past kickoff is withheld —
        // a cached deck kept a Sep 24 game reading "vs" a week later.
        if let e = item.event {
            if FeedLifecycle.finishedEventIsExpired(e, now: now) { return true }
            if FeedLifecycle.scheduledKickoffHasLapsed(e, now: now) { return true }
        }
        // L2-225: tournaments had NO branch here. Decode and the WHAT-HIT render were
        // repaired in L2-224, but nothing gated a tournament that is simply over —
        // and the golf base is served from a `last_good` Redis tier (#1475) whose
        // producer-side stale filter ran when the base was BUILT, not when it is
        // read, while request-side scoring only drops a tournament 4 days after its
        // START. So a finished tournament could still lead with a live "62%" hero.
        // The WHAT-HIT window is exempt by construction (see `tournamentIsSettled`).
        if let t = item.tournament {
            if FeedLifecycle.tournamentIsSettled(t, now: now) { return true }
        }
        if let c = item.concept {
            if FeedLifecycle.conceptIsSettled(c, now: now) { return true }
        }
        return false
    }

    /// Eligible = not stale. The stale gate has NO all-stale restoration path
    /// ("settled means settled", L2-191): an all-stale input returns [] so the
    /// view falls to the graceful end state rather than resurrecting settled
    /// cards or minting a guess slot from them.
    static func eligibleItems(
        _ items: [FeedItem],
        now: Date = Date(),
        retainingIds: Set<String> = []
    ) -> [FeedItem] {
        items.filter { retainingIds.contains(feedItemId($0)) || !isStaleItem($0, now: now) }
    }

    /// Recursively apply the same lifecycle stale gate to an API bundle's
    /// children (C26 P1). A bundle FeedItem is itself always "eligible" — it
    /// carries no event/futures/date of its own — so without this its children
    /// bypass `isStaleItem` and a resolved/closed/past-resolution/extreme child
    /// can still render as a live probability inside `NativeGroupCard`. Returns
    /// only eligible children; an all-stale bundle yields `[]` so `groupedItems`
    /// drops it entirely ("settled means settled", no restoration path).
    static func eligibleBundleItems(
        _ bundle: FeedBundle,
        now: Date = Date(),
        retainingIds: Set<String> = []
    ) -> [FeedItem] {
        eligibleItems(bundle.items, now: now, retainingIds: retainingIds)
    }

    /// Recursively admit bundle children through the lifecycle stale gate BEFORE
    /// any category derivation, cooldown, dismissal, personalization, interleave,
    /// or grouping step (C29 P2). Each bundle FeedItem is rebuilt to carry ONLY
    /// its eligible children — so every downstream consumer (category/cooldown/
    /// interleave/grouping/rendering/analytics) reads the first ELIGIBLE child,
    /// never a stale raw first child that could mis-categorize the bundle or steer
    /// a neighbor's cooldown/interleave slot. An all-ineligible bundle is dropped
    /// entirely here ("settled means settled" — no restoration path), so it can
    /// never suppress an adjacent card. Ordinary (non-bundle) items pass through
    /// untouched; their own stale gate runs later in `filteredItems`.
    static func sanitizedFeedItems(
        _ items: [FeedItem],
        now: Date = Date(),
        retainingIds: Set<String> = []
    ) -> [FeedItem] {
        items.compactMap { item in
            guard item.type == "bundle", let bundle = item.bundle else { return item }
            let eligibleChildren = eligibleItems(bundle.items, now: now, retainingIds: retainingIds)
            if let paired = bundle.pairedMetricSet, !paired.entries.isEmpty, eligibleChildren.isEmpty {
                return item.asPairedMetricItem()
            }
            if bundle.kind == "roundup" {
                guard bundle.admitsRoundupCard else { return nil }
                return item.withBundle(bundle.withItems(eligibleChildren))
            }
            if eligibleChildren.isEmpty {
                return nil
            }
            return item.withBundle(bundle.withItems(eligibleChildren))
        }
    }

    /// All item and bundle-child ids present in a filtered item list, so once a
    /// card is admitted in the current sitting it stays in place with its
    /// result even if it settles before the next pull-to-refresh (#11984 Ruling C).
    static func admittedItemIds(in items: [FeedItem]) -> Set<String> {
        var ids = Set<String>()
        ids.reserveCapacity(items.count)
        for item in items {
            ids.insert(feedItemId(item))
            if let bundle = item.bundle {
                for child in bundle.items {
                    ids.insert(feedItemId(child))
                }
            }
        }
        return ids
    }

    private func itemId(_ item: FeedItem) -> String { Self.feedItemId(item) }

    /// Stable dismiss key for one feed item. Static + internal so the group-swipe
    /// fan-out below is unit-testable without standing up a `View` (#1773).
    static func feedItemId(_ item: FeedItem) -> String {
        if let e = item.event { return "event-\(e.id)" }
        if let f = item.futures { return "futures-\(f.id)" }
        if let t = item.tournament { return "tournament-\(t.key)" }
        if let c = item.concept { return "concept-\(c.key)" }
        if let b = item.bundle { return "bundle-\(b.id)" }
        if let c = item.collection { return "collection-\(c.slug)" }
        if let p = item.pairedMetricSet { return "paired-metric-\(p.setId)" }
        return UUID().uuidString
    }

    /// Every dismiss key ONE swipe on a rendered card must suppress (#1773).
    ///
    /// A group card is a single card to the user but N feed items to
    /// `filteredItems`, which filters by item id. Suppressing only the primary
    /// child would let the group immediately re-form from the remaining N-1 —
    /// the card visibly returns and the swipe reads as ignored. A swipe on a
    /// group therefore dismisses the whole group.
    static func dismissKeys(forGroupOf items: [FeedItem]) -> [String] {
        items.map(feedItemId)
    }

    private func itemType(_ item: FeedItem) -> String {
        if item.event != nil { return "event" }
        if item.futures != nil { return "futures" }
        if item.bundle != nil { return "bundle" }
        return item.type
    }

    private func rawItemId(_ item: FeedItem) -> String {
        if let e = item.event { return String(e.id) }
        if let f = item.futures { return String(f.id) }
        if let t = item.tournament { return t.key }
        if let c = item.concept { return c.key }
        if let b = item.bundle { return b.id }
        if let c = item.collection { return c.slug }
        return item.id
    }

    private func itemName(_ item: FeedItem) -> String? {
        if let e = item.event { return "\(e.awayTeam) vs \(e.homeTeam)" }
        if let f = item.futures { return f.name }
        if let t = item.tournament { return t.name }
        if let c = item.concept { return c.name }
        if let b = item.bundle { return b.title }
        if let c = item.collection { return c.name }
        return nil
    }

    static func primaryFeedItem(_ grouped: DiscoverGroupedItem) -> FeedItem? {
        switch grouped {
        case .single(let item): return item
        case .group(_, let items, _, _, _, _): return items.first
        }
    }

    private func primaryItem(_ grouped: DiscoverGroupedItem) -> FeedItem? {
        Self.primaryFeedItem(grouped)
    }

    /// Five-card window ranking after pinning the first three cards, reading a
    /// frozen `DiscoverInteractionProfile` snapshot (#11984 Ruling A: opening,
    /// liking, sharing, or expanding a card mid-session updates the stored
    /// profile for the next pull-to-refresh, never the deck under the reader).
    static func rankFiveCardWindows<Item>(
        _ items: [Item],
        profile: DiscoverInteractionProfile?,
        score: (Item) -> Int,
        category: (Item) -> String
    ) -> [Item] {
        guard items.count > 6 else { return items }

        let pinnedLead = Array(items.prefix(3))
        let rest = Array(items.dropFirst(3))
        var result = pinnedLead
        let windowSize = 5

        for start in stride(from: 0, to: rest.count, by: windowSize) {
            let end = min(start + windowSize, rest.count)
            let window = Array(rest[start..<end])
            let ranked = window.enumerated().sorted { lhs, rhs in
                let leftScore = Double(score(lhs.element)) + (profile?.adjustment(for: category(lhs.element)) ?? 0)
                let rightScore = Double(score(rhs.element)) + (profile?.adjustment(for: category(rhs.element)) ?? 0)
                if abs(leftScore - rightScore) > 0.001 { return leftScore > rightScore }
                return lhs.offset < rhs.offset
            }.map(\.element)
            result.append(contentsOf: ranked)
        }

        return result
    }

    private func applyLocalPersonalization(_ items: [DiscoverGroupedItem]) -> [DiscoverGroupedItem] {
        let profile = orderingProfile ?? interactionProfile
        return Self.rankFiveCardWindows(
            items,
            profile: profile,
            score: { primaryItem($0)?.score ?? 0 },
            category: { primaryItem($0).map(itemCategory) ?? "other" }
        )
    }

    private func recordInteraction(for item: FeedItem, action: NativeDiscoverAction, source: String = "card") {
        let startedWith = feedbackAuthState
        let canLearn = DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: startedWith)
        if canLearn {
            var profile = interactionProfile ?? DiscoverInteractionProfile.load()
            profile.record(
                category: itemCategory(item),
                action: action,
                onSportsCard: DiscoverCollectionFeed.isSportsFeedback(item) { bundle in
                    Self.eligibleBundleItems(bundle).first ?? bundle.items.first
                }
            )
            interactionProfile = profile
            // Only account feedback invalidates personalized ranking (#9644).
            profileVersion &+= 1
        }
        let actionName = Self.interactionActionName(action)
        AnalyticsService.trackDiscoverCardAction(
            action: actionName,
            itemId: itemId(item),
            itemType: itemType(item),
            category: itemCategory(item),
            source: source
        )
        if action == .share {
            let method = source == "copy_link" ? "clipboard" : "native"
            let section = source == "copy_link" ? "discover" : source
            AnalyticsService.trackShareOpened(
                contentType: itemType(item),
                itemId: rawItemId(item),
                method: method,
                itemName: itemName(item),
                sourceSection: section
            )
        }
        Task { @MainActor in
            guard canLearn,
                  DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: feedbackAuthState) else { return }
            let event = DiscoverInteractionEvent(
                action: actionName,
                itemType: itemType(item),
                itemId: rawItemId(item),
                category: itemCategory(item),
                itemName: itemName(item),
                score: item.score,
                rank: nil,
                surface: "native",
                source: source
            )
            _ = try? await APIClient.shared.recordDiscoverInteraction(event)
        }
        NativeDiscoverDebugState.recordInteraction(
            NativeDiscoverDebugInteraction(
                action: actionName,
                itemType: itemType(item),
                itemId: rawItemId(item),
                itemName: itemName(item),
                category: itemCategory(item),
                source: source,
                timestamp: NativeDiscoverDebugState.timestamp()
            )
        )
    }

    private static func interactionActionName(_ action: NativeDiscoverAction) -> String {
        switch action {
        case .detailOpen: return "open"
        case .like: return "like"
        case .likeUndo: return "like_undo"
        case .unlike: return "unlike"
        case .share: return "share"
        case .contextExpand: return "context_expand"
        case .contextCollapse: return "context_collapse"
        }
    }

    private func recordMachineryPreviewInteraction(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract,
        action: NativeDiscoverAction,
        source: String
    ) {
        let startedWith = feedbackAuthState
        let canLearn = DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: startedWith)
        let category = Self.machineryPreviewCategory(for: entry)
        let isSports = DiscoverCategory.sportsFeedbackCategories.contains(category)
            || DiscoverCategory.sportsFeedbackCategories.contains(DiscoverCategory.token(forSport: category))
            || category == "sports"
        if canLearn {
            var profile = interactionProfile ?? DiscoverInteractionProfile.load()
            profile.record(
                category: category,
                action: action,
                onSportsCard: isSports
            )
            interactionProfile = profile
            profileVersion &+= 1
        }
        let actionName = Self.interactionActionName(action)
        let bundleItemId = Self.machineryPreviewDismissKey(slug: card.slug)
        AnalyticsService.trackDiscoverCardAction(
            action: actionName,
            itemId: bundleItemId,
            itemType: "bundle",
            category: category,
            source: source
        )
        Task { @MainActor in
            guard canLearn,
                  DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: feedbackAuthState) else { return }
            let event = DiscoverInteractionEvent(
                action: actionName,
                itemType: "bundle",
                itemId: card.slug,
                category: category,
                itemName: card.title,
                score: 0,
                rank: nil,
                surface: "native",
                source: source
            )
            _ = try? await APIClient.shared.recordDiscoverInteraction(event)
        }
        NativeDiscoverDebugState.recordInteraction(
            NativeDiscoverDebugInteraction(
                action: actionName,
                itemType: "bundle",
                itemId: card.slug,
                itemName: card.title,
                category: category,
                source: source,
                timestamp: NativeDiscoverDebugState.timestamp()
            )
        )
    }

    private func recordChallengeAction(_ actionName: String) {
        let startedWith = feedbackAuthState
        AnalyticsService.trackDiscoverCardAction(
            action: actionName,
            itemId: "daily_challenge",
            itemType: "grid",
            category: "challenge",
            source: "challenge"
        )
        Task { @MainActor in
            guard DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: feedbackAuthState) else { return }
            let event = DiscoverInteractionEvent(
                action: actionName,
                itemType: "grid",
                itemId: "daily_challenge",
                category: "challenge",
                itemName: "Today's Challenge",
                score: 0,
                rank: nil,
                surface: "native",
                source: "challenge"
            )
            _ = try? await APIClient.shared.recordDiscoverInteraction(event)
        }
        NativeDiscoverDebugState.recordInteraction(
            NativeDiscoverDebugInteraction(
                action: actionName,
                itemType: "grid",
                itemId: "daily_challenge",
                itemName: "Today's Challenge",
                category: "challenge",
                source: "challenge",
                timestamp: NativeDiscoverDebugState.timestamp()
            )
        )
    }

    private func trackImpression(for grouped: DiscoverGroupedItem, rank: Int) {
        let startedWith = feedbackAuthState
        guard let item = primaryItem(grouped) else { return }
        let impressionKey = "\(grouped.id)-\(rank)"
        guard !seenImpressions.contains(impressionKey) else { return }
        seenImpressions.insert(impressionKey)
        AnalyticsService.trackDiscoverCardImpression(
            itemId: itemId(item),
            itemType: itemType(item),
            category: itemCategory(item),
            rank: rank,
            score: item.score
        )
        // The rage-shake app-state instrument. `recordVisibleCard` is the sole
        // writer of BOTH `discover_visible_cards` and `discover_current_card`, and
        // until now it had ZERO call sites anywhere in the iOS tree — so every bug
        // report ever filed carried "[]" and "{}" for those two fields, and no
        // report has ever recorded which card was on screen when the user shook the
        // phone. (Its sibling `recordInteraction` has 34 call sites and works.)
        // #1772 — "Discover cards: text too small to read", three words and a
        // screenshot — is the live cost: its own scope section says to pull the app
        // state from report #143 first, and the app state was empty.
        // Wired here rather than at a new site because this is already the deduped
        // once-per-card viewport hook and it computes every field the debug card
        // needs, so the instrument cannot drift away from the analytics it mirrors.
        NativeDiscoverDebugState.recordVisibleCard(
            NativeDiscoverDebugCard(
                itemType: itemType(item),
                itemId: rawItemId(item),
                itemName: itemName(item),
                category: itemCategory(item),
                rank: rank,
                score: item.score
            )
        )
        Task { @MainActor in
            guard DiscoverGuestFeedbackGate.allowsFeedback(startedWith: startedWith, current: feedbackAuthState) else { return }
            let event = DiscoverInteractionEvent(
                action: "impression",
                itemType: itemType(item),
                itemId: rawItemId(item),
                category: itemCategory(item),
                itemName: itemName(item),
                score: item.score,
                rank: rank,
                surface: "native",
                source: "viewport"
            )
            _ = try? await APIClient.shared.recordDiscoverInteraction(event)
        }
    }

    private var filteredItems: [FeedItem] {
        // Compose in the #1221-ruled order: stale first, dismiss-decay second,
        // floor last. Dismiss/cooldown keep graceful fallbacks; the stale gate
        // does NOT — "settled means settled" (L2-191): an all-stale payload must
        // collapse to an honest end state, never restore resolved markets.

        // 0. Sanitize bundles FIRST (C29 P2): recursively admit each bundle's
        // children through the stale gate and rebuild the bundle so every step
        // below — category derivation, dismiss, cooldown, interleave — sees only
        // eligible children and derives category from the first ELIGIBLE child.
        // All-ineligible bundles disappear here, before they can steer a
        // neighbor's cooldown/interleave slot.
        let retained = retainedItemIdsForCurrentPull
        let sanitized = Self.sanitizedFeedItems(vm.items, retainingIds: retained)

        // 1. Drop settled/FINAL rot (resolved futures, completed games, past
        // resolution dates) so a near-coin-flip season-series or a finished game
        // never leads the feed (Queue #238). No all-stale restoration path: if
        // every card is stale, filteredItems empties and the view renders the
        // graceful end state (L2-191 Item 2) instead of resurrecting settled
        // cards or minting a guess slot from them.
        // #11984 Ruling C: cards already admitted in the current sitting stay in
        // place with their settled result until a pull-to-refresh.
        let staleBase = Self.eligibleItems(sanitized, retainingIds: retained)

        // 2. Soft, decaying dismiss (#1221): filter dismissed ids, but if that
        // would shrink the feed below `feedFloor` while more cards exist,
        // backfill the least-recently-dismissed so a heavy dismiss history can't
        // collapse the feed to ~2 cards. Never backfills stale rot — staleBase
        // already excludes it.
        //
        // 3. Category cooldown — a BOUNDED SINK, not a partition (#5951).
        //
        // #1221 floored this stage so it could no longer cut a 50-card page to 3,
        // and that floor worked. What it did not change is that the stage still
        // sorted the page into two blocks: every uncooled card, then the backfill.
        // On a reader who has swiped the categories he follows, the uncooled block
        // is *what he has never touched* — `score(for:)` returns 0 for an unknown
        // category and negative for a cooled one — so the top of his page became
        // UFC / F1 / cycling, every session, for the 14 days the cooldown lives.
        // That is Alex's report of 2026-09-13 verbatim ("consistently entirely
        // UFC/F1/Cycling"), and it compounds instead of self-correcting: the
        // categories he never engages with are the ones the rule keeps promoting.
        //
        // So the stage no longer removes anything and no longer re-blocks the
        // page. It sinks each cooled card `cooldownSinkPositions` places and keeps
        // the server's order otherwise — which is what the profile's own
        // documentation always said a cooldown was ("a downrank the view may
        // honour", never "the card is gone"). #1221's G1 is strictly stronger
        // under this rule than it was under the floor: the client returns the
        // whole page the API sent, so a cooldown cannot starve it at any depth.
        //
        // Stages 2 and 3 are composed inside `personalize` rather than here, for
        // the reason `applyDismissFloor` gives above: the thing that has to be
        // under test is the COMPOSITION the app runs. Two stages that are each
        // green apart can still be wired in the wrong order, or one of them wired
        // out entirely, and no unit test of either one would notice.
        let profile = orderingProfile ?? interactionProfile
        return Self.personalize(
            staleBase,
            dismissedAt: dismissedAt,
            now: Date().timeIntervalSince1970,
            isCooled: { profile?.suppresses(category: itemCategory($0)) ?? false }
        )
    }

    /// The two personalization stages, in the order the app runs them: dismiss
    /// (floored, #1221/#5453) and then the category cooldown sink (#5951).
    ///
    /// The sink runs LAST so that it orders the page the reader actually gets:
    /// the dismiss stage can backfill cards of its own, and a sink computed
    /// before that backfill would not have ranked them. (Reversing the two is
    /// not a way to resurrect a dismissal — the dismiss stage removes by id
    /// whatever order it is handed — so this is an ordering argument, not a
    /// safety one; the battery's M3 records that, measured, rather than leaving
    /// a comment claiming more than the code does.)
    static func personalize(
        _ base: [FeedItem],
        dismissedAt: [String: TimeInterval],
        now: TimeInterval,
        isCooled: (FeedItem) -> Bool
    ) -> [FeedItem] {
        applyCooldownSink(
            to: applyDismissFloor(to: base, dismissedAt: dismissedAt, now: now),
            isCooled: isCooled
        )
    }

    /// How far one cooled card sinks, in card positions (#5951).
    ///
    /// A number, not an ordering: the cooled card goes BEHIND the ten cards that
    /// followed it, not behind every uncooled card on the page. That bound is the
    /// whole fix — an unbounded sink is the partition that produced the
    /// monoculture, and a sink of zero is no personalization at all.
    ///
    /// Ten because the reader's own screen is the unit: a phone shows two to three
    /// Discover cards at a time, so ten positions is three or four flicks — far
    /// enough that "I see less of this" is true, near enough that a cooled
    /// category the server ranked first is still on page one, able to re-earn its
    /// score when the reader taps it (`DiscoverInteractionProfile.record`).
    static let cooldownSinkPositions = 10

    /// The category-cooldown stage, whole (#5951).
    ///
    /// Rank is `served position + sink`, and a tie is broken for the UNCOOLED
    /// card. That tiebreak is not decoration: it is what makes the bound exact
    /// rather than off-by-one — a cooled card sinks behind the next
    /// `cooldownSinkPositions` cards, not behind `n - 1` of them.
    ///
    /// The final `served` comparison is the comparator's total-order obligation
    /// and nothing more: two cards can only share a rank if they differ in
    /// `cooled`, so it is unreachable by construction, and the battery's M7
    /// (which breaks it) is an equivalent mutant, recorded there as such.
    ///
    /// Sinking is RELATIVE, which is the point: a cooled card only moves past
    /// cards that are not sinking with it. A page whose first twenty cards are all
    /// cooled comes back in the server's order — the reader is being served a
    /// category he has cooled because that is what the server ranked highest, and
    /// a client that reordered it anyway would be the #5951 defect wearing the
    /// other sign.
    ///
    /// Removes NOTHING. The floor below (`applyFloor`) exists for the dismiss
    /// stage, which does remove; a sink cannot shrink a page, so it needs no
    /// floor — and the two stages stay separate rather than sharing one helper
    /// whose contract would then have to mean both things.
    static func applyCooldownSink(
        to base: [FeedItem],
        isCooled: (FeedItem) -> Bool
    ) -> [FeedItem] {
        base.enumerated()
            .map { (served: $0.offset, cooled: isCooled($0.element), item: $0.element) }
            .map { (served: $0.served, cooled: $0.cooled, item: $0.item,
                    rank: $0.served + ($0.cooled ? cooldownSinkPositions : 0)) }
            .sorted {
                if $0.rank != $1.rank { return $0.rank < $1.rank }
                if $0.cooled != $1.cooled { return !$0.cooled }
                return $0.served < $1.served
            }
            .map(\.item)
    }

    /// Apply one soft, subtractive client filter without letting it shrink the
    /// rendered feed below `feedFloor` while the API has handed us more (#1221).
    ///
    /// Static + internal so the floor is unit-testable without standing up a
    /// `View`: the two stages that use it are the two that starved the feed, and
    /// "a client filter never empties a healthy page" is the contract, not an
    /// implementation detail of either one.
    ///
    /// - Parameters:
    ///   - keeping: the filter's own verdict — `true` keeps the item outright.
    ///   - backfillPriority: ordering over the REMOVED items when the floor has to
    ///     put some back. Higher comes back first.
    ///   - neverBackfill: items the floor may NOT use to meet itself, however
    ///     short the page runs (#5453). This is the one escape from #1221's
    ///     "a filter never empties a healthy page": a card the reader rejected
    ///     moments ago is not material the page may be rebuilt from, so the
    ///     floor is allowed to come up short and the caller answers for it —
    ///     by asking the server for more, or by rendering the end state.
    ///
    ///     NO DEFAULT, deliberately (#4044): a defaulted exclusion is a call
    ///     site that silently keeps the old reading, and there are two of them.
    ///     The cooldown stage passes `{ _ in false }` and means it — a cooled
    ///     category is a decayed preference, never a fresh rejection.
    static func applyFloor(
        to base: [FeedItem],
        keeping isKept: (FeedItem) -> Bool,
        backfillPriority: (FeedItem) -> Double,
        neverBackfill: (FeedItem) -> Bool
    ) -> [FeedItem] {
        let kept = base.filter(isKept)
        if kept.count >= feedFloor || kept.count == base.count { return kept }
        let backfill = base
            .filter { !isKept($0) && !neverBackfill($0) }
            .sorted { backfillPriority($0) > backfillPriority($1) }
            .prefix(feedFloor - kept.count)
        return kept + backfill
    }

    /// Is this dismissal from the reader's current sitting? (#5453)
    ///
    /// One definition, shared by the floor and by its tests, so a guard cannot
    /// pass against a rule the app does not actually apply. A missing entry is
    /// not a dismissal at all, and a clock that has gone backwards yields a
    /// negative age, which is inside the window — the safe direction here, since
    /// withholding a card from the BACKFILL only ever costs a duplicate the
    /// reader already rejected.
    static func isWithinBackfillGrace(dismissedAt: TimeInterval?, now: TimeInterval) -> Bool {
        guard let dismissedAt else { return false }
        return now - dismissedAt < backfillGraceWindow
    }

    /// The dismiss stage of the presentation pipeline, whole (#1221 + #5453).
    ///
    /// Extracted so the contract under test is the composition the app runs —
    /// the keep rule, the least-recently-dismissed ordering AND the fresh-swipe
    /// exclusion together. Testing the three separately is how a floor that
    /// still recycles this sitting's rejects passes three green tests.
    static func applyDismissFloor(
        to base: [FeedItem],
        dismissedAt: [String: TimeInterval],
        now: TimeInterval
    ) -> [FeedItem] {
        applyFloor(
            to: base,
            keeping: { dismissedAt[feedItemId($0)] == nil },
            // Least-recently-dismissed first: an old swipe has earned its way
            // back before a fresh one has.
            backfillPriority: { -(dismissedAt[feedItemId($0)] ?? 0) },
            // …but a swipe from THIS sitting has not. Without this, the ordering
            // directly above hands the reader his OLDEST reject first, which is
            // the loop he reported: swipe enough cards and "the original one"
            // comes back.
            neverBackfill: {
                isWithinBackfillGrace(dismissedAt: dismissedAt[feedItemId($0)], now: now)
            }
        )
    }

    /// How many cards are still standing after the two gates that can starve the
    /// page — the stale gate and the reader's own dismissals (#5453).
    ///
    /// This is the number the floor is about to be measured against, computed
    /// WITHOUT the backfill, so `hideForSession` can tell "the reader is running
    /// out of material" from "the floor quietly refilled the page for him". It
    /// deliberately re-derives from `vm.items` rather than reading the rendered
    /// list: the rendered list is the thing that used to hide the shortfall.
    static func undismissedEligibleCount(
        in items: [FeedItem],
        dismissedAt: [String: TimeInterval],
        now: Date = Date()
    ) -> Int {
        eligibleItems(sanitizedFeedItems(items, now: now), now: now)
            .filter { dismissedAt[feedItemId($0)] == nil }
            .count
    }

    /// The dismiss store a refresh hands back (#5951).
    ///
    /// `refreshFeed` used to call `dismissedAt.removeAll()`, on the reading that
    /// a refresh should "show a full feed this session". That reading predates
    /// the floor: #1221 exists precisely so a heavy dismiss history can no longer
    /// collapse the page (`applyFloor` backfills to `feedFloor`), so emptying the
    /// store bought nothing the floor does not already buy — and it cost the one
    /// promise the whole ship is about. A reader who swiped six cards away and
    /// pulled down to see what else there was got all six back, on the same
    /// screen, one gesture later.
    ///
    /// Web has never done this: `discover/page.tsx` persists its dismissals "so
    /// anonymous users do not see the same card again after refresh while the
    /// server downrank catches up", and only the paging state resets. The two
    /// surfaces now answer "does a dismissed card stay dismissed" the same way,
    /// which is the client half of #5951 — the server half (a swiped concept or
    /// tournament card stays swiped) suppresses for a signed-in reader, and this
    /// is what holds for an anonymous one, and for a signed-in one in the seconds
    /// before the next build.
    ///
    /// AGES rather than keeps verbatim: the store is a decaying one, and a
    /// refresh is the natural moment to drop what has outlived `dismissTTL` — the
    /// same prune `loadDismissed` does at launch and `saveDismissed` does on
    /// write, so a long-lived session cannot hold a swipe past its 14 days just
    /// by never being relaunched. Pruning is not persisted here: the store on
    /// disk is already written pruned, and a refresh is not a swipe.
    static func dismissStoreAfterRefresh(
        _ store: [String: TimeInterval],
        now: TimeInterval = Date().timeIntervalSince1970
    ) -> [String: TimeInterval] {
        let cutoff = now - dismissTTL
        return store.filter { $0.value >= cutoff }
    }

    /// Memoized presentation (L2-202 / C42 P2). SwiftUI re-evaluates every
    /// computed property read in `body` on each render — scroll (`visibleCount`),
    /// impression tracking (`seenImpressions`), and any unrelated `@State` change
    /// all re-run `body`. Without a memo, each of those rebuilt the entire
    /// sanitize → stale-gate → dismiss → cooldown → interleave → group →
    /// personalize → interleave pipeline over the whole payload on the main actor.
    /// The memo rebuilds only when a semantic input changes; see
    /// `presentationSignature`.
    /// One Discover card, with its identity and its impression/pagination
    /// bookkeeping.
    ///
    /// #3651 — extracted so the single-column path and the multi-column masonry
    /// path build the *same* card from one definition. Two copies of a 220-line
    /// `switch` is how a fix reaches one platform and not the other.
    ///
    /// `idx` stays the card's rank in the whole page, not its position in its
    /// column, so the guess-slot cadence, `trackImpression`'s rank and the
    /// pagination triggers all mean what they meant before the columns existed.
    @ViewBuilder
    private func discoverCard(
        idx: Int,
        gi: DiscoverGroupedItem,
        pageGrouped: [DiscoverGroupedItem],
        totalCount: Int,
        proxy: ScrollViewProxy
    ) -> some View {
        // #7075: every fifth card used to become a "What's the probability?"
        // guess in place. #6445 hid the Higher/Lower experience's advertised
        // entry points and these two were not among them — they navigate
        // nowhere, so the scan that guards that class could not see them, and
        // Alex met two guess cards in one pass down build 15's feed. Switched
        // off, both branches below fall through to the ordinary card: the
        // market, its rank and its swipe handling are untouched.
        let isGuessSlot = ReleaseSurfaces.insertsInlineGuessSlot(at: idx)
        Group {
            // #10090: the card draws its admitted preview; the visibility hooks
            // below keep reading the committed group.
            switch previewed(gi) {
            case .group(let title, let items, let kind, let theme, let sharedQuestion, let collectionRef):
                let groupKey = Self.stableGroupLikeKey(
                    title: title,
                    items: items,
                    kind: kind,
                    theme: theme,
                    collectionRef: collectionRef
                )
                let groupAction = groupLikeAction(
                    title: title,
                    items: items,
                    kind: kind,
                    theme: theme,
                    collectionRef: collectionRef
                )
                // #1773: group cards were the largest of three
                // archetypes rendered with NO swipe wrapper at all
                // (group / tournament / concept — 10 of 30 cards on
                // a measured production feed). They are not "swipe
                // is flaky"; they are swipe-absent by construction,
                // so no like/unlike signal could ever be produced
                // for them and the feed could not learn from a third
                // of what it showed.
                DiscoverGroupedSwipeContainer13668(
                    onSwipeLeft: {
                        if let primary = items.first {
                            recordInteraction(for: primary, action: .unlike, source: "swipe")
                        }
                        hideForSession(ids: Self.dismissKeys(forGroupOf: items))
                    },
                    onSwipeRight: {
                        likeCard(key: groupKey, item: items.first, source: "swipe")
                    },
                    onRequiresSignIn: inviteSignInForFeedback
                ) { tapGuard in
                    Group {
                    if let pairedBundle = (items.first?.bundle?.pairedMetricSet != nil ? items.first?.bundle : nil)
                        ?? vm.items.first(where: { $0.bundle?.pairedMetricSet != nil && $0.bundle?.title == title && $0.bundle?.kind == kind })?.bundle,
                       let pairedSet = pairedBundle.pairedMetricSet,
                       !pairedSet.entries.isEmpty {
                        DiscoverPairedMetricCardView(
                            set: pairedSet,
                            form: PairedMetricPresentation.resolvedForm(for: pairedSet, preferred: pairedBundle.visualForm, cardIndex: idx),
                            containerDestination: collectionRef.map { ($0.slug, $0.name) },
                            onOpenMarket: { marketId in
                                guard tapGuard.allowsTap() else { return }
                                if let primary = items.first {
                                    recordInteraction(for: primary, action: .detailOpen, source: "card")
                                }
                                navigationPath.append(Route.futuresDetail(id: marketId))
                            },
                            onOpenCollection: { slug, name in
                                guard tapGuard.allowsTap() else { return }
                                if let primary = items.first {
                                    recordInteraction(for: primary, action: .detailOpen, source: "card")
                                }
                                navigationPath.append(Route.containerHub(slug: slug, name: name))
                            }
                        )
                    } else if KitCardStandInSwitch366B.isEnabled,
                              kind == "roundup",
                              let roundupBundle = Self.resolveRoundupBundle(
                                  title: title,
                                  collectionRef: collectionRef,
                                  groupItems: items,
                                  feedItems: vm.items
                              ),
                              case .kit(let kitSpec) = KitCardStandInSwitch366B.resolveDiscoverStandIn(
                                  contract: roundupBundle.roundupContract
                              ),
                              let kitView = KitCardView366B(
                                  spec: kitSpec,
                                  onRoute: { kitRoute in
                                      guard tapGuard.allowsTap() else { return }
                                      if let primary = items.first {
                                          recordInteraction(for: primary, action: .detailOpen, source: "card")
                                      }
                                      if let dest = KitCardStandInSwitch366B.resolveRoute(
                                          kitRoute,
                                          fallbackCollectionRef: roundupBundle.roundupCollectionRef ?? collectionRef,
                                          fallbackTitle: roundupBundle.title,
                                          kitCardHeadline: kitSpec.commonHeadline
                                      ) {
                                          navigationPath.append(dest)
                                      }
                                  }
                              ) {
                        kitView
                    } else if kind == "roundup",
                              let roundupBundle = Self.resolveRoundupBundle(
                                  title: title,
                                  collectionRef: collectionRef,
                                  groupItems: items,
                                  feedItems: vm.items
                              ),
                              let machineryCard = roundupBundle.roundupContract?.machineryCard {
                        MachineryDiscoverEntryCardView(
                            card: machineryCard,
                            pairedMetricSet: roundupBundle.roundupContract?.pairedMetricSet ?? roundupBundle.pairedMetricSet,
                            proposalControls: proposalControls(for: machineryCard, bundle: roundupBundle),
                            onOpenContainer: { slug, name in
                                guard tapGuard.allowsTap() else { return }
                                if let primary = items.first {
                                    recordInteraction(for: primary, action: .detailOpen, source: "card")
                                }
                                navigationPath.append(Route.containerHub(slug: slug, name: name))
                            },
                            onOpenMarket: { marketId in
                                guard tapGuard.allowsTap() else { return }
                                if let primary = items.first {
                                    recordInteraction(for: primary, action: .detailOpen, source: "card")
                                }
                                navigationPath.append(Route.futuresDetail(id: marketId))
                            }
                        )
                    } else if kind == "roundup",
                              let roundupBundle = Self.resolveRoundupBundle(
                                  title: title,
                                  collectionRef: collectionRef,
                                  groupItems: items,
                                  feedItems: vm.items
                              ),
                              let roundupRef = roundupBundle.roundupCollectionRef,
                              let roundupModel = DiscoverRoundupCardModel.build(
                                  title: roundupBundle.title,
                                  contract: roundupBundle.roundupContract,
                                  fallbackKicker: (roundupBundle.roundupContract?.hasUnknownLookFallback == true || roundupBundle.roundupContract?.kitCard != nil) ? roundupRef.name : nil,
                                  fallbackFooter: (roundupBundle.roundupContract?.hasUnknownLookFallback == true || roundupBundle.roundupContract?.kitCard != nil) ? DiscoverRoundupCardModel.fallbackFooter(for: roundupRef) : nil,
                                  allowFlexibleRowCount: (roundupBundle.roundupContract?.hasUnknownLookFallback == true || roundupBundle.roundupContract?.kitCard != nil)
                              ) {
                        DiscoverRoundupCardView(
                            model: roundupModel,
                            collectionRef: roundupRef,
                            onOpenCollection: { dest in
                                guard tapGuard.allowsTap() else { return }
                                if let primary = items.first {
                                    recordInteraction(for: primary, action: .detailOpen, source: "card")
                                }
                                navigationPath.append(DiscoverGroupRows.collectionRoute(for: dest))
                            }
                        )
                    } else {
                        let sourceBundle = Self.resolveGroupBundle(
                            title: title,
                            kind: kind,
                            theme: theme,
                            collectionRef: collectionRef,
                            groupItems: items,
                            feedItems: vm.items
                        )
                        NativeGroupCard(title: title, items: items, kind: kind, theme: theme, sharedQuestion: sharedQuestion, collectionRef: collectionRef, navigationPath: $navigationPath)
                            .environment(
                                \.discoverGroupOnOpenCollection13094,
                                {
                                    if let primary = items.first {
                                        recordInteraction(for: primary, action: .detailOpen, source: "card")
                                    }
                                }
                            )
                            .environment(
                                \.discoverGroupBundleArt12840,
                                DiscoverBundleArtContext12840(
                                    imageUrl: sourceBundle?.imageUrl,
                                    imagePresentation: sourceBundle?.imagePresentation,
                                    imageMonogram: sourceBundle?.imageMonogram
                                )
                            )
                    }
                    }
                    .environment(\.discoverCardLikeAction420D, groupAction)
                }
                .contextMenu {
                    discoverGroupCardMenu(
                        title: title,
                        items: items,
                        kind: kind,
                        theme: theme,
                        collectionRef: collectionRef
                    )
                }
            case .single(let item):
                let singleAction = likeAction(for: item)
                if let pairedSet = item.pairedMetricSet, !pairedSet.entries.isEmpty {
                    DiscoverGroupedSwipeContainer13668(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) { tapGuard in
                        DiscoverPairedMetricCardView(
                            set: pairedSet,
                            form: PairedMetricPresentation.resolvedForm(for: pairedSet, preferred: item.visualForm, cardIndex: idx),
                            containerDestination: (item.bundle?.themeCollectionRef ?? item.bundle?.roundupCollectionRef).map { ($0.slug, $0.name) },
                            onOpenMarket: { marketId in
                                guard tapGuard.allowsTap() else { return }
                                recordInteraction(for: item, action: .detailOpen, source: "card")
                                navigationPath.append(Route.futuresDetail(id: marketId))
                            },
                            onOpenCollection: { slug, name in
                                guard tapGuard.allowsTap() else { return }
                                recordInteraction(for: item, action: .detailOpen, source: "card")
                                navigationPath.append(Route.containerHub(slug: slug, name: name))
                            }
                        )
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "collection", let entry = DiscoverCollectionFeed.entry(for: item.collection) {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        DiscoverCollectionCard(entry: entry, navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if isGuessSlot, item.type == "futures", let f = item.futures,
                   f.discoverCard?.suggestedFormat != "threshold_heatmap",
                   f.discoverCard?.suggestedFormat != "outcome_distribution",
                   f.discoverCard?.suggestedFormat != "cross_source_comparison",
                   f.status != "closed", f.status != "resolved",
                   let leaderProbability = f.topOutcomes?.first?.probability,
                   leaderProbability < 0.95 {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        NativeGuessCard(data: f, onNextQuestion: { scrollToNextGuessGrouped(proxy: proxy, after: idx, in: pageGrouped) }, onGuessCompleted: { incrementDaily() })
                            .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                } else if isGuessSlot, item.type == "event", let e = item.event, e.currentOdds?.homeProbability != nil,
                          !EventState.isFinished(e.status) {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        NativeGuessCard(event: e, onNextQuestion: { scrollToNextGuessGrouped(proxy: proxy, after: idx, in: pageGrouped) }, onGuessCompleted: { incrementDaily() })
                            .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                } else if item.type == "event", let e = item.event {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        NativeEventDiscoverCard(event: e, feedContext: item.contextSummary ?? item.reason ?? item.headline, expandedContext: item.reason ?? item.headline, navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        }, onContextExpand: {
                            recordInteraction(for: item, action: .contextExpand, source: "context")
                        }, onContextCollapse: {
                            recordInteraction(for: item, action: .contextCollapse, source: "context")
                        }, onShare: {
                            recordInteraction(for: item, action: .share, source: ShareSurface.discoverCard.rawValue)
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "futures", let f = item.futures,
                          !f.isProbabilityWithheld,
                          !DiscoverPriceRefresh.marketIsResolved(f),
                          f.discoverCard?.suggestedFormat == "threshold_heatmap",
                          (f.discoverCard?.thresholdPoints ?? []).filter({ $0.probability != nil }).count >= 2 {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        HeatMapCardView(data: f, navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "futures", let f = item.futures,
                          !f.isProbabilityWithheld,
                          !DiscoverPriceRefresh.marketIsResolved(f),
                          f.discoverCard?.suggestedFormat == "outcome_distribution",
                          (f.discoverCard?.distributionOutcomes ?? []).filter({ $0.probability != nil }).count >= 4 {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        DistributionCardView(data: f, navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "futures", let f = item.futures,
                          !f.isProbabilityWithheld,
                          !DiscoverPriceRefresh.marketIsResolved(f),
                          (f.discoverCard?.suggestedFormat == "cross_source_comparison"
                           || (f.topOutcomes?.count ?? 0) >= 4) {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        ComparisonCardView(data: f, navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "futures", let f = item.futures {
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        // #4265 — one caption chain with web (`feedContextSnippet`),
                        // and `""` counts as absent. `??` did not: the wire sends
                        // `context_summary: ""` on ~20% of futures cards, which won
                        // the old chain outright and left three cards in the
                        // 2026-09-09 edition captioned on web and blank in the app.
                        NativeFuturesDiscoverCard(data: f, feedContext: DiscoverCaption.feedCaption(contextSummary: item.contextSummary, headline: item.headline, reason: item.reason, hookDescription: f.hookDescription), expandedContext: DiscoverCaption.firstMeaningful([f.hookDescription, item.reason, item.headline]), navigationPath: $navigationPath, onOpen: {
                            recordInteraction(for: item, action: .detailOpen, source: "card")
                        }, onContextExpand: {
                            recordInteraction(for: item, action: .contextExpand, source: "context")
                        }, onContextCollapse: {
                            recordInteraction(for: item, action: .contextCollapse, source: "context")
                        }, onShare: {
                            recordInteraction(for: item, action: .share, source: ShareSurface.discoverCard.rawValue)
                        })
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "tournament", let t = item.tournament {
                    // #1773: was rendered bare — no swipe wrapper.
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        NativeTournamentDiscoverCard(
                            data: t,
                            feedContext: item.contextSummary ?? item.reason ?? item.headline,
                            navigationPath: $navigationPath
                        )
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                } else if item.type == "concept", let c = item.concept {
                    // L2-179: event-concept marquee card (Tour de France,
                    // World Cup, UFC card). Previously dropped at decode; now
                    // rendered so the marquee finally appears on device.
                    // #1773: was rendered bare — no swipe wrapper.
                    SwipeToDismiss(
                        onSwipeLeft: {
                            recordInteraction(for: item, action: .unlike, source: "swipe")
                            hideForSession(itemId(item))
                        },
                        onSwipeRight: {
                            likeCard(key: singleAction.itemKey, item: item, source: "swipe")
                        },
                        onRequiresSignIn: inviteSignInForFeedback
                    ) {
                        NativeConceptDiscoverCard(
                            data: c,
                            headline: item.headline,
                            feedContext: item.contextSummary ?? item.reason ?? item.headline,
                            navigationPath: $navigationPath,
                            onOpen: {
                                recordInteraction(for: item, action: .detailOpen, source: "card")
                            }
                        )
                        .environment(\.discoverCardLikeAction420D, singleAction)
                    }
                    .contextMenu { discoverCardMenu(item) }
                }
            }
        }
        .modifier(ConditionalScrollAnchorModifier(anchorId: isGuessSlot ? gi.id : nil))
        .onDisappear { vm.setPriceCardsVisible(owner: gi.id, cards: [], visible: false) }
        .onChange(of: DiscoverPriceRefresh.leaves(gi.priceCards).map(\.id)) { _, _ in
            vm.updateVisiblePriceCards(owner: gi.id, cards: gi.priceCards)
        }
        .onAppear {
            switch gi {
            case .single(let item): vm.setPriceCardsVisible(owner: gi.id, cards: [item], visible: true)
            case .group(_, let members, _, _, _, _): vm.setPriceCardsVisible(owner: gi.id, cards: members, visible: true)
            }
            // The first eligible card actually on screen → the
            // true first-render milestone, once per generation
            // (L2-206 Item 3 / L2-212 Item 2). Acknowledgement is
            // ALSO driven by `.onChange(of: vm.firstRenderGeneration)`
            // below so a retained same-card-ID refresh (SwiftUI
            // would not re-fire this `onAppear`) still emits its new
            // generation — this call is the cold-first-paint path,
            // not the sole trigger (the C76 `onappear_refire_assumption`
            // fix). The shared once-per-generation guard prevents any
            // double emit.
            if idx == 0 { emitFirstRenderIfNeeded() }
            trackImpression(for: gi, rank: idx + 1)
            if idx == Self.prefetchTriggerIndex(pageCount: pageGrouped.count, lookahead: 3),
               visibleCount < totalCount {
                visibleCount += 20
            }
            if idx == Self.prefetchTriggerIndex(pageCount: pageGrouped.count, lookahead: 5) {
                Task { await vm.loadMoreIfNeeded() }
            }
        }
    }

    /// #10090 — `gi` as drawn: each card with its admitted venue move overlaid
    /// (`DiscoverViewModel.previewed`). Never fed back into the presentation memo.
    private func previewed(_ gi: DiscoverGroupedItem) -> DiscoverGroupedItem {
        guard !vm.cardPreviews.isEmpty else { return gi }
        switch gi {
        case .single(let item):
            return .single(vm.previewed(item))
        case .group(let title, let items, let kind, let theme, let sharedQuestion, let collectionRef):
            return .group(title: title, items: items.map { vm.previewed($0) }, kind: kind, theme: theme,
                          sharedQuestion: sharedQuestion, collectionRef: collectionRef)
        }
    }

    private var groupedPresentation: GroupedPresentation {
        presentationCache.resolve(signature: presentationSignature) {
            buildGroupedItems()
        }
    }

    private var groupedItems: [DiscoverGroupedItem] { groupedPresentation.items }

    /// SHOWABLE-1 G1's own number, drawn for the camera (#3157).
    ///
    /// The gate is "Discover shows the feed the API sends (≥28 cards)", and a
    /// screenshot of a page that looks populated does not settle a count — the
    /// defect #1221 fixed was a page of 3 cards under a server page of 50, and
    /// on a clean install it is invisible. So the rig photographs both halves:
    /// SERVED is what the view model retained after decoding, DRAWN is what the
    /// subtractive client filters left for the grid. G1 is green when DRAWN
    /// clears the floor under a heavily cooled profile, and only that number
    /// proves it.
    ///
    /// Nothing is drawn unless `-launch_debug_counts` was passed, so this is
    /// invisible to every reader. `groupedItems` is the memo the grid itself
    /// reads, not a second pipeline: a badge that computed its own answer could
    /// agree with itself while the screen disagreed.
    @ViewBuilder
    private var debugCountsBadge: some View {
        if LaunchRig.showsDebugCounts() {
            // FEED is `vm.itemsVersion` (one bump per `items` reassign) and
            // PULLS is `rigRefreshCount` (one bump per pull-to-refresh). The two
            // are NOT redundant and the difference is the point: FEED can sit
            // still through a refresh that reloaded identical cards, so only
            // PULLS answers "did the reader's gesture reach the closure". See
            // `rigRefreshCount` for the three witnesses that turned out blind.
            //
            // All four are drawn from one render, so a reader of the photograph
            // cannot pair one refresh's version with another's count.
            // OUTCOME is the last refresh's `load()` verdict (#7170) — the field
            // that turns "FEED did not move" from a symptom into a named terminal.
            // Read by its own token like every other field, so its position here
            // is not load-bearing.
            // RIG is how many cards the changed-response affordance will withhold
            // from the NEXT publication (#7074), and it is what stops a journey
            // reading an UNARMED rig as "the feed did not change" — the product
            // verdict, produced by an instrument that never ran the experiment.
            // 0 in every shipping build and for every reader.
            Text("SERVED \(vm.items.count) · DRAWN \(groupedItems.count) · FEED \(vm.itemsVersion) · PULLS \(rigRefreshCount) · OUTCOME \(Self.rigOutcomeWord(rigLastLoadOutcome)) · RIG \(vm.rigChangedRefreshDropArmed)")
                .font(.system(size: 13, weight: .bold).monospacedDigit())
                .foregroundStyle(.white)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(Capsule().fill(Color.black.opacity(0.82)))
                .padding(.bottom, 10)
                .accessibilityIdentifier("discover-debug-counts")
        }
    }

    #if DEBUG
    /// #9648: names the fixed deck on every frame of a fixed-feed launch, and
    /// carries the read-only receipt (fixture hash, seed, signed-in, rendered
    /// order with each card's profile adjustment, the four raw local stores) as
    /// its accessibility value for the journey to read. Absent unless
    /// `-launch_fixed_feed` was passed, and absent from Release builds.
    @ViewBuilder
    private var fixedFeedReceiptBadge: some View {
        if let launch = FixedDiscoverFeedReceipt.launch {
            let rendered = groupedItems.map { grouped -> FixedDiscoverFeedReceipt.RenderedCard in
                let item = primaryItem(grouped)
                let category = item.map(itemCategory) ?? ""
                return FixedDiscoverFeedReceipt.RenderedCard(
                    id: grouped.id,
                    category: category,
                    score: item?.score ?? 0,
                    adjustment: interactionProfile?.adjustment(for: category) ?? 0)
            }
            let signedIn: Bool = { if case .signedIn = feedbackAuthState { return true }; return false }()
            let receipt = FixedDiscoverFeedReceipt.json(
                launch: launch,
                signedIn: signedIn,
                served: vm.items.count,
                eligible: Self.eligibleItems(Self.sanitizedFeedItems(vm.items)).count,
                rendered: rendered)
            let word: String = {
                switch launch.fixture {
                case .success(let f): return "FIXTURE \(f.sha256.prefix(8)) · \(f.cards) CARDS · DEBUG"
                case .failure(let failure): return "FIXTURE FAILED · \(failure)"
                }
            }()
            VStack(alignment: .leading, spacing: 4) {
                Text(word)
                    .font(.system(size: 9, weight: .bold).monospacedDigit())
                    .foregroundStyle(.white)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(Color.black.opacity(0.7)))
                    .padding(.leading, 6)
                    .allowsHitTesting(false)
                    .accessibilityIdentifier("discover-fixed-feed-receipt")
                    .accessibilityValue(receipt)
                if let restored = FixedDiscoverRestoredDeck.active {
                    restoredDeckControls(restored)
                }
            }
        }
    }

    /// #10399: the explicit release of the held first response, and the ordered
    /// log as its own element. The log is written off the main actor, so it is
    /// re-read on a short timeline rather than waiting for the next body pass.
    @ViewBuilder
    private func restoredDeckControls(_ restored: FixedDiscoverRestoredDeck) -> some View {
        TimelineView(.periodic(from: .now, by: 0.5)) { _ in
            let text: String = {
                guard let data = try? JSONSerialization.data(
                    withJSONObject: restored.snapshot(), options: [.sortedKeys])
                else { return "{}" }
                return String(decoding: data, as: UTF8.self)
            }()
            Button("RELEASE FRESH · DEBUG") { restored.release() }
                .font(.system(size: 9, weight: .bold))
                .foregroundStyle(.white)
                .padding(.horizontal, 6)
                .padding(.vertical, 3)
                .background(Capsule().fill(Color.red.opacity(0.8)))
                .padding(.leading, 6)
                .accessibilityIdentifier("discover-restored-deck-release")
                .accessibilityValue(text)
        }
    }
    #endif

    /// One badge-safe word per `load()` terminal (#7170).
    ///
    /// Pure and `static` so the badge's vocabulary can be pinned by a unit test
    /// rather than by reading a `@ViewBuilder` — and separate from the enum's own
    /// `description` on purpose: the badge is parsed field-by-field on a `·`
    /// separator, so a word here may never contain one. `none` (rather than an
    /// empty string) keeps the field present before the first refresh, because a
    /// field that disappears reads to a parser exactly like a build that never had
    /// it.
    static func rigOutcomeWord(_ outcome: DiscoverLoadOutcome?) -> String {
        switch outcome {
        case .none: return "none"
        case .published: return "published"
        case .failed: return "failed"
        case .superseded: return "superseded"
        case .cancelled: return "cancelled"
        }
    }

    /// Cheap signature of every input the presentation actually depends on. Any
    /// change here rebuilds `groupedItems` exactly once; anything NOT here (scroll
    /// position, impression set, daily-guess count, sheet flags…) reuses the memo.
    ///   • `vm.itemsVersion` — feed content: cold load, cache seed, pull-to-refresh,
    ///     account switch, and pagination merge all reassign `items` (monotonic bump),
    ///     so this alone covers refresh, pagination, and account/session change.
    ///   • `dismissVersion` — the decaying dismiss store (swipe / context-menu
    ///     "less like this" / refresh clear) that `filteredItems` reads.
    ///   • `profileVersion` — the interaction profile driving category cooldown
    ///     suppression and local personalization ranking (the app has no separate
    ///     preference/filter surface on this screen; these two are its inputs).
    ///   • `Self.staleBucket()` — a coarse wall-clock bucket so the lifecycle stale
    ///     gate re-evaluates on a bounded cadence (e.g. after backgrounding) without
    ///     rebuilding on every body pass. A card can outlive its stale threshold by
    ///     at most one bucket, far tighter than the reload cadence.
    ///   • `vm.acceptedSeatedEdition` — #5105: which served-section record the
    ///     grouping is split by. It changes only beside an `items` reassign, but
    ///     naming it keeps a record change from ever reusing a flat memo.
    private var presentationSignature: String {
        "\(vm.itemsVersion)|\(dismissVersion)|\(orderingProfileVersion)|\(pullEpoch)|\(firstRunPrefsVersion)|\(vm.acceptedSeatedEdition ?? "")"
    }

    /// Cards already admitted in the current sitting since the last pull-to-refresh
    /// (#11984 Ruling C). When a pull-to-refresh or account switch bumps
    /// `pullEpoch`, this returns `[]` so the refreshed deck is evaluated fresh.
    private var retainedItemIdsForCurrentPull: Set<String> {
        Self.retainedItemIds(from: presentationCache, pullEpoch: pullEpoch)
            .union(vm.absentSeatedItemIds)
    }

    static func retainedItemIds(
        from cache: MemoizedPresentation<GroupedPresentation>,
        pullEpoch: Int
    ) -> Set<String> {
        guard let cached = cache.cachedValue, cached.pullEpoch == pullEpoch else {
            return []
        }
        return cached.admittedIds
    }

    static func evaluatePresentationRetention(
        _ items: [FeedItem],
        in cache: MemoizedPresentation<GroupedPresentation>,
        signature: String,
        pullEpoch: Int,
        now: Date = Date()
    ) -> [FeedItem] {
        _ = cache.resolve(signature: signature) {
            let retained = retainedItemIds(from: cache, pullEpoch: pullEpoch)
            let sanitized = sanitizedFeedItems(items, now: now, retainingIds: retained)
            let eligible = eligibleItems(sanitized, now: now, retainingIds: retained)
            let admitted = retained.union(admittedItemIds(in: eligible))
            return GroupedPresentation(
                items: eligible.map { .single($0) },
                continuationStart: nil,
                admittedIds: admitted,
                pullEpoch: pullEpoch
            )
        }
        let retained = retainedItemIds(from: cache, pullEpoch: pullEpoch)
        return eligibleItems(
            sanitizedFeedItems(items, now: now, retainingIds: retained),
            now: now,
            retainingIds: retained
        )
    }

    /// The memoized grouped feed, plus (#5105) the index where its continuation
    /// begins. The boundary is produced BY the grouping, never re-derived from a
    /// grouped card afterwards: a bundle's lead is one of its children, which the
    /// server never placed, so reading it back would misplace the heading.
    struct GroupedPresentation {
        let items: [DiscoverGroupedItem]
        /// Nil = no section to draw (legacy deck, or no continuation card survived).
        let continuationStart: Int?
        let admittedIds: Set<String>
        let pullEpoch: Int
        let dismissVersion: Int
        /// Every `feedItemId` present in the raw `vm.items` snapshot that built or
        /// incrementally extended this presentation, so automatic pagination and
        /// non-reordering reconciles freeze already-drawn cards and only group
        /// newly arrived items (#11984 Path 3).
        let sourceItemIds: Set<String>

        init(
            items: [DiscoverGroupedItem],
            continuationStart: Int?,
            admittedIds: Set<String>,
            pullEpoch: Int,
            dismissVersion: Int = 0,
            sourceItemIds: Set<String> = []
        ) {
            self.items = items
            self.continuationStart = continuationStart
            self.admittedIds = admittedIds
            self.pullEpoch = pullEpoch
            self.dismissVersion = dismissVersion
            self.sourceItemIds = sourceItemIds
        }
    }

    private func buildGroupedItems() -> GroupedPresentation {
        Self.resolveGroupedPresentation(
            rawItems: vm.items,
            cached: presentationCache.cachedValue,
            pullEpoch: pullEpoch,
            dismissVersion: dismissVersion,
            dismissedAt: dismissedAt,
            profile: orderingProfile ?? interactionProfile,
            firstRunPreferences: firstRunPreferences,
            absentSeatedIds: vm.absentSeatedItemIds,
            sectionOf: vm.seatedSection(of:)
        )
    }

    /// #11984 Path 3: pure grouped-presentation resolver.
    ///
    /// When `cached` comes from the same `pullEpoch` and `dismissVersion` and is
    /// non-empty, every already-drawn card in `cached.items` keeps its exact seat,
    /// `.single`/`.group` shape, and `continuationStart`, with its `FeedItem`
    /// payloads refreshed in place from `rawItems`. Only newly arrived items
    /// (`!cached.sourceItemIds.contains(feedItemId($0))`) are filtered, spaced,
    /// grouped among themselves, and appended below. On initial load, swipe
    /// dismissal (`dismissVersion` bump), or pull-to-refresh (`pullEpoch` bump),
    /// the deck is built cleanly across the full eligible input.
    static func resolveGroupedPresentation(
        rawItems: [FeedItem],
        cached: GroupedPresentation?,
        pullEpoch: Int,
        dismissVersion: Int,
        dismissedAt: [String: TimeInterval],
        profile: DiscoverInteractionProfile?,
        firstRunPreferences: FirstRunPreferences212A = .empty,
        now: Date = Date(),
        absentSeatedIds: Set<String> = [],
        sectionOf: (FeedItem) -> FeedSection? = { _ in nil }
    ) -> GroupedPresentation {
        let nowEpoch = now.timeIntervalSince1970
        if let cached,
           !cached.items.isEmpty,
           cached.pullEpoch == pullEpoch,
           cached.dismissVersion == dismissVersion {
            let refreshedPrefix = refreshFrozenPrefix(cached.items, from: rawItems)
            let allSourceIds = cached.sourceItemIds.union(rawItems.map(feedItemId))
            let deltaRaw = rawItems.filter { !cached.sourceItemIds.contains(feedItemId($0)) }
            guard !deltaRaw.isEmpty else {
                return GroupedPresentation(
                    items: refreshedPrefix,
                    continuationStart: cached.continuationStart,
                    admittedIds: cached.admittedIds,
                    pullEpoch: pullEpoch,
                    dismissVersion: dismissVersion,
                    sourceItemIds: allSourceIds
                )
            }

            let sanitizedDelta = sanitizedFeedItems(deltaRaw, now: now, retainingIds: cached.admittedIds)
            let eligibleDelta = eligibleItems(sanitizedDelta, now: now, retainingIds: cached.admittedIds)
            let deltaDismissFiltered: [FeedItem]
            if refreshedPrefix.count >= feedFloor {
                let cutoff = nowEpoch - dismissTTL
                deltaDismissFiltered = eligibleDelta.filter { item in
                    guard let ts = dismissedAt[feedItemId(item)] else { return true }
                    return ts < cutoff
                }
            } else {
                deltaDismissFiltered = applyDismissFloor(to: eligibleDelta, dismissedAt: dismissedAt, now: nowEpoch)
            }
            let deltaFiltered = applyCooldownSink(
                to: deltaDismissFiltered,
                isCooled: { profile?.suppresses(category: classifyItemCategory($0)) ?? false }
            )
            let admitted = cached.admittedIds.union(admittedItemIds(in: deltaFiltered))
            guard !deltaFiltered.isEmpty else {
                return GroupedPresentation(
                    items: refreshedPrefix,
                    continuationStart: cached.continuationStart,
                    admittedIds: admitted,
                    pullEpoch: pullEpoch,
                    dismissVersion: dismissVersion,
                    sourceItemIds: allSourceIds
                )
            }

            let existingGroupIds = Set(refreshedPrefix.map(\.id))
            let remainingFloor = max(0, groupExpansionFloor - refreshedPrefix.count)

            if cached.continuationStart == nil,
               refreshedPrefix.compactMap(primaryFeedItem).allSatisfy({ sectionOf($0) == .opening }),
               let sections = partitionBySection(deltaFiltered, section: sectionOf),
               !sections.continuation.isEmpty {
                let deltaOpening = groupRelatedItems(
                    spaceItems(sections.opening),
                    retainingIds: admitted,
                    excludingGroupIds: existingGroupIds
                )
                let usedIds = existingGroupIds.union(deltaOpening.map(\.id))
                let deltaContinuation = groupRelatedItems(
                    spaceItems(sections.continuation),
                    retainingIds: admitted,
                    excludingGroupIds: usedIds
                )
                var deltaBoundary = deltaOpening.count
                let flooredDelta = enforceGroupFloorTarget(
                    deltaOpening + deltaContinuation,
                    floor: remainingFloor,
                    boundary: &deltaBoundary
                )
                let openingAppended = spaceGrouped(personalizeGrouped(Array(flooredDelta[..<deltaBoundary]), profile: profile))
                let continuationAppended = spaceGrouped(personalizeGrouped(Array(flooredDelta[deltaBoundary...]), profile: profile))
                let seatedOpening = DiscoverPageTeamSeat11985.seatItems(
                    refreshedPrefix + openingAppended,
                    now: now,
                    frozenPrefixCount: refreshedPrefix.count
                )
                let seatedContinuation = DiscoverPageTeamSeat11985.seatItems(
                    continuationAppended,
                    now: now
                )
                return GroupedPresentation(
                    items: seatedOpening + seatedContinuation,
                    continuationStart: seatedOpening.count,
                    admittedIds: admitted,
                    pullEpoch: pullEpoch,
                    dismissVersion: dismissVersion,
                    sourceItemIds: allSourceIds
                )
            }

            var unused = 0
            let deltaGrouped = spaceGrouped(
                personalizeGrouped(
                    enforceGroupFloorTarget(
                        groupRelatedItems(
                            spaceItems(deltaFiltered),
                            retainingIds: admitted,
                            excludingGroupIds: existingGroupIds
                        ),
                        floor: remainingFloor,
                        boundary: &unused
                    ),
                    profile: profile
                )
            )
            let seatedIncremental = DiscoverPageTeamSeat11985.seatItems(
                refreshedPrefix + deltaGrouped,
                now: now,
                frozenPrefixCount: refreshedPrefix.count
            )
            return GroupedPresentation(
                items: seatedIncremental,
                continuationStart: cached.continuationStart,
                admittedIds: admitted,
                pullEpoch: pullEpoch,
                dismissVersion: dismissVersion,
                sourceItemIds: allSourceIds
            )
        }

        let retained: Set<String> = {
            guard let cached, cached.pullEpoch == pullEpoch else { return absentSeatedIds }
            return cached.admittedIds.union(absentSeatedIds)
        }()
        let sanitized = sanitizedFeedItems(rawItems, now: now, retainingIds: retained)
        let staleBase = eligibleItems(sanitized, now: now, retainingIds: retained)
        let filtered = personalize(
            staleBase,
            dismissedAt: dismissedAt,
            now: nowEpoch,
            isCooled: { profile?.suppresses(category: classifyItemCategory($0)) ?? false }
        )
        let admitted = retained.union(admittedItemIds(in: filtered))
        let allSourceIds = Set(rawItems.map(feedItemId))

        // #5105: every filter and fallback above stayed GLOBAL (dismiss floor,
        // cooldown sink, stale gate). With an accepted seated edition the
        // admitted cards are then split by the section the server served them
        // in, and spacing, futures grouping and personalization run inside each
        // section — so a shared group prefix can never merge cards across the
        // heading. A card the edition never placed cannot be guessed into a
        // section, so the list is shown whole rather than split on a guess.
        if let sections = partitionBySection(filtered, section: sectionOf),
           !sections.continuation.isEmpty {
            let opening = groupRelatedItems(spaceItems(sections.opening), retainingIds: retained)
            var boundary = opening.count
            let floored = enforceGroupFloorTarget(
                opening + groupRelatedItems(spaceItems(sections.continuation), retainingIds: retained),
                floor: groupExpansionFloor,
                boundary: &boundary
            )
            let openingItems = DiscoverPageTeamSeat11985.seatItems(
                spaceGrouped(personalizeGrouped(Array(floored[..<boundary]), profile: profile)),
                now: now
            )
            let continuationItems = DiscoverPageTeamSeat11985.seatItems(
                spaceGrouped(personalizeGrouped(Array(floored[boundary...]), profile: profile)),
                now: now
            )
            if firstRunPreferences.isBoostActive(now: now) {
                let combined = openingItems + continuationItems
                let boosted = FirstRunDiscoverBoost212A.promotePreferredItems(
                    combined,
                    preferences: firstRunPreferences,
                    now: now,
                    kindOf: { grouped in
                        FirstRunDiscoverBoost212A.categoryGroup(groupedCategoryStatic(grouped).lowercased())
                    }
                ) { grouped, prefs in
                    guard let item = primaryFeedItem(grouped) else { return false }
                    return FirstRunDiscoverBoost212A.itemMatches(
                        item,
                        category: groupedCategoryStatic(grouped),
                        preferences: prefs
                    )
                }
                let nextContinuationStart: Int? = openingItems.count < boosted.count ? openingItems.count : nil
                return GroupedPresentation(
                    items: boosted,
                    continuationStart: nextContinuationStart,
                    admittedIds: admitted,
                    pullEpoch: pullEpoch,
                    dismissVersion: dismissVersion,
                    sourceItemIds: allSourceIds
                )
            }
            return GroupedPresentation(
                items: openingItems + continuationItems,
                continuationStart: openingItems.count,
                admittedIds: admitted,
                pullEpoch: pullEpoch,
                dismissVersion: dismissVersion,
                sourceItemIds: allSourceIds
            )
        }
        var unused = 0
        let baseFullItems = DiscoverPageTeamSeat11985.seatItems(
            spaceGrouped(
                personalizeGrouped(
                    enforceGroupFloorTarget(
                        groupRelatedItems(spaceItems(filtered), retainingIds: retained),
                        floor: groupExpansionFloor,
                        boundary: &unused
                    ),
                    profile: profile
                )
            ),
            now: now
        )
        let fullItems: [DiscoverGroupedItem]
        if !firstRunPreferences.isBoostActive(now: now) {
            fullItems = baseFullItems
        } else {
            fullItems = FirstRunDiscoverBoost212A.promotePreferredItems(
                baseFullItems,
                preferences: firstRunPreferences,
                now: now,
                kindOf: { grouped in
                    FirstRunDiscoverBoost212A.categoryGroup(groupedCategoryStatic(grouped).lowercased())
                }
            ) { grouped, prefs in
                guard let item = primaryFeedItem(grouped) else { return false }
                return FirstRunDiscoverBoost212A.itemMatches(
                    item,
                    category: groupedCategoryStatic(grouped),
                    preferences: prefs
                )
            }
        }
        return GroupedPresentation(
            items: fullItems,
            continuationStart: nil,
            admittedIds: admitted,
            pullEpoch: pullEpoch,
            dismissVersion: dismissVersion,
            sourceItemIds: allSourceIds
        )
    }

    private static func refreshFrozenPrefix(
        _ prefix: [DiscoverGroupedItem],
        from rawItems: [FeedItem]
    ) -> [DiscoverGroupedItem] {
        var latestById: [String: FeedItem] = [:]
        var latestLeafById: [String: FeedItem] = [:]
        for item in rawItems {
            latestById[feedItemId(item)] = item
            if let bundle = item.bundle {
                for child in bundle.items {
                    latestLeafById[feedItemId(child)] = child
                }
            }
        }
        return prefix.map { gi in
            switch gi {
            case .single(let old):
                let id = feedItemId(old)
                return .single(latestById[id] ?? latestLeafById[id] ?? old)
            case .group(let title, let members, let kind, let theme, let sharedQuestion, let collectionRef):
                let refreshed = members.map { m -> FeedItem in
                    let id = feedItemId(m)
                    return latestById[id] ?? latestLeafById[id] ?? m
                }
                return .group(
                    title: title,
                    items: refreshed,
                    kind: kind,
                    theme: theme,
                    sharedQuestion: sharedQuestion,
                    collectionRef: collectionRef
                )
            }
        }
    }

    /// #5105: split an already-filtered list by served section, keeping order
    /// within each. Nil on the legacy path, or when any card has no recorded
    /// section (never guessed).
    static func partitionBySection<Item>(
        _ items: [Item], section: (Item) -> FeedSection?
    ) -> (opening: [Item], continuation: [Item])? {
        var opening: [Item] = []
        var continuation: [Item] = []
        for item in items {
            switch section(item) {
            case .opening: opening.append(item)
            case .continuation: continuation.append(item)
            case nil: return nil
            }
        }
        return (opening, continuation)
    }

    /// #5105: the heading over the ordinary-live continuation — the web's
    /// `CONTINUATION_HEADING`, so both clients name the section the same way.
    static let continuationHeading = "Live events"

    /// #5105: one masonry block of the visible window. `range` holds indices in
    /// the WHOLE window, so a card's index never resets at the heading.
    struct SectionBlock: Equatable {
        let range: Range<Int>
        let isContinuation: Bool
    }

    /// #5105: the visible window as one block (legacy, or no continuation card
    /// on screen yet) or split at the continuation's first index. The heading
    /// is not a card: the blocks together cover exactly `0..<cardCount`.
    static func sectionBlocks(cardCount: Int, continuationStart: Int?) -> [SectionBlock] {
        guard let start = continuationStart, start < cardCount else {
            return [SectionBlock(range: 0..<cardCount, isContinuation: false)]
        }
        let continuation = SectionBlock(range: start..<cardCount, isContinuation: true)
        guard start > 0 else { return [continuation] }
        return [SectionBlock(range: 0..<start, isContinuation: false), continuation]
    }

    private func continuationHeading(leads: Bool) -> some View {
        Text(Self.continuationHeading)
            .font(.title3.weight(.heavy))
            .foregroundStyle(.primary)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, leads ? 0 : 24)
            .padding(.bottom, 12)
            .accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier("discover.continuation.heading")
    }

    static func resolveGroupBundle(
        title: String,
        kind: String?,
        theme: String?,
        collectionRef: FeedThemeCollectionRef?,
        groupItems: [FeedItem],
        feedItems: [FeedItem]
    ) -> FeedBundle? {
        guard kind != nil else { return nil }
        let memberIdSet = Set(groupItems.map(\.id))
        if let slug = collectionRef?.slug,
           let matchedBySlug = feedItems.first(where: { $0.bundle?.kind == kind && $0.bundle?.collectionRef?.slug == slug })?.bundle {
            return matchedBySlug
        }
        if !memberIdSet.isEmpty,
           let matchedByMembers = feedItems.first(where: { item in
               guard let b = item.bundle, b.kind == kind else { return false }
               return b.items.contains(where: { memberIdSet.contains($0.id) })
           })?.bundle {
            return matchedByMembers
        }
        return feedItems.first(where: {
            $0.bundle?.kind == kind && $0.bundle?.title == title && $0.bundle?.comparisonTheme == theme
        })?.bundle
    }

    static func resolveRoundupBundle(
        title: String,
        collectionRef: FeedThemeCollectionRef?,
        groupItems: [FeedItem],
        feedItems: [FeedItem]
    ) -> FeedBundle? {
        if let direct = groupItems.first?.bundle, direct.kind == "roundup", direct.admitsRoundupCard {
            return direct
        }
        if let slug = collectionRef?.slug,
           let matchedBySlug = feedItems.first(where: { $0.bundle?.kind == "roundup" && $0.bundle?.roundupCollectionRef?.slug == slug })?.bundle,
           matchedBySlug.admitsRoundupCard {
            return matchedBySlug
        }
        if let matchedByTitle = feedItems.first(where: { $0.bundle?.kind == "roundup" && $0.bundle?.title == title })?.bundle,
           matchedByTitle.admitsRoundupCard {
            return matchedByTitle
        }
        return nil
    }

    static func groupCollectionSlug(
        title: String,
        kind: String?,
        theme: String?,
        collectionRef: FeedThemeCollectionRef?,
        groupItems: [FeedItem],
        feedItems: [FeedItem]
    ) -> String? {
        if let slug = collectionRef?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
            return slug
        }
        if kind == "roundup",
           let roundupBundle = resolveRoundupBundle(
               title: title,
               collectionRef: collectionRef,
               groupItems: groupItems,
               feedItems: feedItems
           ) {
            if let slug = roundupBundle.roundupContract?.machineryCard?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
                return slug
            }
            if let slug = roundupBundle.roundupCollectionRef?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
                return slug
            }
        }
        if let groupBundle = resolveGroupBundle(
            title: title,
            kind: kind,
            theme: theme,
            collectionRef: collectionRef,
            groupItems: groupItems,
            feedItems: feedItems
        ) {
            if let slug = groupBundle.themeCollectionRef?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
                return slug
            }
            if let slug = groupBundle.roundupCollectionRef?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
                return slug
            }
            if let slug = groupBundle.roundupContract?.machineryCard?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
                return slug
            }
            if let setId = groupBundle.pairedMetricSet?.setId, setId.hasPrefix("oscars-") {
                return "oscars-2027"
            }
        }
        return nil
    }

    /// Bundles and futures groups for one already-spaced list (#1221's grouping,
    /// unchanged; extracted so #5105 and #11984 can run it per section or delta chunk).
    static func groupRelatedItems(
        _ mixedItems: [FeedItem],
        retainingIds: Set<String> = [],
        excludingGroupIds: Set<String> = []
    ) -> [DiscoverGroupedItem] {
        var groups: [String: [FeedItem]] = [:]
        var groupTitles: [String: String] = [:]
        var result: [DiscoverGroupedItem] = []
        var usedPrefixes: Set<String> = []

        for item in mixedItems {
            if item.type == "bundle" { continue }
            guard item.type == "futures", let grouping = futuresGroupingStatic(for: item) else { continue }
            if groups[grouping.key] == nil {
                groupTitles[grouping.key] = grouping.title
            }
            groups[grouping.key, default: []].append(item)
        }

        for item in mixedItems {
            if item.type == "bundle", let bundle = item.bundle {
                let eligibleChildren = eligibleBundleItems(bundle, retainingIds: retainingIds)
                if bundle.kind == "roundup" {
                    let hasPairedEntries = (bundle.pairedMetricSet?.entries.isEmpty == false)
                    guard bundle.admitsRoundupCard || hasPairedEntries else { continue }
                    let members = eligibleChildren.isEmpty ? [item] : eligibleChildren
                    let candidate = DiscoverGroupedItem.group(
                        title: bundle.title,
                        items: members,
                        kind: bundle.kind,
                        theme: bundle.comparisonTheme,
                        sharedQuestion: bundle.sharedQuestion,
                        collectionRef: bundle.roundupCollectionRef
                    )
                    if excludingGroupIds.contains(candidate.id) { continue }
                    result.append(candidate)
                    continue
                }
                if eligibleChildren.isEmpty { continue }
                let candidate = DiscoverGroupedItem.group(
                    title: bundle.title,
                    items: eligibleChildren,
                    kind: bundle.kind,
                    theme: bundle.comparisonTheme,
                    sharedQuestion: bundle.sharedQuestion,
                    collectionRef: bundle.themeCollectionRef
                )
                if excludingGroupIds.contains(candidate.id) { continue }
                result.append(candidate)
                continue
            }
            if item.type != "futures" {
                result.append(.single(item))
                continue
            }
            guard let grouping = futuresGroupingStatic(for: item) else {
                result.append(.single(item))
                continue
            }
            if usedPrefixes.contains(grouping.key) { continue }
            usedPrefixes.insert(grouping.key)
            let group = groups[grouping.key] ?? [item]
            if group.count >= 2 {
                let candidate = DiscoverGroupedItem.group(
                    title: groupTitles[grouping.key] ?? grouping.title,
                    items: group
                )
                if excludingGroupIds.contains(candidate.id) {
                    result.append(contentsOf: group.map { .single($0) })
                } else {
                    result.append(candidate)
                }
            } else {
                result.append(.single(group[0]))
            }
        }
        return result
    }

    private func groupRelated(_ mixedItems: [FeedItem]) -> [DiscoverGroupedItem] {
        Self.groupRelatedItems(mixedItems, retainingIds: retainedItemIdsForCurrentPull)
    }

    private static func groupItemCountStatic(_ item: DiscoverGroupedItem) -> Int {
        if case .group(_, let items, _, _, _, _) = item { return items.count }
        return 1
    }

    private func groupItemCount(_ item: DiscoverGroupedItem) -> Int {
        Self.groupItemCountStatic(item)
    }

    private func enforceGroupFloor(_ items: [DiscoverGroupedItem]) -> [DiscoverGroupedItem] {
        var unused = 0
        return enforceGroupFloor(items, boundary: &unused)
    }

    static func enforceGroupFloorTarget(
        _ items: [DiscoverGroupedItem],
        floor: Int,
        boundary: inout Int
    ) -> [DiscoverGroupedItem] {
        var result = items
        while result.count < floor {
            let expandable = result.enumerated().filter { entry in
                if case .group(_, let its, let kind, _, _, _) = entry.element {
                    return kind == nil && its.count >= 2
                }
                return false
            }
            guard let target = expandable.max(by: { groupItemCountStatic($0.element) < groupItemCountStatic($1.element) }) else {
                break
            }
            if case .group(_, let its, _, _, _, _) = result[target.offset] {
                result.replaceSubrange(target.offset...target.offset, with: its.map { DiscoverGroupedItem.single($0) })
                if target.offset < boundary { boundary += its.count - 1 }
            } else {
                break
            }
        }
        return result
    }

    /// #5105: the same floor, keeping a section `boundary` (an index into
    /// `items`) on the same card: expanding a group ahead of it shifts it by the
    /// singles inserted.
    private func enforceGroupFloor(
        _ items: [DiscoverGroupedItem], boundary: inout Int
    ) -> [DiscoverGroupedItem] {
        Self.enforceGroupFloorTarget(items, floor: Self.groupExpansionFloor, boundary: &boundary)
    }

    private static func futuresGroupingStatic(for item: FeedItem) -> (key: String, title: String)? {
        guard let futures = item.futures else { return nil }
        if let groupId = futures.groupId?.trimmingCharacters(in: .whitespacesAndNewlines), !groupId.isEmpty {
            return ("group:\(groupId)", futuresGroupTitleStatic(for: futures))
        }
        if let canonical = futures.canonicalMarketKey?.trimmingCharacters(in: .whitespacesAndNewlines), !canonical.isEmpty {
            return ("canonical:\(canonical)", futuresGroupTitleStatic(for: futures))
        }
        let name = futures.name
        if let colonIdx = name.firstIndex(of: ":"), name.distance(from: name.startIndex, to: colonIdx) < 30 {
            let prefix = String(name[..<colonIdx]).trimmingCharacters(in: .whitespaces)
            if !prefix.isEmpty {
                return ("prefix:\(prefix.lowercased())", prefix)
            }
        }
        return nil
    }

    private func futuresGrouping(for item: FeedItem) -> (key: String, title: String)? {
        Self.futuresGroupingStatic(for: item)
    }

    private static func futuresGroupTitleStatic(for futures: FeedFuturesData) -> String {
        if let colonIdx = futures.name.firstIndex(of: ":"), futures.name.distance(from: futures.name.startIndex, to: colonIdx) < 30 {
            let prefix = String(futures.name[..<colonIdx]).trimmingCharacters(in: .whitespaces)
            if !prefix.isEmpty { return prefix }
        }
        return futures.name
    }

    private func futuresGroupTitle(for futures: FeedFuturesData) -> String {
        Self.futuresGroupTitleStatic(for: futures)
    }

    static func spaceItems(_ items: [FeedItem]) -> [FeedItem] {
        guard items.count > 2 else { return items }
        return FeedInterleave.spaced(
            items,
            sportsCategories: DiscoverCategory.sportsCategories,
            category: classifyItemCategory,
            family: classifyItemFamily
        )
    }

    private func interleave(_ items: [FeedItem]) -> [FeedItem] {
        Self.spaceItems(items)
    }

    private static func groupedCategoryStatic(_ item: DiscoverGroupedItem) -> String {
        primaryFeedItem(item).map(classifyItemCategory) ?? "other"
    }

    private static func groupedFamilyStatic(_ item: DiscoverGroupedItem) -> String {
        primaryFeedItem(item).map(classifyItemFamily) ?? "other"
    }

    static func personalizeGrouped(
        _ items: [DiscoverGroupedItem],
        profile: DiscoverInteractionProfile?
    ) -> [DiscoverGroupedItem] {
        rankFiveCardWindows(
            items,
            profile: profile,
            score: { primaryFeedItem($0)?.score ?? 0 },
            category: groupedCategoryStatic
        )
    }

    static func spaceGrouped(_ items: [DiscoverGroupedItem]) -> [DiscoverGroupedItem] {
        guard items.count > 2 else { return items }
        return FeedInterleave.spaced(
            items,
            sportsCategories: DiscoverCategory.sportsCategories,
            category: groupedCategoryStatic,
            family: groupedFamilyStatic
        )
    }

    private func groupedCategory(_ item: DiscoverGroupedItem) -> String {
        Self.groupedCategoryStatic(item)
    }

    private func groupedFamily(_ item: DiscoverGroupedItem) -> String {
        Self.groupedFamilyStatic(item)
    }

    private func interleaveGrouped(_ items: [DiscoverGroupedItem]) -> [DiscoverGroupedItem] {
        Self.spaceGrouped(items)
    }

    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverLayoutIsPhone13914) private var discoverLayoutIsPhoneOverride
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion

    private var isPhoneDiscoverLayout: Bool {
        if let override = discoverLayoutIsPhoneOverride { return override }
        #if os(iOS)
        return UIDevice.current.userInterfaceIdiom == .phone && sizeClass == .compact
        #else
        return false
        #endif
    }

    /// Max content width — phone-style on compact, wider on iPad/Mac
    private var contentMaxWidth: CGFloat {
        #if os(macOS)
        return 800
        #else
        return sizeClass == .regular ? 800 : .infinity
        #endif
    }

    var body: some View {
        NavigationStack(path: $navigationPath) {
        VStack(spacing: 0) {
        ScrollViewReader { feedProxy in
        ScrollView {
            VStack(spacing: 0) {
                // #1472. The anchor a footer refresh returns the reader to. Zero
                // height and hidden from VoiceOver: it is a coordinate, not
                // content. See `refreshFeed(returningToTopWith:)` for why the
                // return is part of the fix and not a flourish.
                Color.clear
                    .frame(height: 0)
                    .id(Self.feedTopAnchor)
                    .accessibilityHidden(true)
                // Compute the eligible, grouped feed once per body pass — reused
                // by the card grid, pagination trigger, and the empty-eligible
                // end state below (L2-191).
                let grouped = groupedItems
                // Resolution digest — collapse N resolution notes into ONE
                // card (#902 item 8) instead of stacking up to 3 at feed top.
                // #6445: both of these are entry points to the unfinished
                // predictions experience, and they were holding the top of the
                // first screen a reader sees. See `ReleaseSurfaces`.
                if ReleaseSurfaces.predictionsExperienceEnabled {
                    if !resolutions.isEmpty {
                        NavigationLink(value: Route.predictionStats) {
                            NativeResolutionDigestCard(
                                total: resolutions.count,
                                correct: resolutions.filter { $0.correct }.count
                            )
                        }
                        .buttonStyle(.plain)
                        .padding(.horizontal)
                    }

                    // Daily Challenge card
                    NativeDailyChallengeCard(guessesToday: dailyGuesses) {
                        challengeIndex = 0
                        challengeComplete = false
                        showChallenge = true
                        recordChallengeAction("challenge_start")
                    }
                        .padding(.horizontal)
                        .padding(.bottom, 8)
                }

                // While the background recovery ladder runs (#3180) the failure card
                // STAYS — its own retry attempts must not flicker the screen back to a
                // full-page spinner every few seconds, and the card is where the
                // "still trying" line lives.
                if vm.loading && vm.items.isEmpty && !vm.isRecovering {
                    VStack(spacing: 12) {
                        ProgressView()
                        Text("Loading predictions…")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 60)
                } else if vm.error != nil || vm.isRecovering, vm.items.isEmpty {
                    VStack(spacing: 16) {
                        Image(systemName: "arrow.clockwise")
                            .font(.title2)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text("Couldn't load feed")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.primary)
                        // Honest about what the app is doing: it keeps trying by
                        // itself, so the reader is not being asked to rescue it.
                        Text(vm.isRecovering ? "Still trying…" : "Pull down to retry")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                        Button("Retry") {
                            Task { await vm.load(mayReorder: false) }
                        }
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.blue)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 60)
                    .noteReviewPromptTrouble12304()
                }

                // #14341: when revalidation fails over a cached deck, the honest
                // "Showing recent markets" retry banner lives in a bottom
                // `.safeAreaInset(edge: .bottom)` below the feed rather than at
                // the top of the scroll stack, so its appearance never shifts
                // cards down under the reader's thumb.

                // Swipe hint (shown once, only when reader is signed in and can swipe for feedback — #14193 Call 71)
                if DiscoverGuestFeedbackGate.shouldShowSwipeHint(authState: feedbackAuthState, hasDismissedHint: !showSwipeHint) {
                    HStack(spacing: 12) {
                        Image(systemName: "hand.draw.fill")
                            .font(.title3)
                            .foregroundStyle(.orange)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Shape your feed")
                                .font(.caption.weight(.semibold))
                            Text("Right = more like this. Left = less like this.")
                                .font(.caption2)
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                        Spacer()
                        Button {
                            ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { showSwipeHint = false }
                            UserDefaults.standard.set(true, forKey: "discover_swipe_hinted")
                        } label: {
                            Image(systemName: "xmark")
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .frame(minWidth: 44, minHeight: 44)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(12)
                    .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
                    .padding(.horizontal)
                    .padding(.bottom, 8)
                    .motionTransition(.opacity.combined(with: .move(edge: .top)), reduceMotion: accessibilityReduceMotion)
                }

                let effectiveGridWidth: CGFloat = gridWidth > 0
                    ? gridWidth
                    : DiscoverMasonry.cardAreaWidth(
                        containerWidth: measuredContainerWidth,
                        maxContentWidth: contentMaxWidth
                    )
                let columnCount = DiscoverMasonry.discoverColumnCount(
                    availableWidth: effectiveGridWidth,
                    dynamicTypeSize: dynamicTypeSize,
                    isPhone: isPhoneDiscoverLayout
                )
                let isNarrowTwoColumn = DiscoverMasonry.usesNarrowMultiColumn(
                    availableWidth: effectiveGridWidth,
                    dynamicTypeSize: dynamicTypeSize,
                    isPhone: isPhoneDiscoverLayout
                )

                // #12288 (`252: A`): Owner-only machinery groupings preview (Alex + Preferences switch ON),
                // deduplicated against any `machinery-*` slugs already served in `vm.items` (`machinery=1`).
                let servedMachinerySlugs = Set(
                    vm.items.compactMap { $0.bundle?.roundupContract?.machineryCard?.slug }
                )
                let unservedPreviewItems = Self.visibleMachineryPreviewEntries(
                    machineryPreviewItems,
                    servedSlugs: servedMachinerySlugs,
                    dismissedAt: dismissedAt,
                    now: Date().timeIntervalSince1970
                )
                let previewEntries = unservedPreviewItems
                if GroupingMachineryGate12288.canAccessMachinery(user: authManager.user),
                   !previewEntries.isEmpty {
                    Group {
                        if columnCount <= 1 {
                            VStack(spacing: DiscoverMasonry.spacing) {
                                ForEach(previewEntries) { entry in
                                    if let card = entry.machineryCard {
                                        machineryPreviewCard(entry: entry, card: card)
                                    }
                                }
                            }
                        } else {
                            LazyMasonryColumns(
                                range: 0..<previewEntries.count,
                                columnCount: columnCount,
                                spacing: DiscoverMasonry.spacing,
                                horizontalAlignment: .center,
                                cardAlignment: .center
                            ) { idx in
                                let entry = previewEntries[idx]
                                if let card = entry.machineryCard {
                                    machineryPreviewCard(entry: entry, card: card)
                                }
                            }
                        }
                    }
                    .padding(.horizontal)
                    .padding(.bottom, DiscoverMasonry.spacing)
                    .environment(\.discoverNarrowTwoColumn13914, isNarrowTwoColumn)
                    .accessibilityIdentifier("discover.ownerMachineryPreview")
                }

                // Cards (paginated — show `visibleCount` at a time)
                let pageGrouped = Array(grouped.prefix(visibleCount))
                // #3651 — this was a `LazyVGrid` over
                // `GridItem(.adaptive(minimum: 300), spacing: 16)`, which lays
                // out in ROWS and pads every cell to the tallest cell beside
                // it. On iPad that left 68–91 pt of background down the
                // right-hand column against a 16 pt design spacing; on iPhone
                // the adaptive column resolved to one and nothing was ever
                // padded, which is why only the iPad shot showed it.
                // `DiscoverMasonry` deals the cards into per-column
                // `LazyVStack`s, which pack at exactly their spacing. At one
                // column that is one `LazyVStack` holding every card in feed
                // order — the phone keeps the single file it always had.
                // #13914: `columnCount` comes from `DiscoverMasonry.discoverColumnCount`
                // so upright iPad portrait stays two columns even when split-view/
                // sidebar width narrows the card area below 616 pt, while iPhone stays one.
                // #5105: with an accepted seated edition the SAME visible window
                // is split where the continuation begins: the heading takes no
                // card slot, and every card keeps its index in the whole window,
                // so the first-card, impression-rank and paging triggers mean
                // what they meant before. No continuation card on screen yet =
                // no heading; no opening card = the heading leads.
                let blocks = Self.sectionBlocks(
                    cardCount: pageGrouped.count,
                    continuationStart: groupedPresentation.continuationStart)
                VStack(spacing: 0) {
                    ForEach(blocks, id: \.range.lowerBound) { block in
                        let range = block.range
                        if block.isContinuation {
                            continuationHeading(leads: range.lowerBound == 0)
                        }
                        if columnCount <= 1 {
                            LazyVStack(spacing: DiscoverMasonry.spacing) {
                                ForEach(range, id: \.self) { idx in
                                    discoverCard(
                                        idx: idx,
                                        gi: pageGrouped[idx],
                                        pageGrouped: pageGrouped,
                                        totalCount: grouped.count,
                                        proxy: feedProxy
                                    )
                                }
                            }
                            .frame(maxWidth: .infinity)
                        } else {
                            LazyMasonryColumns(
                                range: range,
                                columnCount: columnCount,
                                spacing: DiscoverMasonry.spacing,
                                horizontalAlignment: .center,
                                cardAlignment: .center
                            ) { idx in
                                discoverCard(
                                    idx: idx,
                                    gi: pageGrouped[idx],
                                    pageGrouped: pageGrouped,
                                    totalCount: grouped.count,
                                    proxy: feedProxy
                                )
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity)
                .environment(\.discoverNarrowTwoColumn13914, isNarrowTwoColumn)
                .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { newWidth in
                    if newWidth > 0, abs(gridWidth - newWidth) > 0.5 {
                        gridWidth = newWidth
                    }
                }
                // #6444: the standing refill. The per-card `onAppear` trigger
                // above runs once per card identity, so a page that lands and is
                // ALSO filtered short re-mounts nothing and asks for nothing.
                // Keyed on the served count so it re-fires exactly when a page
                // arrives, and on the drawn count so a change in what survives
                // the stale/dismiss gates is reckoned with too. Both terminals
                // are the server's: `hasMore` going false, or `loadMoreIfNeeded`
                // exhausting its own scan budget.
                .task(id: "\(vm.items.count)-\(grouped.count)-\(vm.hasMore)") {
                    if Self.needsMorePages(
                        drawn: grouped.count,
                        hasMore: vm.hasMore,
                        loadingMore: vm.loadingMore
                    ) {
                        await vm.loadMoreIfNeeded()
                    }
                }
                .onReceive(NotificationCenter.default.publisher(for: .groupingMachineryGateDidChange12288)) { _ in
                    machineryGateRevision &+= 1
                }
                .task(id: "machinery-\(authManager.user?.id ?? -1)-\(machineryGateRevision)") {
                    await reloadMachineryPreviewIfAuthorized()
                }
                .padding(.horizontal)
                .padding(.bottom)

                // Empty-eligible end state (L2-191 Item 2): the API returned
                // cards but every one was filtered out as settled/FINAL rot, so
                // there is nothing live to render. Honor "settled means settled"
                // — never restore stale cards to fill the space. If more pages
                // exist, keep fetching for fresh content (the card grid can't
                // drive pagination when it renders zero rows); otherwise show
                // the quiet, VoiceOver-labeled caught-up state with a refresh.
                if grouped.isEmpty, !vm.items.isEmpty {
                    if vm.error != nil {
                        // Pagination stalled or failed while cards exist but none
                        // are eligible (C26 P2): offer an explicit retry rather
                        // than an indefinite "Finding fresh markets…" spinner.
                        VStack(spacing: 16) {
                            Image(systemName: "arrow.clockwise")
                                .font(.title2)
                                .foregroundStyle(DS.textSecondaryReadable)
                            Text("Couldn't find fresh markets")
                                .font(.subheadline.weight(.medium))
                                .foregroundStyle(.primary)
                            Button("Retry") {
                                Task { await vm.loadMoreIfNeeded() }
                            }
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.blue)
                            .frame(minHeight: 44)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 60)
                        .accessibilityElement(children: .combine)
                        .accessibilityLabel("Couldn't find fresh markets")
                        .accessibilityHint("Double-tap to retry")
                        .noteReviewPromptTrouble12304()
                    } else if vm.hasMore {
                        VStack(spacing: 12) {
                            ProgressView()
                            Text("Finding fresh markets…")
                                .font(.subheadline)
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 60)
                        .accessibilityElement(children: .combine)
                        .accessibilityLabel("Finding fresh markets")
                        // Re-fire whenever a new page lands (items count grows)
                        // until fresh content appears or pagination is exhausted.
                        .task(id: vm.items.count) {
                            await vm.loadMoreIfNeeded()
                        }
                    } else {
                        // The end card owns its own Refresh control now (#1773),
                        // so this branch no longer pairs it with a separate button.
                        NativeFeedEndCard(
                            onRefresh: { Task { await refreshFeed(returningToTopWith: feedProxy) } },
                            phase: footerRefreshPhase
                        )
                            .frame(maxWidth: .infinity)
                            .padding(.horizontal)
                            .padding(.vertical, 24)
                    }
                }

                // Feed footer (#902 item 9): pagination already loads more as
                // cards appear; surface a spinner while it fetches and an honest
                // end-of-feed card once the API has no more pages, instead of a
                // silent dead bottom. Only under a populated feed — the
                // empty-eligible state above owns the no-live-cards case.
                if !vm.items.isEmpty, !grouped.isEmpty {
                    if Self.footerKeepsTheCard(phase: footerRefreshPhase) {
                        // #1472, AND THIS ORDERING IS THE FIX, not a preference.
                        //
                        // Measured on a real build: pressing Refresh here put
                        // `.refreshing` on a card that had already been replaced
                        // by the bare spinner below. `refreshFeed` resets
                        // `visibleCount` to 20 as its first visible act; the 20
                        // surviving cards' `onAppear` immediately calls
                        // `loadMoreIfNeeded()`; `vm.loadingMore` goes true; this
                        // branch drew a spinner with no words on it and the card
                        // the reader had pressed was gone. The journey test
                        // reported the in-flight control "not hittable" for
                        // exactly as long as that was true.
                        //
                        // So a refresh the reader started FROM this card keeps
                        // the card: it is the thing they pressed, and it is the
                        // only thing on this half of the page that can tell them
                        // what happened. `.failed` is included for the same
                        // reason — a pagination spinner must never swallow the
                        // one notice a failed refresh gets. (Since #7074's build-33
                        // repair the reset waits for a successful load, so this is
                        // now the guard rather than the only defence.)
                        NativeFeedEndCard(
                            onRefresh: { Task { await refreshFeed(returningToTopWith: feedProxy) } },
                            phase: footerRefreshPhase
                        )
                            .padding(.horizontal)
                            .padding(.bottom, 24)
                    } else if vm.loadingMore {
                        ProgressView()
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 24)
                    } else if !vm.hasMore {
                        // #1773: this is the bottom-of-feed call site — the one
                        // Alex hit. Pull-to-refresh is unreachable here, so the
                        // card must carry the action it is asking for. #1472: and
                        // it must say what that action is doing, because nothing
                        // else on this half of the page does.
                        NativeFeedEndCard(
                            onRefresh: { Task { await refreshFeed(returningToTopWith: feedProxy) } },
                            phase: footerRefreshPhase
                        )
                            .padding(.horizontal)
                            .padding(.bottom, 24)
                    }
                }
            }
            .frame(maxWidth: contentMaxWidth)
            .frame(maxWidth: .infinity)
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { newWidth in
            if newWidth > 0, abs(measuredContainerWidth - newWidth) > 0.5 {
                measuredContainerWidth = newWidth
            }
        }
        .modifier(DiscoverFeedScrollPhaseGuardModifier14193(tapGuard: feedScrollTapGuard))
        .environment(\.discoverFeedScrollTapGuard14193, feedScrollTapGuard)
        .macReadingOffset(macPlace)
        // #7074. HOW A REFRESH ENDED, drawn where the reader is looking whichever
        // end of the feed they started it from.
        //
        // Pull arm (build 15): until this notice existed every outcome of a pull
        // rendered byte-identically to not having pulled — the three readers of
        // `footerRefreshPhase` are in the footer region and both of this body's
        // error surfaces are gated on `vm.items.isEmpty`. `.refreshing` stays
        // silent: it is the one phase the pull reader can already see, under
        // their finger.
        //
        // Footer arm (Alex, installed 1.0.2 (33)): "scrolled to the bottom, tapped
        // Refresh, after 1–2 seconds returned to the top… no indication that
        // refresh had worked." MEASURED on a simulator journey of the same flow:
        // the notice WAS raised — and it was drawn as the first row of the scroll
        // content, which `scrollTo(feedTopAnchor, anchor: .top)` parks under the
        // collapsed navigation bar (notice minY 64pt, behind the "Discover" title;
        // decayed 4s later without ever being on screen). So the reader who was
        // moved got the confirmation exactly where they could not see it.
        //
        // A top SAFE-AREA INSET is laid out below the navigation bar at any scroll
        // offset, so the notice no longer depends on where a scroll lands. Same
        // phase, same rule, same words; only its seat changed.
        //
        // 🪤 NOT ANIMATED, deliberately. A first cut gave the inset a
        // move+opacity transition under `.animation(value: footerRefreshPhase)`;
        // after a PULL the app then never reported its animations complete
        // (XCUITest's idle wait timed out at 60s, the pull-notice journey went
        // red), while master settled at once. Changing the scroll view's inset
        // under an animation while `.refreshable`'s control is retracting is the
        // suspect; the plain insertion settles like master and is what ships.
        .safeAreaInset(edge: .top, spacing: 0) {
            VStack(spacing: 0) {
                if let notice = DiscoverPullRefreshNotice.forPhase(footerRefreshPhase) {
                    DiscoverPullRefreshNoticeRow(notice: notice) {
                        Task { await refreshFeed() }
                    }
                    .shadow(color: .black.opacity(0.08), radius: 6, y: 2)
                    .frame(maxWidth: contentMaxWidth)
                    .padding(.horizontal)
                    .padding(.vertical, 6)
                }
            }
        }
        // #14341: placed in the bottom safe-area inset rather than at row 0 of
        // the feed stack so a failed background refresh never pushes cards down.
        // Not animated, matching `.safeAreaInset(edge: .top)` above.
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if vm.refreshFailedShowingCache, !vm.items.isEmpty {
                let icon = Image(systemName: "wifi.exclamationmark")
                    .font(.title3)
                    .foregroundStyle(.orange)
                let title = Text("Showing recent markets")
                    .font(.caption.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                let subtitle = Text("Couldn't refresh. Pull down or retry")
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                let retryButton = Button("Retry") {
                    Task { await vm.load(mayReorder: false) }
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(.blue)
                .buttonStyle(.borderless)
                .fixedSize(horizontal: true, vertical: false)
                .frame(minHeight: 44)
                .accessibilityIdentifier("discover-stale-retry-button")

                Group {
                    if dynamicTypeSize.isAccessibilitySize {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                icon
                                title
                            }
                            subtitle
                            retryButton
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        HStack(spacing: 12) {
                            icon
                            VStack(alignment: .leading, spacing: 2) {
                                title
                                subtitle
                            }
                            Spacer(minLength: 8)
                            retryButton
                        }
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(
                    Color.cardBackground
                        .overlay(Color.orange.opacity(0.08))
                )
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.08), radius: 6, y: 2)
                .frame(maxWidth: contentMaxWidth)
                .padding(.horizontal)
                .padding(.vertical, 6)
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Showing recent markets. Couldn't refresh.")
                .accessibilityHint("Double-tap Retry to reload the latest feed")
                .accessibilityIdentifier("discover-stale-retry-banner")
                .noteReviewPromptTrouble12304()
            }
        }
        .overlay(alignment: .bottom) { debugCountsBadge }
        #if DEBUG
        .overlay(alignment: .topLeading) { fixedFeedReceiptBadge }
        #endif
        }
        .environment(\.discoverWithholdUnconfirmedPhotos13670, vm.isShowingCachedContent)
        }
        .navigationTitle("Discover")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.large)
        #endif
        .toolbar {
            // #6501: the fourth entry point, and the one on the first screen a
            // reader ever sees. #6445 took the digest and the challenge card out
            // of the feed BODY and left this button in the navigation bar,
            // pointing at the same `PredictionStatsView`. The destination stays
            // reachable by route, as `ReleaseSurfaces` intends; what it must not
            // keep is an advertised tap target.
            if ReleaseSurfaces.predictionsExperienceEnabled {
                ToolbarItem(placement: .automatic) {
                    NavigationLink(value: Route.predictionStats) {
                        Label("Stats", systemImage: "chart.bar.fill")
                    }
                }
            }
        }
        .onAppear {
            #if DEBUG
            FixedDiscoverRestoredDeck.active?.record("discover_appeared")
            #endif
            AnalyticsService.trackScreen(name: "discover", type: "discover")
            likedStore.syncAccount(userId: authManager.user.map { String($0.id) })
            priceViewVisible = true
            vm.setPriceDeliveryActive(shouldDeliverLivePrices)
            if priceScenePhase == .active {
                let model = vm
                Task { @MainActor in
                    _ = await model.didBecomeActive()
                }
            }
        }
        .onChange(of: priceScenePhase) { _, newPhase in
            switch newPhase {
            case .background, .inactive:
                vm.didEnterBackground()
                vm.setPriceDeliveryActive(shouldDeliverLivePrices)
            case .active:
                vm.setPriceDeliveryActive(shouldDeliverLivePrices)
                let model = vm
                Task { @MainActor in
                    _ = await model.didBecomeActive()
                }
            @unknown default:
                vm.setPriceDeliveryActive(shouldDeliverLivePrices)
            }
        }
        .onChange(of: navigationPath.isEmpty) { _, _ in
            vm.setPriceDeliveryActive(shouldDeliverLivePrices)
        }
        .task {
            if vm.items.isEmpty && !showOnboarding {
                // 🔴 ARM THE FELT-NUMBER RAIL HERE, on tab activation with an
                // empty screen — NOT when the first card renders (CERT-782). Two
                // things depend on it: this load's cold/warm label is claimed now
                // rather than 20+ seconds later, and a load that renders NOTHING
                // reports `no_card` instead of vanishing from the table. The
                // `items.isEmpty` guard is load-bearing: a tab switch back to an
                // already-populated Discover stamps no new render generation, so
                // arming it would report a full screen as blank.
                ScreenTimingSession.armScreen(surface: ScreenTimingSurface.discover)
                let model = vm
                #if DEBUG
                let initialLoad: @MainActor () async -> Void = { await Self.loadForInitialAppearanceObservingRestoredDeck(model) }
                #else
                let initialLoad: @MainActor () async -> Void = { await Self.loadForInitialAppearance(model) }
                #endif
                if let macPlace {
                    // #10878: the Mac keeps this model while the reader is on
                    // another screen. Coming back mid-load joins the load already
                    // running, and a model still running its cold-start recovery
                    // is left to it — never a second load beside either.
                    if !vm.isRecovering { await macPlace.runInitialLoad(initialLoad) }
                } else {
                    await initialLoad()
                }
            }
            // Gated with the refresh path's copy (#1472): the only view that
            // reads `resolutions` is the digest card above, and it is behind this
            // same flag. Unflagged, this is a network request on every cold open
            // of the first screen for a value nothing draws.
            if ReleaseSurfaces.predictionsExperienceEnabled, resolutions.isEmpty {
                if let r = try? await APIClient.shared.fetchResolutions() {
                    resolutions = r.resolutions
                }
            }
        }
        .onChange(of: showOnboarding) { _, presented in
            guard !presented, vm.items.isEmpty else { return }
            ScreenTimingSession.armScreen(surface: ScreenTimingSurface.discover)
            let model = vm
            Task {
                #if DEBUG
                await Self.loadForInitialAppearanceObservingRestoredDeck(model)
                #else
                await Self.loadForInitialAppearance(model)
                #endif
            }
        }
        .onDisappear {
            #if DEBUG
            FixedDiscoverRestoredDeck.active?.record("discover_disappeared")
            #endif
            priceViewVisible = false
            vm.setPriceDeliveryActive(false)
            // The reader left. Stands the deadline down, and reports a screen they
            // actually waited on and never saw a card in.
            ScreenTimingSession.disarmScreen(surface: ScreenTimingSurface.discover)
        }
        .onChange(of: navigationPath) { _, newPath in macPlace?.path = newPath }
        .onChange(of: visibleCount) { _, count in macPlace?.revealedCount = count }
        .onChange(of: vm.loading) { _, loading in
            // A load that resolved with no cards KNOWS why, and saying so keeps a
            // legitimate empty state out of the failure bucket.
            guard !loading, vm.items.isEmpty else { return }
            ScreenTimingSession.reportOutcome(
                surface: ScreenTimingSurface.discover,
                outcome: vm.error == nil ? "empty" : "error"
            )
        }
        #if DEBUG
        .onChange(of: vm.isShowingCachedContent) { _, cached in
            // #10399: what the screen was given to draw, as the view saw it.
            FixedDiscoverRestoredDeck.active?.record(
                cached ? "seed_painted" : "network_painted", "items=\(vm.items.count)")
        }
        #endif
        .onChange(of: vm.firstRenderGeneration) { _, _ in
            // Generation-keyed acknowledgement (L2-212 Item 2 / C76): fires when the
            // view model stamps a new render token even if the refresh retains the
            // same card IDs (SwiftUI would not re-run the first card's `onAppear` for
            // those rows). The shared once-per-generation guard means this never
            // double-emits with the cold-first-paint `onAppear` path.
            emitFirstRenderIfNeeded()
        }
        // Rebind the feed when the auth identity changes — login, logout, account
        // switch, or a failed restore dropping back to anonymous (L2-206 Item 1).
        // `activeFeedUserId` fires even on the nil→nil `user` restore-failure case
        // that `onChange(of: user)` would miss. Order matters: rebind APIClient's
        // cache namespace FIRST, then clear + reload in-memory so another
        // identity's cards are never presented (on disk OR in memory) under the new
        // one, and a late in-flight response cannot overwrite the new identity.
        .onChange(of: authManager.activeFeedUserId) { _, newId in
            likedStore.syncAccount(userId: newId)
            Task {
                await APIClient.shared.setFeedCacheIdentity(userId: newId)
                await vm.rebindForIdentityChange()
            }
        }
        .refreshable {
            await refreshFeed()
        }
        .sheet(isPresented: $showOnboarding) {
            let arrivedHeadline = FirstRunLinkHandoffBridge212A.currentHeadline()
            FirstRunChecklistRootView364A(
                arrivedHeadline: arrivedHeadline,
                entryPoint: arrivedHeadline == nil ? "first_launch" : "shared_link"
            ) {
                firstRunPreferences = FirstRunPreferences212A.load()
                firstRunPrefsVersion &+= 1
                pullEpoch &+= 1
            }
            .onDisappear {
                UserDefaults.standard.set(true, forKey: FirstRunStorageKeys212A.onboardedKey)
                firstRunPreferences = FirstRunPreferences212A.load()
                firstRunPrefsVersion &+= 1
                pullEpoch &+= 1
            }
        }
        .sheet(isPresented: $showFeedbackSignIn) {
            MyStuffView()
        }
        .onChange(of: feedbackAuthState, initial: true) { oldState, newState in
            likedStore.syncAccount(userId: authManager.user.map { String($0.id) })
            let resetsPaintedDeck = DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: oldState,
                current: newState,
                hasPaintedCards: !vm.items.isEmpty
            )
            if case .signedIn = newState {
                let loaded = DiscoverInteractionProfile.load()
                interactionProfile = loaded
                if resetsPaintedDeck {
                    orderingProfile = loaded
                }
                dismissedAt = Self.loadDismissed()
                showFeedbackSignIn = false
            } else {
                // Loading either legacy store can migrate it on disk. Delay
                // those reads until resolved sign-in, and give guests no local
                // profile or inherited account dismissals (#9644).
                interactionProfile = nil
                if resetsPaintedDeck {
                    orderingProfile = nil
                }
                dismissedAt = [:]
            }
            profileVersion &+= 1
            if resetsPaintedDeck {
                orderingProfileVersion &+= 1
                pullEpoch &+= 1
                dismissVersion &+= 1
            }
        }
        .sheet(isPresented: $showChallenge) {
            NativeChallengeSheet(
                items: challengeItems,
                currentIndex: $challengeIndex,
                completed: $challengeComplete,
                onClose: { showChallenge = false },
                onGuessCompleted: { incrementDaily() },
                onComplete: {
                    recordChallengeAction("challenge_complete")
                    AccountPitchMomentController14536.shared.recordFirstFinishedGame(
                        isAuthenticated: authManager.isAuthenticated
                    )
                }
            )
        }
        .navigationDestination(for: Route.self) { RouteDestination(route: $0) }
        // #2998, second half. `bainluck://daily` and `bainluck://challenge/<code>`
        // both route to this tab, and Discover never read `pendingRoute` either —
        // so a shared challenge invite switched to Discover and showed the ordinary
        // feed. The issue named Browse as the only unreachable tab; it was two.
        .onChange(of: navCoordinator.pendingRoute, initial: true) { _, _ in
            if navCoordinator.selectedTab == .discover,
               let route = navCoordinator.consumeRoute() {
                navigationPath.append(route)
            }
        }
        }
    }

    private func scrollToNextGuess(proxy: ScrollViewProxy, after idx: Int, in items: [FeedItem]) {
        let nextGuessIdx = stride(from: idx + 1, to: items.count, by: 1).first { i in
            (i + 1) % 5 == 0
        }
        if let next = nextGuessIdx, next < items.count {
            let targetId = itemId(items[next])
            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.3), reduceMotion: accessibilityReduceMotion) {
                proxy.scrollTo(targetId, anchor: .top)
            }
        }
    }

    private func scrollToNextGuessGrouped(proxy: ScrollViewProxy, after idx: Int, in items: [DiscoverGroupedItem]) {
        let nextIdx = stride(from: idx + 1, to: items.count, by: 1).first { i in
            (i + 1) % 5 == 0
        }
        if let next = nextIdx, next < items.count {
            ReduceMotionSupport.withMotion(.easeInOut(duration: 0.3), reduceMotion: accessibilityReduceMotion) {
                proxy.scrollTo(items[next].id, anchor: .top)
            }
        }
    }

    /// One refresh path shared by pull-to-refresh and both end-card Refresh
    /// buttons (#1773), so the bottom-of-feed button does exactly what the
    /// gesture it replaced would have done — not an approximation of it.
    /// The id of the zero-height view at the very top of the feed (#1472).
    static let feedTopAnchor = "discover-feed-top"

    /// Whether the feed footer keeps the end card instead of yielding it to the
    /// pagination spinner (#1472). Pure so it can be pinned.
    ///
    /// A refresh the reader started from the end card resets `visibleCount`,
    /// which makes `vm.loadingMore` true within a frame — so on the plain
    /// ordering the card is swapped for a wordless spinner at precisely the
    /// moment it has something to say. It has to outrank pagination in both the
    /// phases where it is speaking.
    static func footerKeepsTheCard(phase: NativeFeedRefreshPhase) -> Bool {
        phase == .refreshing || phase == .failed
    }

    /// 🔴 #7170: what a refresh may TELL THE READER, given what its load actually
    /// did. Pure, so the rule is pinned by a test rather than inferred from a
    /// photograph of a notice.
    ///
    /// This replaced `if vm.error == nil { .refreshed } else { .failed }`. That
    /// read rested on "`load()` sets error to nil on success and to a sentence on
    /// failure, and leaves it alone on cancellation" — the first two clauses true,
    /// the third the whole defect. `load()` has NINE terminals that publish nothing
    /// AND leave `error` untouched, and on an already-healthy feed `error` was
    /// ALREADY nil, so every one of them rendered **"Feed refreshed. Checked just
    /// now."** over a feed that was never republished. The absence of an error is
    /// not the presence of a refresh.
    ///
    /// Exhaustive over the enum on purpose: a terminal added later cannot quietly
    /// inherit the success branch, which is exactly how nine of them did.
    static func refreshPhase(for outcome: DiscoverLoadOutcome) -> NativeFeedRefreshPhase {
        switch outcome {
        case .published:
            // The ONLY success. Note what is deliberately NOT required: that the
            // cards differ. A valid response carrying identical content is a
            // completed refresh and may honestly say "checked".
            return .refreshed
        case .failed:
            return .failed
        case .superseded, .cancelled:
            // Silence, not a verdict — and `.idle` is chosen over `.failed` after
            // considering it. `.refreshed` here is the #7170 lie; but `.failed`
            // would be its mirror image. A superseded refresh was overtaken by a
            // newer load that is in flight and about to publish, so announcing a
            // failure would strand a "couldn't refresh" banner over content that is
            // about to be replaced — and the newer load reports its own outcome
            // through its own path. A refresh that cannot speak for the screen
            // withdraws rather than guessing in either direction.
            return .idle
        }
    }

    /// #10399 / #10094 / #11984 Path 1: the seeded deck must still revalidate
    /// when SwiftUI tears down its appearance task, AND when a saved preview is
    /// already painted on screen (`!items.isEmpty`), revalidation reconciles in
    /// place (`mayReorder: false`) rather than reshuffling or dropping cards
    /// under the reader (`allowReorder` remains true when `items.isEmpty`).
    @discardableResult
    @MainActor
    static func loadForInitialAppearance(_ model: DiscoverViewModel) async -> DiscoverLoadOutcome {
        await Task { @MainActor in await model.load(mayReorder: false) }.value
    }

    #if DEBUG
    /// #10399's runtime observation of the MOUNTED appearance task. Without the
    /// restored-deck runtime this is exactly ``loadForInitialAppearance``. With it,
    /// the same call is wrapped in a cancellation handler that only RECORDS that
    /// SwiftUI cancelled this task — it does not cancel, shield or replace
    /// anything — and the negative comparison arm awaits `load()` directly, the
    /// pre-#10399 shape.
    @MainActor
    static func loadForInitialAppearanceObservingRestoredDeck(
        _ model: DiscoverViewModel,
        runtime: FixedDiscoverRestoredDeck? = FixedDiscoverRestoredDeck.active
    ) async {
        guard let runtime, case .success(let arm) = runtime.arm else {
            await loadForInitialAppearance(model)
            return
        }
        runtime.record("appearance_owner_started", arm.rawValue)
        let outcome = await withTaskCancellationHandler {
            switch arm {
            case .current: return await loadForInitialAppearance(model)
            case .oldDirectLoad: return await model.load()
            }
        } onCancel: {
            runtime.record("appearance_owner_cancelled")
        }
        runtime.record("appearance_owner_returned", "outcome=\(outcome) task_cancelled=\(Task.isCancelled)")
    }
    #endif

    /// One refresh path, with one caller-supplied difference: where the reader
    /// ends up.
    ///
    /// MEASURED, not reasoned (journey run 2026-09-16, `PULLS 1`): pressing
    /// Refresh on the end card ran the refresh and left the reader stranded in
    /// the MIDDLE of a completely different feed. `refreshFeed()` resets
    /// `visibleCount` to 20, so the ~150-card page collapses; the scroll offset
    /// survives against content that has entirely changed; the end card itself
    /// unmounts (the fresh page-1 load sets `hasMore` back to true). So the
    /// reader pressed a button at the end of the feed and arrived, with no
    /// marker of any kind, part-way down a feed they had never seen. That reads
    /// as "something odd happened", not as "my refresh worked" — it is the same
    /// report as "no visible response", with a different cause.
    ///
    /// Pull-to-refresh does not need this: that reader is already at the top,
    /// and scrolling them there would be a no-op at best.
    private func proposalControls(
        for card: MachineryCardContract,
        bundle: FeedBundle? = nil
    ) -> MachineryProposalCardControls14353? {
        guard GroupingMachineryGate12288.canAccessMachinery(user: authManager.user),
              let groupingId = MachineryProposalHelper14353.groupingId(forSlug: card.slug) else {
            return nil
        }
        let meta = MachineryProposalHelper14353.memberMetadata(from: card, bundle: bundle)
        let currentUser = authManager.user
        return MachineryProposalCardControls14353(
            slug: card.slug,
            groupingId: groupingId,
            title: card.title,
            memberIds: meta.ids,
            memberNames: meta.names,
            verdict: machineryProposalVerdicts[groupingId],
            onSubmit: { label, why in
                let submission = MachineryProposalFeedbackSubmission14353(
                    groupingId: groupingId,
                    label: label,
                    why: why,
                    title: card.title,
                    memberIds: meta.ids,
                    memberNames: meta.names
                )
                let saved = try await APIClient.shared.submitMachineryProposalFeedback(
                    submission,
                    user: currentUser
                )
                await MainActor.run {
                    machineryProposalVerdicts[saved.groupingId] = saved
                }
                return saved
            }
        )
    }

    @MainActor
    private func reloadMachineryPreviewIfAuthorized(isExplicitRefresh: Bool = false) async {
        guard GroupingMachineryGate12288.canAccessMachinery(user: authManager.user) else {
            if !machineryPreviewItems.isEmpty {
                machineryPreviewItems = []
            }
            if !machineryProposalVerdicts.isEmpty {
                machineryProposalVerdicts = [:]
            }
            return
        }
        async let fetchedPreview = machineryPreviewLoader.loadPreview(user: authManager.user)
        async let fetchedVerdicts = APIClient.shared.fetchMachineryProposalFeedback(user: authManager.user)
        let fetched = (try? await fetchedPreview) ?? []
        if let loadedVerdicts = try? await fetchedVerdicts {
            machineryProposalVerdicts = loadedVerdicts
        }
        if DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview(
            hasPaintedFeedCards: !vm.items.isEmpty,
            isExplicitRefresh: isExplicitRefresh,
            currentlyDisplayedCount: machineryPreviewItems.count
        ) {
            machineryPreviewItems = fetched
        } else if !machineryPreviewItems.isEmpty {
            machineryPreviewItems = DiscoverDeckStabilityPolicy14228.updateMachineryPreviewInPlace(
                existing: machineryPreviewItems,
                incoming: fetched,
                key: \.id
            )
        }
    }

    @MainActor
    private func refreshFeed(returningToTopWith proxy: ScrollViewProxy? = nil) async {
        // First statement on purpose: the counter answers "did the reader's pull
        // reach this closure", which must not depend on anything below it
        // succeeding. See `rigRefreshCount`.
        rigRefreshCount &+= 1

        // #1472. Claimed and shown BEFORE the first `await`, so the press and the
        // press landing are the same frame for the reader. `footerRefreshPhase`
        // is read by the end card, which the pull-to-refresh reader cannot see —
        // harmless there, and the whole point at the bottom of the feed.
        footerRefreshGeneration &+= 1
        let generation = footerRefreshGeneration
        footerRefreshPhase = .refreshing

        // #7074 (installed 1.0.2 (33)): `visibleCount = 20` USED to be here, before
        // the load. It collapsed a ~130-card page under a reader standing on the end
        // card the instant they pressed Refresh — measured on a simulator journey:
        // the frame after the tap is mid-feed (an election card, the Super Bowl
        // futures), the end card and its "Refreshing…" control gone from the screen
        // for the whole wait. That is Alex's "after 1–2 seconds returned to the top"
        // with nothing on screen saying a refresh was underway. The collapse now
        // happens in the success arm below, in the same update as the return to the
        // top, so the reader watches their own press work until the answer lands —
        // and a refresh that fails never moves them at all.
        // A refresh AGES the dismiss store; it does not empty it (#5951).
        dismissedAt = Self.dismissStoreAfterRefresh(dismissedAt)
        dismissVersion &+= 1
        seenImpressions.removeAll()
        // 🔴 #7170 — THE LOAD IS UNSTRUCTURED ON PURPOSE, AND THIS IS THE LINE THAT
        // MAKES A PULL PUBLISH.
        //
        // MEASURED on `D2DA47A0`, badge reading `OUTCOME cancelled · FEED 1 → 1 ·
        // PULLS 0 → 1`: the pull's load ended at `load()`'s CANCELLATION terminal.
        // Not a superseded generation — #7170 named supersession and the
        // measurement refutes it; there is no competing load. `.refreshable`'s task
        // is torn down while the reader is still standing on Discover, which
        // cancels the URLSession request under it, and `load()` correctly abandons
        // quietly (L2-214 Item 2) — keeping content, showing no error.
        //
        // A structured child inherits that cancellation; an unstructured `Task`
        // does not. So the reader's request survives the teardown of the gesture
        // that started it, which is the only reading of "refresh" that makes sense:
        // they asked for fresh content, not for a request contingent on a spinner.
        //
        // `.value` is still awaited here, so nothing about the reader's experience
        // changes: `.refreshable` holds its spinner until this function returns,
        // exactly as before. And the generation guards inside `load()` are
        // untouched — a detached load that comes back into a newer generation still
        // discards its response rather than painting it.
        let outcome = await Task { @MainActor in await vm.load() }.value
        rigLastLoadOutcome = outcome

        // A later refresh claimed the control while this one was on the wire, so
        // this one no longer speaks for it — including its own outcome.
        guard generation == footerRefreshGeneration else { return }

        // #7170: the load's own verdict decides what the reader is told. The rule
        // is pure and lives in `refreshPhase(for:)` so it can be pinned by a test
        // instead of inferred from a screenshot.
        footerRefreshPhase = Self.refreshPhase(for: outcome)

        if footerRefreshPhase == .refreshed {
            // The fresh feed starts at its top. Only on SUCCESS: a failed
            // refresh leaves the reader's own content untouched, and yanking
            // them away from it would destroy their place to report a failure.
            //
            // The page collapses HERE, with the scroll, not before the load (see
            // the top of this function). The return-to-top itself is accepted on
            // installed 1.0.2 (33) (#7074, Alex's phone); its history — a bad
            // navigation-bar witness and runs on a cancelled load (#7170) — is on
            // the issue. The confirmation for a reader moved by this scroll is the
            // top safe-area notice in `body`, which no scroll offset can hide.
            visibleCount = 20
            orderingProfile = interactionProfile ?? DiscoverInteractionProfile.load()
            orderingProfileVersion &+= 1
            pullEpoch &+= 1
            await reloadMachineryPreviewIfAuthorized(isExplicitRefresh: true)
            if let proxy {
                ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { proxy.scrollTo(Self.feedTopAnchor, anchor: .top) }
            }
            // Deliberately NOT awaited by this function: `.refreshable` holds the
            // pull-to-refresh spinner — and the header with it — until the closure
            // it is given returns, so sleeping here would pin the top of the page
            // for the confirmation window on every pull.
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: UInt64(Self.refreshConfirmationWindow * 1_000_000_000))
                guard generation == footerRefreshGeneration, footerRefreshPhase == .refreshed else { return }
                footerRefreshPhase = .idle
            }
        }

        // #1472, the other half of "pull refresh completes". This awaited a
        // SECOND network round trip inside the `.refreshable` closure, which
        // means the reader's header stayed pinned down for its duration — and
        // nothing renders what it fetches. `resolutions` has exactly one reader
        // (the digest card at the top of this file's body) and that reader is
        // behind `ReleaseSurfaces.predictionsExperienceEnabled`, which is
        // `false` for the launch build. So in the shipping app this was a
        // write-only fetch holding a gesture open. Gated at both of its call
        // sites, not just this one.
        if ReleaseSurfaces.predictionsExperienceEnabled,
           let r = try? await APIClient.shared.fetchResolutions() {
            resolutions = r.resolutions
        }
    }

    static func stableGroupLikeKey(
        title: String,
        items: [FeedItem],
        kind: String?,
        theme: String?,
        collectionRef: FeedThemeCollectionRef?
    ) -> String {
        if let slug = collectionRef?.slug.trimmingCharacters(in: .whitespacesAndNewlines), !slug.isEmpty {
            return "group:collection:\(slug)"
        }
        if let primary = items.first {
            return "group:\(feedItemId(primary))"
        }
        return "group:\(kind ?? "group"):\(theme ?? ""):\(title)"
    }

    private func likeCard(key: String, item: FeedItem?, source: String) {
        performRightSwipeLike(key: key) {
            if let item {
                recordInteraction(for: item, action: .like, source: source)
            }
        }
    }

    private func likeCard(
        machineryEntry entry: MachineryPreviewEntry,
        card: MachineryCardContract,
        source: String
    ) {
        performRightSwipeLike(key: Self.machineryPreviewLikeKey(slug: card.slug)) {
            recordMachineryPreviewInteraction(entry: entry, card: card, action: .like, source: source)
        }
    }

    private func performRightSwipeLike(key: String, emitLike: () -> Void) {
        guard DiscoverGuestFeedbackGate.allowsFeedback(startedWith: feedbackAuthState, current: feedbackAuthState) else {
            return
        }
        let resolution = DiscoverLikeFeedbackRule420D.resolveRightSwipe(wasLiked: likedStore.isLiked(key))
        if resolution.nextLikedState {
            likedStore.markLiked(key)
        }
        if resolution.emittedAction == "like" {
            emitLike()
        }
        if feedbackAuthState == .signedOut {
            inviteSignInForFeedback()
        } else if showSwipeHint {
            ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { showSwipeHint = false }
            UserDefaults.standard.set(true, forKey: "discover_swipe_hinted")
        }
    }

    private func toggleLike(key: String, item: FeedItem?, source: String) {
        guard DiscoverGuestFeedbackGate.allowsFeedback(startedWith: feedbackAuthState, current: feedbackAuthState) else {
            if case .signedOut = feedbackAuthState {
                showFeedbackSignIn = true
            }
            return
        }
        let resolution = DiscoverLikeFeedbackRule420D.resolveHeartTap(wasLiked: likedStore.isLiked(key))
        if resolution.nextLikedState {
            likedStore.markLiked(key)
            if resolution.emittedAction == "like", let item {
                recordInteraction(for: item, action: .like, source: source)
            }
        } else {
            // Undo keeps the card on screen and records neutral `like_undo` (#13829), NEVER `.unlike`.
            likedStore.unmarkLiked(key)
            if resolution.emittedAction == "like_undo", let item {
                recordInteraction(for: item, action: .likeUndo, source: source)
            }
        }
    }

    private func likeAction(for item: FeedItem) -> DiscoverCardLikeAction420D {
        let key = itemId(item)
        let pinInfo: (type: String, id: Int)? = {
            if let e = item.event { return ("event", e.id) }
            if let f = item.futures { return ("future", f.id) }
            return nil
        }()
        let shareURL: URL = {
            if let e = item.event {
                return URL(string: eventShareURL(e.id, surface: .card)) ?? bainLuckFallbackURL
            }
            if let f = item.futures {
                return URL(string: futuresShareURL(f.id, surface: .card)) ?? bainLuckFallbackURL
            }
            if let slug = CardContextMenu.collectionSlug(for: item) {
                return URL(string: collectionShareURL(slug, surface: .card)) ?? bainLuckFallbackURL
            }
            return bainLuckFallbackURL
        }()
        let name = itemName(item)
        let message = feedItemShareMessage(item)
        return DiscoverCardLikeAction420D(
            itemKey: key,
            isLiked: likedStore.isLiked(key),
            pinType: pinInfo?.type,
            pinId: pinInfo?.id,
            shareURL: shareURL,
            shareTitle: name,
            shareMessage: message,
            onToggle: { toggleLike(key: key, item: item, source: "card") },
            onShare: { recordInteraction(for: item, action: .share, source: ShareSurface.discoverCard.rawValue) }
        )
    }

    private func groupLikeAction(
        title: String,
        items: [FeedItem],
        kind: String?,
        theme: String?,
        collectionRef: FeedThemeCollectionRef?
    ) -> DiscoverCardLikeAction420D {
        let key = Self.stableGroupLikeKey(
            title: title,
            items: items,
            kind: kind,
            theme: theme,
            collectionRef: collectionRef
        )
        let primary = items.first
        let slug = Self.groupCollectionSlug(
            title: title,
            kind: kind,
            theme: theme,
            collectionRef: collectionRef,
            groupItems: items,
            feedItems: vm.items
        )
        let shareURL: URL = {
            if let slug {
                return URL(string: collectionShareURL(slug, surface: .card)) ?? bainLuckFallbackURL
            }
            if let f = primary?.futures {
                return URL(string: futuresShareURL(f.id, surface: .card)) ?? bainLuckFallbackURL
            }
            if let e = primary?.event {
                return URL(string: eventShareURL(e.id, surface: .card)) ?? bainLuckFallbackURL
            }
            return bainLuckFallbackURL
        }()
        let pinInfo: (type: String, id: Int)? = {
            guard slug == nil else { return nil }
            if let f = primary?.futures { return ("future", f.id) }
            if let e = primary?.event { return ("event", e.id) }
            return nil
        }()
        let effectiveRef = collectionRef
            ?? primary?.bundle?.roundupCollectionRef
            ?? primary?.bundle?.themeCollectionRef
        let shareSentence = bundleShareMessage(
            title: title,
            items: items,
            kind: kind,
            collectionRef: effectiveRef,
            isPairedComparison: primary?.bundle?.pairedMetricSet != nil
                || primary?.bundle?.roundupContract?.pairedMetricSet != nil
        )
        return DiscoverCardLikeAction420D(
            itemKey: key,
            isLiked: likedStore.isLiked(key),
            pinType: pinInfo?.type,
            pinId: pinInfo?.id,
            shareURL: shareURL,
            shareTitle: title,
            shareMessage: shareSentence,
            onToggle: { toggleLike(key: key, item: primary, source: "card") },
            onShare: {
                if let primary {
                    recordInteraction(for: primary, action: .share, source: ShareSurface.discoverCard.rawValue)
                } else if let slug {
                    ShareInstrumentation.recordShareOpened(
                        itemType: "collection",
                        itemId: slug,
                        itemName: title,
                        category: nil,
                        surface: .discoverCard
                    )
                }
            }
        )
    }

    static func machineryPreviewLikeKey(slug: String) -> String {
        "group:collection:\(slug.trimmingCharacters(in: .whitespacesAndNewlines))"
    }

    static func machineryPreviewDismissKey(slug: String) -> String {
        "bundle:\(slug.trimmingCharacters(in: .whitespacesAndNewlines))"
    }

    static func machineryPreviewCategory(for entry: MachineryPreviewEntry) -> String {
        let defined = entry.definition.category
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        if !defined.isEmpty {
            return defined
        }
        if let firstSegment = entry.machineryCard?.kicker
            .split(separator: "·", maxSplits: 1)
            .first?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased(),
           !firstSegment.isEmpty {
            return firstSegment
        }
        return "other"
    }

    /// Preserves `#13111` follow-up 2: unpublished preview sets must never offer Copy Link or Share.
    static func machineryPreviewShareURL(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract
    ) -> URL? {
        guard entry.container?.state == .published else { return nil }
        let slug = card.slug.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !slug.isEmpty else { return nil }
        return URL(string: collectionShareURL(slug, surface: .card))
    }

    static func visibleMachineryPreviewEntries(
        _ entries: [MachineryPreviewEntry],
        servedSlugs: Set<String>,
        dismissedAt: [String: TimeInterval],
        now: TimeInterval = Date().timeIntervalSince1970
    ) -> [MachineryPreviewEntry] {
        let cutoff = now - dismissTTL
        return entries.filter { entry in
            guard let card = entry.machineryCard else { return false }
            let slug = card.slug.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !slug.isEmpty, !servedSlugs.contains(slug) else { return false }
            let bundleKey = machineryPreviewDismissKey(slug: slug)
            if let dismissed = dismissedAt[bundleKey], dismissed >= cutoff {
                return false
            }
            if let bareDismissed = dismissedAt[slug], bareDismissed >= cutoff {
                return false
            }
            return true
        }
    }

    @ViewBuilder
    private func machineryPreviewCard(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract
    ) -> some View {
        DiscoverGroupedSwipeContainer13668(
            onSwipeLeft: {
                recordMachineryPreviewInteraction(
                    entry: entry,
                    card: card,
                    action: .unlike,
                    source: "swipe"
                )
                hideForSession(Self.machineryPreviewDismissKey(slug: card.slug))
            },
            onSwipeRight: {
                likeCard(machineryEntry: entry, card: card, source: "swipe")
            },
            onRequiresSignIn: inviteSignInForFeedback
        ) { tapGuard in
            MachineryDiscoverEntryCardView(
                card: card,
                pairedMetricSet: entry.pairedMetricSet,
                proposalControls: proposalControls(for: card),
                onOpenContainer: { slug, _ in
                    guard tapGuard.allowsTap() else { return }
                    recordMachineryPreviewInteraction(
                        entry: entry,
                        card: card,
                        action: .detailOpen,
                        source: "card"
                    )
                    navigationPath.append(Route.containerHub(slug: slug, name: entry.displayName))
                },
                onOpenMarket: { marketId in
                    guard tapGuard.allowsTap() else { return }
                    recordMachineryPreviewInteraction(
                        entry: entry,
                        card: card,
                        action: .detailOpen,
                        source: "card"
                    )
                    navigationPath.append(Route.futuresDetail(id: marketId))
                }
            )
            .environment(\.discoverCardLikeAction420D, machineryPreviewLikeAction(entry: entry, card: card))
        }
        .contextMenu {
            discoverMachineryPreviewCardMenu(entry: entry, card: card)
        }
    }

    private func machineryPreviewLikeAction(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract
    ) -> DiscoverCardLikeAction420D {
        let key = Self.machineryPreviewLikeKey(slug: card.slug)
        return DiscoverCardLikeAction420D(
            itemKey: key,
            isLiked: likedStore.isLiked(key),
            pinType: nil,
            pinId: nil,
            shareURL: Self.machineryPreviewShareURL(entry: entry, card: card),
            shareTitle: card.title,
            shareMessage: card.title,
            onToggle: { toggleMachineryPreviewLike(entry: entry, card: card, source: "card") },
            onShare: {
                recordMachineryPreviewInteraction(
                    entry: entry,
                    card: card,
                    action: .share,
                    source: ShareSurface.discoverCard.rawValue
                )
                ShareInstrumentation.recordShareOpened(
                    itemType: "collection",
                    itemId: card.slug,
                    itemName: card.title,
                    category: Self.machineryPreviewCategory(for: entry),
                    surface: .discoverCard
                )
            }
        )
    }

    private func toggleMachineryPreviewLike(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract,
        source: String
    ) {
        guard DiscoverGuestFeedbackGate.allowsFeedback(startedWith: feedbackAuthState, current: feedbackAuthState) else {
            if case .signedOut = feedbackAuthState {
                showFeedbackSignIn = true
            }
            return
        }
        let key = Self.machineryPreviewLikeKey(slug: card.slug)
        let resolution = DiscoverLikeFeedbackRule420D.resolveHeartTap(wasLiked: likedStore.isLiked(key))
        if resolution.nextLikedState {
            likedStore.markLiked(key)
            if resolution.emittedAction == "like" {
                recordMachineryPreviewInteraction(entry: entry, card: card, action: .like, source: source)
            }
        } else {
            likedStore.unmarkLiked(key)
            if resolution.emittedAction == "like_undo" {
                recordMachineryPreviewInteraction(entry: entry, card: card, action: .likeUndo, source: source)
            }
        }
    }

    private func hideForSession(_ id: String) {
        hideForSession(ids: [id])
    }

    private func hideForSession(ids: [String]) {
        // 612 / Call 133: when signed out, dismissing removes the card for this
        // visit only (in memory, never persisted to UserDefaults) and offers
        // the sign-in invite at most once per visit.
        let isSignedIn: Bool = {
            if case .signedIn = feedbackAuthState { return true }
            return false
        }()
        guard isSignedIn || feedbackAuthState == .signedOut else { return }
        let now = Date().timeIntervalSince1970
        for id in ids { dismissedAt[id] = now }
        if isSignedIn {
            Self.saveDismissed(dismissedAt)
        }
        // Bump BEFORE the groupedItems read below so the count reflects the
        // just-dismissed card (the memo would otherwise return the pre-dismiss
        // presentation).
        dismissVersion &+= 1
        if visibleCount >= max(groupedItems.count - 8, 0) {
            visibleCount += 20
            Task { await vm.loadMoreIfNeeded() }
        }
        // #5453: a dismissal that takes the page under the floor asks the SERVER
        // for more, not the local buffer.
        //
        // Pagination was scroll-driven only (`idx == pageGrouped.count - 3` and
        // friends), and swiping does not scroll — so the local list shrank under
        // the reader with nothing ever fetching more, until the floor started
        // recycling his rejects to meet itself. The condition above fires on
        // where he has SCROLLED to; this one fires on how much undismissed
        // material is LEFT, which is the quantity the floor actually reacts to.
        //
        // The server excludes everything he has swiped (`feed.py` hard-skips
        // dismissed ids before the recycle check, and propagates by story key and
        // group id for 14 days), so the next page is genuinely new material.
        // `loadMoreIfNeeded` is a no-op when a load is already in flight or
        // `hasMore` is false, and the `hasMore` test here keeps a swipe at the
        // true end of the feed from firing a request that cannot return anything.
        if vm.hasMore,
           Self.undismissedEligibleCount(in: vm.items, dismissedAt: dismissedAt) < Self.feedFloor {
            Task { await vm.loadMoreIfNeeded() }
        }
        if feedbackAuthState == .signedOut {
            inviteSignInForFeedback()
            AccountPitchMomentController14536.shared.recordGuestSwipe(isAuthenticated: false)
        } else if showSwipeHint {
            ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { showSwipeHint = false }
            UserDefaults.standard.set(true, forKey: "discover_swipe_hinted")
        }
    }

    private var feedbackAuthState: DiscoverGuestFeedbackGate.AuthState {
        DiscoverGuestFeedbackGate.authState(
            userId: authManager.user.map { String($0.id) },
            isLoading: authManager.isLoading
        )
    }

    private func inviteSignInForFeedback() {
        if guestFeedbackGate.requestInvitation(current: feedbackAuthState) {
            showFeedbackSignIn = true
        }
    }

    /// Emit the on-screen first-render milestone once per RENDER GENERATION (L2-206
    /// Item 3 / L2-212 Item 2), when the first eligible card actually appears OR when
    /// the view model stamps a new render generation — deliberately distinct from the
    /// view model's data-ready milestone so a fast model assignment is never reported
    /// as a fast first paint.
    private func emitFirstRenderIfNeeded() {
        // Bind the emission to the view model's IMMUTABLE render generation (L2-210
        // Item 2 / C72; L2-212 Item 2 / C76): the once-only guard keys on the
        // generation's own id, and BOTH the provenance and the item count reported
        // come from that frozen token — never a live `vm.items.count`/
        // `vm.isShowingCachedContent` read that a later generation, a same-card-ID row
        // reuse, navigation, or a model mutation could have changed between data-ready
        // and this callback. The elapsed time is measured from the token's OWN frozen
        // `startedAt`, never a mutable view-level load-start. An empty generation
        // (nil / itemCount 0) emits nothing, keeping data-ready (the model milestone)
        // distinct from the on-screen first-card render.
        guard let decision = DiscoverFirstRender.generationDecision(
            generation: vm.firstRenderGeneration,
            lastEmittedGenerationId: lastEmittedRenderGenerationId,
            now: Date()
        ) else { return }
        lastEmittedRenderGenerationId = decision.generation.generation
        AnalyticsService.trackDiscoverFirstRender(
            firstRenderMs: decision.ms,
            fromCache: decision.generation.fromCache,
            itemCount: decision.generation.itemCount
        )
    }

    private static func loadDismissed() -> [String: TimeInterval] {
        let cutoff = Date().timeIntervalSince1970 - dismissTTL
        // Live entries: drop anything past the 14-day TTL on load (#1221).
        let raw = UserDefaults.standard.dictionary(forKey: "discover_dismissed_v2") as? [String: Double] ?? [:]
        var live = raw.filter { $0.value >= cutoff }
        // One-time migration of the legacy timestamp-less Set: stamp survivors
        // "now" so they still decay out over the next 14 days instead of
        // persisting forever, then retire the old key.
        if live.isEmpty, let legacy = UserDefaults.standard.stringArray(forKey: "discover_dismissed"), !legacy.isEmpty {
            let now = Date().timeIntervalSince1970
            for id in legacy.suffix(dismissCap) { live[id] = now }
            UserDefaults.standard.removeObject(forKey: "discover_dismissed")
            UserDefaults.standard.set(live, forKey: "discover_dismissed_v2")
        }
        return live
    }

    private static func saveDismissed(_ store: [String: TimeInterval]) {
        let cutoff = Date().timeIntervalSince1970 - dismissTTL
        var live = store.filter { $0.value >= cutoff }
        if live.count > dismissCap {
            let keep = live.sorted { $0.value > $1.value }.prefix(dismissCap)
            live = Dictionary(uniqueKeysWithValues: keep.map { ($0.key, $0.value) })
        }
        UserDefaults.standard.set(live, forKey: "discover_dismissed_v2")
    }

    private static func loadDailyGuesses() -> Int {
        let today = Self.todayKey()
        return UserDefaults.standard.integer(forKey: today)
    }

    private func incrementDaily() {
        let today = Self.todayKey()
        dailyGuesses += 1
        UserDefaults.standard.set(dailyGuesses, forKey: today)
    }

    private static func todayKey() -> String {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        return "daily_guesses_\(fmt.string(from: Date()))"
    }

    private var challengeItems: [FeedItem] {
        groupedItems.compactMap { grouped in
            guard case .single(let item) = grouped else { return nil }
            if item.type == "futures", item.futures?.topOutcomes?.first?.probability != nil {
                return item
            }
            if item.type == "event", item.event?.currentOdds?.homeProbability != nil {
                return item
            }
            return nil
        }
        .prefix(DAILY_GOAL)
        .map { $0 }
    }

    @ViewBuilder
    private func discoverGroupCardMenu(
        title: String,
        items: [FeedItem],
        kind: String?,
        theme: String?,
        collectionRef: FeedThemeCollectionRef?
    ) -> some View {
        let isSignedIn: Bool = {
            if case .signedIn = feedbackAuthState { return true }
            return false
        }()
        let lessLikeThisAction: () -> Void = {
            guard case .signedIn = feedbackAuthState else {
                inviteSignInForFeedback()
                return
            }
            if let primary = items.first {
                recordInteraction(for: primary, action: .unlike, source: "context_menu")
            }
            hideForSession(ids: Self.dismissKeys(forGroupOf: items))
        }

        if let setSlug = Self.groupCollectionSlug(
            title: title,
            kind: kind,
            theme: theme,
            collectionRef: collectionRef,
            groupItems: items,
            feedItems: vm.items
        ) {
            let effectiveRef = collectionRef
                ?? items.first?.bundle?.roundupCollectionRef
                ?? items.first?.bundle?.themeCollectionRef
            let shareSentence = bundleShareMessage(
                title: title,
                items: items,
                kind: kind,
                collectionRef: effectiveRef,
                isPairedComparison: items.first?.bundle?.pairedMetricSet != nil
                    || items.first?.bundle?.roundupContract?.pairedMetricSet != nil
            )
            CollectionContextMenuItems(
                slug: setSlug,
                shareSentence: shareSentence,
                onCopyLink: {
                    if let primary = items.first {
                        recordInteraction(for: primary, action: .share, source: "copy_link")
                    }
                },
                onShare: {
                    if let primary = items.first {
                        recordInteraction(for: primary, action: .share, source: ShareSurface.discoverCard.rawValue)
                    } else {
                        ShareInstrumentation.recordShareOpened(
                            itemType: "collection",
                            itemId: setSlug,
                            itemName: title,
                            category: nil,
                            surface: .discoverCard
                        )
                    }
                },
                onLessLikeThis: isSignedIn ? lessLikeThisAction : nil
            )
        } else if isSignedIn {
            Button {
                lessLikeThisAction()
            } label: {
                Label("Less Like This", systemImage: "hand.thumbsdown")
            }
        }
    }

    @ViewBuilder
    private func discoverMachineryPreviewCardMenu(
        entry: MachineryPreviewEntry,
        card: MachineryCardContract
    ) -> some View {
        let isSignedIn: Bool = {
            if case .signedIn = feedbackAuthState { return true }
            return false
        }()
        let lessLikeThisAction: () -> Void = {
            guard case .signedIn = feedbackAuthState else {
                inviteSignInForFeedback()
                return
            }
            recordMachineryPreviewInteraction(
                entry: entry,
                card: card,
                action: .unlike,
                source: "context_menu"
            )
            hideForSession(Self.machineryPreviewDismissKey(slug: card.slug))
        }

        if Self.machineryPreviewShareURL(entry: entry, card: card) != nil {
            CollectionContextMenuItems(
                slug: card.slug,
                onCopyLink: {
                    recordMachineryPreviewInteraction(
                        entry: entry,
                        card: card,
                        action: .share,
                        source: "copy_link"
                    )
                },
                onShare: {
                    recordMachineryPreviewInteraction(
                        entry: entry,
                        card: card,
                        action: .share,
                        source: ShareSurface.discoverCard.rawValue
                    )
                    ShareInstrumentation.recordShareOpened(
                        itemType: "collection",
                        itemId: card.slug,
                        itemName: card.title,
                        category: Self.machineryPreviewCategory(for: entry),
                        surface: .discoverCard
                    )
                },
                onLessLikeThis: isSignedIn ? lessLikeThisAction : nil
            )
        } else if isSignedIn {
            Button {
                lessLikeThisAction()
            } label: {
                Label("Less Like This", systemImage: "hand.thumbsdown")
            }
        }
    }

    @ViewBuilder
    private func discoverCardMenu(_ item: FeedItem) -> some View {
        let isSignedIn: Bool = {
            if case .signedIn = feedbackAuthState { return true }
            return false
        }()
        CardContextMenu(
            item: item,
            shareSurface: .menu,
            showsShareSectionDivider: false,
            onCopyLink: { _ in
                recordInteraction(for: item, action: .share, source: "copy_link")
            },
            onShare: { _ in
                recordInteraction(for: item, action: .share, source: ShareSurface.discoverCard.rawValue)
            },
            onLessLikeThis: isSignedIn ? {
                guard case .signedIn = feedbackAuthState else {
                    inviteSignInForFeedback()
                    return
                }
                recordInteraction(for: item, action: .unlike, source: "context_menu")
                hideForSession(itemId(item))
            } : nil
        )
    }

}

// MARK: - Expandable Context

struct ExpandableNativeContextText: View {
    let text: String
    let expandedText: String?
    let font: Font
    var onExpand: (() -> Void)? = nil
    var onCollapse: (() -> Void)? = nil
    @State private var expanded = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @ScaledMetric(relativeTo: .subheadline) private var contextSizeAX: CGFloat = 15

    private var compactText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var fullText: String {
        (expandedText ?? text).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canExpand: Bool {
        fullText != compactText || compactText.count > 130
    }

    var body: some View {
        let isAX = dynamicTypeSize.isAccessibilitySize
        VStack(alignment: .leading, spacing: 4) {
            Text(expanded || !canExpand ? fullText : compactText)
                .font(isAX ? .system(size: min(contextSizeAX, 24)) : font)
                .foregroundStyle(DS.textSecondaryReadable)
                .lineLimit((expanded || isAX) ? nil : 2)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)

            if canExpand {
                Button {
                    expanded.toggle()
                    if expanded {
                        onExpand?()
                    } else {
                        onCollapse?()
                    }
                } label: {
                    Text(expanded ? "Show less" : "See more")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.blue)
                }
                .buttonStyle(.plain)
            }
        }
    }
}

// MARK: - Group Card

struct NativeGroupCard: View {
    let title: String
    let items: [FeedItem]
    var kind: String? = nil
    var theme: String? = nil
    var onOpenCollection: (() -> Void)? = nil
    var sharedQuestion: String? = nil
    /// #9925: present only when the server proved this theme's preview sits on a
    /// published, complete collection (`FeedBundle.themeCollectionRef`).
    var collectionRef: FeedThemeCollectionRef? = nil
    /// #12840 / #12825: served bundle banner art (`image_url`, `image_presentation`, `image_monogram`).
    var imageUrl: String? = nil
    var imagePresentation: String? = nil
    var imageMonogram: DiscoverImageMonogram? = nil
    var preloadedBannerImages: [URL: Image] = [:]
    @Binding var navigationPath: NavigationPath
    @State private var expanded = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverNarrowTwoColumn13914) private var isNarrowTwoColumn
    @Environment(\.colorScheme) private var colorScheme
    @ScaledMetric(relativeTo: .caption2) private var eyebrowFontSize: CGFloat = 11
    @Environment(\.discoverGroupBundleArt12840) private var envBundleArt
    @Environment(\.discoverGroupOnOpenCollection13094) private var envOnOpenCollection
    @Environment(\.discoverSwipeTapGuard13668) private var tapGuard
    @Environment(\.discoverCardLikeAction420D) private var likeAction
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion

    private var category: String {
        items.first?.futures?.llmSportCategory?.lowercased() ?? ""
    }

    private var canExpand: Bool {
        guard collectionRef == nil else { return false }
        return DiscoverGroupRows.canExpand(itemCount: items.count, kind: kind)
    }

    static func tapDestinationRoute(collectionRef: FeedThemeCollectionRef?, marketId: Int? = nil) -> Route? {
        if let collectionRef {
            return DiscoverGroupRows.collectionRoute(for: collectionRef)
        }
        if let marketId {
            return .futuresDetail(id: marketId)
        }
        return nil
    }

    private func openContainer(_ ref: FeedThemeCollectionRef) {
        guard tapGuard?.allowsTap() != false else { return }
        (onOpenCollection ?? envOnOpenCollection)?()
        navigationPath.append(DiscoverGroupRows.collectionRoute(for: ref))
    }

    private var isDark: Bool {
        colorScheme == .dark
    }

    private var cardSurfaceColor: Color {
        isDark ? Color.cardBackground : DS.cardBg
    }

    private var primaryInk: Color {
        isDark ? Color.primary : DS.textPrimary
    }

    private var secondaryReadableInk: Color {
        isDark ? Color(hex: "#94A3B8") : DS.textSecondaryReadable
    }

    private var secondaryInk: Color {
        isDark ? Color(hex: "#94A3B8") : DS.textSecondary
    }

    private var mutedInk: Color {
        isDark ? Color(hex: "#64748B") : DS.textMuted
    }

    private var accentLinkInk: Color {
        isDark ? Color(hex: "#60A5FA") : DS.blueReadable
    }

    private var borderInk: Color {
        isDark ? Color.white.opacity(0.12) : DS.border
    }

    private var expandedTrayColor: Color {
        isDark ? Color.cardBackgroundDark : DS.surface
    }

    private var resolvedBanner: DiscoverBundleVisual12840.ResolvedBanner {
        DiscoverBundleVisual12840.resolve(
            title: title,
            sharedQuestion: sharedQuestion,
            category: category,
            bundleImageUrl: imageUrl ?? envBundleArt.imageUrl,
            bundlePresentation: imagePresentation ?? envBundleArt.imagePresentation,
            bundleMonogram: imageMonogram ?? envBundleArt.imageMonogram,
            items: items
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            if let collectionRef {
                DiscoverGroupBannerView12840(
                    resolved: resolvedBanner,
                    category: category,
                    preloadedImages: preloadedBannerImages
                )
                .contentShape(Rectangle())
                .onTapGesture { openContainer(collectionRef) }
                .accessibilityIdentifier("discover.group.banner")
            } else {
                DiscoverGroupBannerView12840(
                    resolved: resolvedBanner,
                    category: category,
                    preloadedImages: preloadedBannerImages
                )
            }

            if let collectionRef {
                groupHeaderContent
                    .onTapGesture { openContainer(collectionRef) }
                    .accessibilityAddTraits(.isButton)
                    .accessibilityIdentifier("discover.group.header")
            } else if canExpand {
                Button {
                    guard tapGuard?.allowsTap() != false else { return }
                    ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: accessibilityReduceMotion) { expanded.toggle() }
                } label: {
                    groupHeaderContent
                }
                .buttonStyle(.plain)
                .accessibilityValue(expanded ? "Expanded" : "Collapsed")
            } else {
                groupHeaderContent
            }

            Divider()
            if expanded && kind != "comparison" && collectionRef == nil {
                // The already-hydrated members reuse their ordinary full cards,
                // including their existing destination, imagery and live prices.
                VStack(spacing: 12) {
                    ForEach(items, id: \.id) { item in fullCard(item) }
                }
                .padding(12)
                .background(expandedTrayColor)
            } else {
                let visibleItems = Array(items.prefix(DiscoverGroupRows.visibleCount(itemCount: items.count, expanded: expanded)))
                let renderableItems = visibleItems.filter { $0.futures != nil || $0.event != nil }
                ForEach(renderableItems, id: \.id) { item in
                    if let data = item.futures {
                        compactRow(data)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 12)
                    } else if let event = item.event {
                        compactEventRow(event)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 12)
                    }
                    if item.id != renderableItems.last?.id {
                        Divider().padding(.horizontal, 14)
                    }
                }
            }

            if collectionRef == nil,
               let footer = DiscoverGroupRows.footerTitle(memberTypes: items.map(\.type), kind: kind, expanded: expanded) {
                Divider()
                Button {
                    guard tapGuard?.allowsTap() != false else { return }
                    ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { expanded = true }
                } label: {
                    // #12364 — readable blue, and the whole 44 pt row is the button.
                    Text(footer)
                        .font(.caption.weight(.medium))
                        .foregroundStyle(accentLinkInk)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }

            // #9925: outside both branches, as on web — the whole collection is
            // one tap away whether the reader is peeking or reading every member.
            if let collectionRef {
                Divider()
                collectionRow(collectionRef)
            }

            if let likeAction {
                DiscoverCardActionBar420D(actions: likeAction, topDivider: true, surfaceColor: cardSurfaceColor)
            }
        }
        .background(cardSurfaceColor)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(borderInk, lineWidth: 0.5))
        .shadow(color: .black.opacity(isDark ? 0.22 : 0.05), radius: 8, x: 0, y: 3)
        .contentShape(RoundedRectangle(cornerRadius: 16))
        .onTapGesture {
            if let collectionRef {
                openContainer(collectionRef)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(collectionRef.map { "discover.group.card.\($0.slug)" } ?? "discover.group.card")
    }

    private var groupHeaderContent: some View {
        let isAX = dynamicTypeSize.isAccessibilitySize
        return HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(DiscoverBundleVisual12840.eyebrowEmoji(title: title, category: category)).accessibilityHidden(true)
                    Text(title.uppercased())
                        .font(isAX ? .system(size: min(eyebrowFontSize, 18), weight: .bold) : .caption2.weight(.bold))
                        .tracking(isAX ? 0 : 0.8)
                        .foregroundStyle(secondaryReadableInk)
                        .lineLimit((isAX || isNarrowTwoColumn) ? nil : 2)
                        .minimumScaleFactor(isAX ? 0.85 : 1.0)
                        .fixedSize(horizontal: false, vertical: true)
                    if !isAX && sharedQuestion?.isEmpty != false {
                        Text("\(items.count)")
                            .font(.caption2)
                            .foregroundStyle(secondaryReadableInk)
                    }
                }
                if let sharedQuestion, !sharedQuestion.isEmpty {
                    Text(sharedQuestion)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(primaryInk)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if isAX && sharedQuestion?.isEmpty != false {
                HStack(spacing: 6) {
                    Text("\(items.count)")
                        .font(.system(size: min(eyebrowFontSize, 18), weight: .semibold).monospacedDigit())
                        .foregroundStyle(secondaryReadableInk)
                    if canExpand {
                        Image(systemName: "chevron.down")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(mutedInk)
                            .rotationEffect(.degrees(expanded ? 180 : 0))
                    }
                }
            } else if canExpand {
                Image(systemName: "chevron.down")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(mutedInk)
                    .rotationEffect(.degrees(expanded ? 180 : 0))
            }
        }
        .padding(14)
        .contentShape(Rectangle())
    }

    /// The existing hub route on the card's own stack, so Back returns to this
    /// card where the reader left it. A Button, like the footer: a
    /// Keep an `.onTapGesture` gated by `DiscoverSwipeTapGuard13668` — both a
    /// `NavigationLink` and a `Button` can fire on touch-up after a swipe (#7074, #13668).
    private func collectionRow(_ ref: FeedThemeCollectionRef) -> some View {
        let countOnOwnLine = dynamicTypeSize.isAccessibilitySize
        let layout = countOnOwnLine
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(spacing: 12))
        return layout {
            Text(DiscoverGroupRows.collectionTitle(for: ref))
                .font(.caption.weight(.medium))
                .foregroundStyle(accentLinkInk)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 2) {
                Text(DiscoverGroupRows.collectionCountLabel(for: ref))
                    .font(.caption)
                    .foregroundStyle(secondaryReadableInk)
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(mutedInk)
                    .accessibilityHidden(true)
            }
            .fixedSize()
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .contentShape(Rectangle())
        .onTapGesture { openContainer(ref) }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel(DiscoverGroupRows.collectionTitle(for: ref))
        .accessibilityValue(DiscoverGroupRows.collectionCountLabel(for: ref))
        .accessibilityIdentifier("discover.group.collection")
    }

    private func compactRow(_ data: FeedFuturesData) -> some View {
        let summary = DiscoverGroupRows.compactSummary(for: data)
        let hasMark = summary.sourceMark?.draws == true
        let isAX = dynamicTypeSize.isAccessibilitySize
        let rowLayout = isAX
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        return rowLayout {
            VStack(alignment: .leading, spacing: 4) {
                Text(data.name)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(primaryInk)
                    .lineLimit((isAX || isNarrowTwoColumn) ? nil : 3)
                    .fixedSize(horizontal: false, vertical: true)
                if let label = summary.label {
                    Text(label)
                        .font(.caption)
                        .foregroundStyle(secondaryInk)
                        .lineLimit((isAX || isNarrowTwoColumn) ? nil : 2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if let probability = summary.probability {
                VStack(alignment: isAX ? .leading : .trailing, spacing: 4) {
                    HStack(alignment: .center, spacing: 4) {
                        DiscoverPlainRowPercentPill13551(
                            label: formatProbability(probability, renderedPercent: summary.renderedPercent)
                        )
                        if let mark = SourceMarkButton(
                            summary.sourceMark,
                            number: summary.sourceMark?.state == .settled ? nil : probability,
                            renderedPercent: summary.sourceMark?.state == .settled ? nil : summary.renderedPercent,
                            subject: summary.label,
                            numberSize: 16,
                            compactRow: true
                        ) {
                            mark.buttonStyle(.borderless)
                        }
                    }
                    MovementBadge(movement: summary.movement)
                }
                .frame(minWidth: 58, alignment: isAX ? .leading : .trailing)
                .layoutPriority(isAX ? 0 : 1)
            }
        }
        .contentShape(Rectangle())
        // Keep the existing tap gesture: a NavigationLink here turns a swipe
        // into navigation on touch-up (#7074). Ruling 31: A (#13094): when the
        // grouped card has a container, tapping anywhere on the card opens it.
        .onTapGesture {
            guard tapGuard?.allowsTap() != false else { return }
            if let collectionRef {
                openContainer(collectionRef)
            } else if let route = Self.tapDestinationRoute(collectionRef: nil, marketId: data.id) {
                navigationPath.append(route)
            }
        }
        .accessibilityElement(children: hasMark ? .contain : .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityIdentifier(NativeCompactFuturesRow.rowIdentifier)
    }

    private func compactEventRow(_ event: FeedEventData) -> some View {
        let short = TeamShortName.shortPair(
            away: event.awayTeam,
            home: event.homeTeam,
            awayServed: event.awayTeamData?.abbreviation,
            homeServed: event.homeTeamData?.abbreviation,
            sportKey: event.sport
        )
        let cardOdds = CompactGameCard12616.currentOddsForCard(event)
        let isLive = event.status == "live"
        let subtitle: String = {
            if isLive, let awayScore = event.awayScore, let homeScore = event.homeScore {
                return "Live · \(awayScore)–\(homeScore)"
            }
            return event.sportName ?? sportDisplayName(for: event.sport)
        }()
        let isAX = dynamicTypeSize.isAccessibilitySize
        return VStack(alignment: .leading, spacing: 4) {
            if let awayProb = cardOdds?.awayProbability, let homeProb = cardOdds?.homeProbability {
                let awayText = formatProbability(awayProb, renderedPercent: cardOdds?.awayRenderedPercent)
                let homeText = formatProbability(homeProb, renderedPercent: cardOdds?.homeRenderedPercent)
                if isAX {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("\(short.away)\u{00A0}\(awayText)")
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                            .foregroundStyle(primaryInk)
                            .lineLimit(nil)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("\(short.home)\u{00A0}\(homeText)")
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                            .foregroundStyle(primaryInk)
                            .lineLimit(nil)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    Text("\(short.away)\u{00A0}\(awayText) · \(short.home)\u{00A0}\(homeText)")
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(primaryInk)
                        .lineLimit(nil)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                Text("\(short.away) at \(short.home)")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(primaryInk)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(subtitle)
                .font(.caption)
                .foregroundStyle(secondaryInk)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .onTapGesture {
            guard tapGuard?.allowsTap() != false else { return }
            if let collectionRef {
                openContainer(collectionRef)
            } else {
                navigationPath.append(Route.eventDetail(id: event.id))
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    @ViewBuilder
    private func fullCard(_ item: FeedItem) -> some View {
        if let data = item.futures {
            switch DiscoverGroupRows.fullCardStyle(for: data) {
            case .heatmap:
                HeatMapCardView(data: data, navigationPath: $navigationPath)
            case .distribution:
                DistributionCardView(data: data, navigationPath: $navigationPath)
            case .comparison:
                ComparisonCardView(data: data, navigationPath: $navigationPath)
            case .futures:
                NativeFuturesDiscoverCard(
                    data: data,
                    feedContext: DiscoverCaption.feedCaption(contextSummary: item.contextSummary, headline: item.headline, reason: item.reason, hookDescription: data.hookDescription),
                    expandedContext: DiscoverCaption.firstMeaningful([data.hookDescription, item.reason, item.headline]),
                    navigationPath: $navigationPath
                )
            }
        }
    }
}

private struct NativeComparisonBundleRows: View {
    let items: [FeedItem]
    let theme: String?

    var body: some View {
        VStack(spacing: 10) {
            ForEach(items, id: \.id) { item in
                if let futures = item.futures {
                    if theme == "ipo_valuation" {
                        NativeIPOComparisonRow(data: futures)
                    } else {
                        NativeThresholdComparisonRow(data: futures)
                    }
                }
            }
        }
    }
}

private struct NativeIPOComparisonRow: View {
    let data: FeedFuturesData

    private var points: [FeedDiscoverThresholdPoint] {
        (data.discoverCard?.thresholdPoints ?? [])
            .filter { $0.probability != nil }
            .sorted { ($0.value ?? 0) < ($1.value ?? 0) }
    }

    private var likely: FeedDiscoverThresholdPoint? {
        if data.discoverCard?.suggestedFormat == "threshold_heatmap",
           let rung = DiscoverGroupRows.markedRung(in: points) { return rung }
        // Exclusive valuation buckets retain their most-probable outcome.
        return points.max { ($0.probability ?? -1) < ($1.probability ?? -1) } ?? points.first
    }

    private var highEnd: FeedDiscoverThresholdPoint? {
        points.last ?? likely
    }

    var body: some View {
        Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 4) {
            GridRow {
                VStack(alignment: .leading, spacing: 2) {
                    Text(compactMarketName(data.name, theme: "ipo_valuation"))
                        .font(.caption.weight(.heavy))
                        .lineLimit(1)
                        .minimumScaleFactor(0.78)
                    // #4351: named, or not drawn. This used to be
                    // `(data.source ?? "market").uppercased()`, which printed
                    // `ODDS_API` for a key SourceLabels calls "Sportsbooks" and
                    // invented a source named `MARKET` when there was none.
                    if let mark = SourceLabels.cardFaceLabel(
                        for: data.source,
                        sources: data.sources,
                        sourceCount: data.sourceCount
                    ) {
                        Text(mark)
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
                comparisonSummary(title: "Likely", point: likely, emphasized: true)
                comparisonSummary(title: "High end", point: highEnd, emphasized: false)
            }
        }
    }

    private func comparisonSummary(title: String, point: FeedDiscoverThresholdPoint?, emphasized: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.system(size: 9, weight: .bold))
                .foregroundStyle(DS.textSecondaryReadable)
                .textCase(.uppercase)
            Text(point.map { compactRangeLabel($0.label) } ?? "-")
                .font(.caption2.weight(emphasized ? .heavy : .semibold))
                .foregroundStyle(emphasized ? .primary : .secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.76)
            Text(formatProbabilityOrDash(point?.probability))
                .font(.subheadline.weight(.black).monospacedDigit())
        }
    }
}

private struct NativeThresholdComparisonRow: View {
    let data: FeedFuturesData

    private var points: [FeedDiscoverThresholdPoint] {
        (data.discoverCard?.thresholdPoints ?? [])
            .filter { $0.probability != nil }
            .sorted { ($0.value ?? 0) < ($1.value ?? 0) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(compactMarketName(data.name, theme: data.discoverCard?.comparisonTheme))
                    .font(.caption.weight(.heavy))
                    .lineLimit(1)
                    .minimumScaleFactor(0.78)
                Spacer()
                // #4351: same rule as the threshold row above — the mark names
                // its source or is not drawn. Card faces omit Kalshi/Polymarket.
                if let mark = SourceLabels.cardFaceLabel(
                    for: data.source,
                    sources: data.sources,
                    sourceCount: data.sourceCount
                ) {
                    Text(mark)
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
            }

            HStack(spacing: 8) {
                ForEach(Array(points.prefix(3))) { point in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(compactRangeLabel(point.label))
                            .font(.caption2.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(1)
                            .minimumScaleFactor(0.75)
                        Text(formatProbabilityOrDash(point.probability))
                            .font(.caption.weight(.black).monospacedDigit())
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }
}

/// One market inside a group card.
///
/// 🔴 #7074 — THIS ROW WAS A `NavigationLink`, AND THAT IS WHY A SWIPE ON A GROUP
/// CARD OPENED A PAGE. Alex, build 15: "when I try to swipe left … it starts to
/// let me swipe left and then it just takes me straight into a UFC futures page."
///
/// `SwipeToDismiss` attaches its drag with `.simultaneousGesture` — correctly, it
/// is what leaves the enclosing `ScrollView` free to pan — so the card's own tap
/// targets stay live for the whole drag. A `NavigationLink` is a BUTTON, and a
/// button fires on touch-up anywhere inside its bounds however far the finger
/// wandered first. Every OTHER Discover card navigates from
/// `.contentShape(Rectangle()).onTapGesture`, and a tap gesture cancels itself
/// the moment the finger travels — which is the entire reason those cards have
/// never had this defect. The group card was the one archetype that did not
/// follow the idiom.
///
/// So this is a transfer, not an invention: the row navigates the way its four
/// siblings already do. Reproduced with a finger and then re-run green in
/// `ASwipeOnAGroupRowDoesNotOpenIt7074Tests`.
///
/// 🪤 An earlier attempt — `allowsHitTesting(false)` on the card for the duration
/// of a latched horizontal drag — is NOT in the tree, deliberately. It is the
/// idiom the internet reaches for, it reads as if it must work, and it was
/// MEASURED not to: the journey reproduced the navigation again with it applied
/// (`/tmp/n239-uitest3.log`, 2026-09-18). An in-flight button press is not
/// cancelled by its view ceasing to accept hits.
private struct NativeCompactFuturesRow: View {
    let data: FeedFuturesData
    @Binding var navigationPath: NavigationPath
    @Environment(\.discoverSwipeTapGuard13668) private var tapGuard
    @Environment(\.discoverNarrowTwoColumn13914) private var isNarrowTwoColumn

    /// What a UI test can find a group card's tappable row by (#7074).
    ///
    /// Every Discover card already shares `SwipeToDismiss.tapTargetIdentifier`,
    /// by design — that is how the rig gets a handle on a card of ANY kind. But
    /// the defect here is specific to the rows a reader's drag begins on, and
    /// "a card" is not enough to find one with.
    static var rowIdentifier: String { "discover-group-row" }

    var body: some View {
        Group {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(data.name)
                        .font(.caption.weight(.semibold))
                        .lineLimit(isNarrowTwoColumn ? nil : 2)
                        .fixedSize(horizontal: false, vertical: true)
                    if let leader = data.topOutcomes?.first {
                        Text(leader.name)
                            .font(.caption2)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .lineLimit(isNarrowTwoColumn ? nil : 2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer()
                if let leader = data.topOutcomes?.first {
                    Text(formatProbabilityOrDash(leader.probability))
                        .font(.subheadline.weight(.black).monospacedDigit())
                    MovementBadge(movement: leader.movement)
                }
            }
        }
        // The whole row, including the gaps between its labels — what the
        // `NavigationLink`'s button area used to be, so no part of the row stops
        // being tappable.
        .contentShape(Rectangle())
        .onTapGesture {
            guard tapGuard?.allowsTap() != false else { return }
            navigationPath.append(Route.futuresDetail(id: data.id))
        }
        // The link trait went with the link. The row is still a control and must
        // still announce itself as one; `SwipeToDismiss`'s `children: .contain`
        // keeps it individually reachable inside the card.
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityIdentifier(Self.rowIdentifier)
    }
}

private func compactMarketName(_ name: String, theme: String?) -> String {
    var compact = name.replacingOccurrences(of: "?", with: "")
    if theme == "ipo_valuation" {
        compact = compact.replacingOccurrences(of: "Closing Market Cap", with: "", options: .caseInsensitive)
        if let range = compact.range(of: "IPO", options: .caseInsensitive) {
            compact = String(compact[..<range.upperBound])
        }
    }
    return compact.trimmingCharacters(in: .whitespacesAndNewlines)
}

private func compactRangeLabel(_ label: String) -> String {
    label
        .replacingOccurrences(of: "Above ", with: ">")
        .replacingOccurrences(of: "Below ", with: "<")
        .replacingOccurrences(of: " to ", with: "-")
        .replacingOccurrences(of: " ", with: "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
}

#if DEBUG
private enum NativeDiscoverPreviewFactory {
    static func feedItem(from json: String) -> FeedItem {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try! decoder.decode(FeedItem.self, from: Data(json.utf8))
    }

    static var ipoBundleItems: [FeedItem] {
        [
            feedItem(from: ipoMarketJSON(id: 101, name: "SpaceX IPO Closing Market Cap", likely: "$2.0T-$2.5T", likelyProb: 0.31, high: "Above $2.5T", highProb: 0.18)),
            feedItem(from: ipoMarketJSON(id: 102, name: "Stripe IPO Closing Market Cap", likely: "$100B-$125B", likelyProb: 0.34, high: "Above $125B", highProb: 0.16)),
            feedItem(from: ipoMarketJSON(id: 103, name: "Databricks IPO Closing Market Cap", likely: "$75B-$100B", likelyProb: 0.30, high: "Above $100B", highProb: 0.21)),
        ]
    }

    private static func ipoMarketJSON(
        id: Int,
        name: String,
        likely: String,
        likelyProb: Double,
        high: String,
        highProb: Double
    ) -> String {
        """
        {
          "type": "futures",
          "score": 98,
          "reason": "\(name)",
          "headline": "\(name)",
          "data": {
            "id": \(id),
            "name": "\(name)",
            "llm_sport_category": "tech",
            "source": "kalshi",
            "source_count": 1,
            "sources": ["kalshi"],
            "market_tier": 2,
            "status": "open",
            "top_outcomes": [
              {"id": \(id * 10 + 1), "name": "\(likely)", "probability": \(likelyProb), "rank": 1, "movement": null},
              {"id": \(id * 10 + 2), "name": "\(high)", "probability": \(highProb), "rank": 2, "movement": null},
              {"id": \(id * 10 + 3), "name": "Below \(likely)", "probability": 0.12, "rank": 3, "movement": null}
            ],
            "outcome_count": 3,
            "discover_card": {
              "suggested_format": "threshold_heatmap",
              "bundle_candidate": true,
              "comparison_theme": "ipo_valuation",
              "threshold_points": [
                {"source": "outcome", "label": "Below \(likely)", "value": 1, "unit": "$B", "direction": "below", "probability": 0.12},
                {"source": "outcome", "label": "\(likely)", "value": 2, "unit": "$B", "direction": "exact", "probability": \(likelyProb)},
                {"source": "outcome", "label": "\(high)", "value": 3, "unit": "$B", "direction": "above", "probability": \(highProb)}
              ],
              "distribution_outcomes": [],
              "remaining_outcome_count": 0,
              "qa_signals": [],
              "public_source_disagreement": false,
              "reasons": ["threshold_values", "bundle_candidate"]
            }
          }
        }
        """
    }
}

#Preview("IPO Bundle") {
    @Previewable @State var path = NavigationPath()
    NativeGroupCard(
        title: "IPO valuation ranges",
        items: NativeDiscoverPreviewFactory.ipoBundleItems,
        kind: "comparison",
        theme: "ipo_valuation",
        navigationPath: $path
    )
    .padding()
    .background(Color.pageBackground)
}
#endif

// MARK: - Guess Card

/// #7036 — the guess card's home-team text colour, floored against the white card.
///
/// **Internal, and a separate type, on purpose.** `NativeGuessCardContent` below
/// is file-private, so a test cannot reach `thresholdColor` to prove the floor is
/// actually wired in; and widening that whole enum to expose one colour would be
/// a large visibility change for a small guarantee. This holds the decision and
/// the default in one place both call sites delegate to, so a test can drive the
/// exact expression the card renders.
enum GuessCardTeamTextColour {

    /// The colour the card already used for an event whose home team has no
    /// stored colour. Measured 5.17:1 against the white card, so falling back to
    /// it can never itself be the invisible case.
    static let fallbackHex = "#2563eb"

    /// The home team's colour when it is readable, otherwise the card's own
    /// existing default.
    ///
    /// Takes the event rather than the hex so that the *choice of which side* the
    /// card paints is covered too: this card prints the HOME team's colour, and a
    /// silent change to `awayTeamData` here would be a different card with the
    /// same tests passing.
    static func homeHex(_ event: FeedEventData) -> String {
        TeamTextContrast.textHexOnCard(event.homeTeamData?.primaryColor, fallback: fallbackHex)
    }
}

private enum NativeGuessCardContent {
    case futures(FeedFuturesData)
    case event(FeedEventData)

    var id: Int {
        switch self {
        case .futures(let data): return data.id
        case .event(let event): return event.id
        }
    }

    var actualProbability: Double? {
        switch self {
        case .futures(let data): return data.topOutcomes?.first?.probability
        case .event(let event): return event.currentOdds?.homeProbability ?? 0.5
        }
    }

    var actualPct: Int {
        Int(((actualProbability ?? 0) * 100).rounded())
    }

    var categoryLabel: String? {
        switch self {
        case .futures(let data):
            return data.llmSportCategory
        case .event(let event):
            return event.sportName ?? event.sport ?? "GAME"
        }
    }

    var analyticsCategory: String? {
        switch self {
        case .futures(let data):
            return data.llmSportCategory
        case .event(let event):
            return event.sport?.split(separator: "_").first.map(String.init)
        }
    }

    var contentType: String {
        switch self {
        case .futures: return "futures"
        case .event: return "event"
        }
    }

    var guessCardShareItemName: String {
        switch self {
        case .futures(let data): return data.name
        case .event(let event): return "\(event.awayTeam) vs \(event.homeTeam)"
        }
    }

    var questionPrompt: String {
        switch self {
        case .futures:
            return "Is the current probability higher or lower than"
        case .event(let event):
            // #3430 — the card shows both chips under this sentence, so the
            // team it asks about must be named in a way the OTHER chip cannot
            // also be called.
            return "Is \(Self.pair(event).home) to win higher or lower than"
        }
    }

    var questionSubject: String? {
        switch self {
        case .futures(let data):
            return data.topOutcomes?.first?.name ?? "This outcome"
        case .event:
            return nil
        }
    }

    var resultSubject: String {
        switch self {
        case .futures(let data):
            return data.topOutcomes?.first?.name ?? data.name
        case .event(let event):
            return event.homeTeam
        }
    }

    var detailRoute: Route {
        switch self {
        case .futures(let data): return .futuresDetail(id: data.id)
        case .event(let event): return .eventDetail(id: event.id)
        }
    }

    var detailLabel: String {
        switch self {
        case .futures: return "See full market"
        case .event: return "See full game"
        }
    }

    var thresholdColor: Color {
        switch self {
        case .futures:
            return .primary
        case .event(let event):
            return Color(hex: GuessCardTeamTextColour.homeHex(event))
        }
    }

    var resultColor: Color? {
        switch self {
        case .futures:
            return nil
        case .event(let event):
            return Color(hex: GuessCardTeamTextColour.homeHex(event))
        }
    }

    var animatesResult: Bool {
        switch self {
        case .futures: return true
        case .event: return false
        }
    }

    func shareText(correct: Bool) -> String {
        let result = correct ? "Got it right" : "Missed it"
        let shareContentType: OutgoingShareContentType14758 = {
            switch self {
            case .futures: return .futures
            case .event: return .event
            }
        }()
        let shareURL = buildOutgoingShareURL14758(
            path: "/discover",
            surface: .card,
            contentType: shareContentType,
            itemId: String(id)
        ).absoluteString
        switch self {
        case .futures(let data):
            return "\(result)! \(data.name) — \(actualPct)%. Can you beat my streak? \(shareURL)"
        case .event(let event):
            return "\(result)! \(event.homeTeam) was \(actualPct)% to win. Can you beat my streak? \(shareURL)"
        }
    }

    static func shortName(_ name: String) -> String {
        TeamShortName.short(name)
    }

    /// #3430 — labels for both competitors of one matchup.
    static func pair(_ event: FeedEventData) -> (away: String, home: String) {
        TeamShortName.shortPair(
            away: event.awayTeam, home: event.homeTeam, sportKey: event.sport
        )
    }
}

struct NativeGuessCard: View {
    private let content: NativeGuessCardContent
    private var onNextQuestion: (() -> Void)? = nil
    private var nextButtonLabel: String = "Next"
    private var onGuessCompleted: (() -> Void)? = nil
    private let fixedThresholdForTest: Int?
    @State private var guess: String? = nil
    @State private var threshold: Int
    @State private var streak: Int? = nil
    @State private var displayPct: Int = 0
    @State private var showShare = false
    @Environment(\.discoverCardLikeAction420D) private var likeAction
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    @ScaledMetric(relativeTo: .caption2) private var headerSize12312: CGFloat = 11
    @ScaledMetric(relativeTo: .caption2) private var labelSize12312: CGFloat = 9
    @ScaledMetric(relativeTo: .caption) private var statusColumnWidth12312: CGFloat = 42
    @ScaledMetric(relativeTo: .largeTitle) private var thresholdNumeralSize12312: CGFloat = 46
    @ScaledMetric(relativeTo: .largeTitle) private var resultNumeralSize12312: CGFloat = 52

    private var isAX: Bool { dynamicTypeSize >= .xxxLarge }

    init(
        data: FeedFuturesData,
        onNextQuestion: (() -> Void)? = nil,
        nextButtonLabel: String = "Next",
        onGuessCompleted: (() -> Void)? = nil,
        fixedThresholdForTest: Int? = nil
    ) {
        self.content = .futures(data)
        self.onNextQuestion = onNextQuestion
        self.nextButtonLabel = nextButtonLabel
        self.onGuessCompleted = onGuessCompleted
        self.fixedThresholdForTest = fixedThresholdForTest
        self._threshold = State(initialValue: fixedThresholdForTest ?? 50)
    }

    init(
        event: FeedEventData,
        onNextQuestion: (() -> Void)? = nil,
        nextButtonLabel: String = "Next",
        onGuessCompleted: (() -> Void)? = nil,
        fixedThresholdForTest: Int? = nil
    ) {
        self.content = .event(event)
        self.onNextQuestion = onNextQuestion
        self.nextButtonLabel = nextButtonLabel
        self.onGuessCompleted = onGuessCompleted
        self.fixedThresholdForTest = fixedThresholdForTest
        self._threshold = State(initialValue: fixedThresholdForTest ?? 50)
    }

    private var actualPct: Int { content.actualPct }

    private var correct: Bool {
        guard let g = guess else { return false }
        return g == "higher" ? actualPct > threshold : actualPct < threshold
    }

    private var shareText: String {
        content.shareText(correct: correct)
    }

    private func submitGuess(_ g: String) {
        guard let actualProbability = content.actualProbability else { return }
        guess = g
        displayPct = content.animatesResult ? 0 : actualPct
        let isCorrect = g == "higher" ? actualPct > threshold : actualPct < threshold
        if content.animatesResult {
            ReduceMotionSupport.withMotion(.easeOut(duration: 0.6), reduceMotion: accessibilityReduceMotion) { displayPct = actualPct }
        }
        onGuessCompleted?()
        AnalyticsService.trackPredictionSubmit(
            marketId: content.id,
            guess: g,
            threshold: threshold,
            actualProbability: actualProbability,
            correct: isCorrect,
            contentType: content.contentType,
            category: content.analyticsCategory
        )
        Task {
            let request = PredictionRequest(
                marketId: content.id,
                guess: g,
                threshold: threshold,
                actualProbability: actualProbability,
                correct: isCorrect,
                category: content.analyticsCategory
            )
            _ = try? await APIClient.shared.submitPrediction(request)
            if let stats = try? await APIClient.shared.fetchPredictionStats() {
                streak = stats.currentStreak
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            guessHeader(category: content.categoryLabel)

            summaryPanel()

            if guess == nil {
                questionPanel()
                guessButtons()
            } else {
                resultPanel()
                    .sheet(isPresented: $showShare) {
                        ShareSheet(text: shareText)
                    }
            }

            if let likeAction {
                DiscoverCardActionBar420D(actions: likeAction, topDivider: true, horizontalPadding: 0, verticalPadding: 6)
            }
        }
        .padding(16)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 20))
        .overlay(RoundedRectangle(cornerRadius: 20).stroke(Color.orange.opacity(0.32), lineWidth: 1.5))
        .shadow(color: .orange.opacity(0.08), radius: 12, x: 0, y: 5)
        .onAppear { generateThreshold() }
    }

    private func guessHeader(category: String?) -> some View {
        let layout = isAX
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 8))
        return layout {
            Label("What's the probability?", systemImage: "target")
                .font(.system(size: min(headerSize12312, 24), weight: .heavy))
                .tracking(isAX ? 0 : 0.8)
                .foregroundStyle(.orange)
                .textCase(.uppercase)
                .fixedSize(horizontal: false, vertical: true)
            if !isAX {
                Spacer()
            }
            if let category {
                Text(category.uppercased())
                    .font(.system(size: labelSize12312, weight: .heavy))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(
                        Color.secondary.opacity(0.10),
                        in: RoundedRectangle(cornerRadius: isAX ? 8 : 999)
                    )
            }
        }
    }

    @ViewBuilder
    private func summaryPanel() -> some View {
        switch content {
        case .futures(let data):
            VStack(alignment: .leading, spacing: 8) {
                Text(data.name)
                    .font(.headline.weight(.bold))
                    .lineLimit(isAX ? nil : 4)
                    .fixedSize(horizontal: false, vertical: true)

                if let leader = data.topOutcomes?.first {
                    Text(leader.name)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(isAX ? nil : 3)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        case .event(let event):
            matchupPanel(event: event)
        }
    }

    private func questionPanel() -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(content.questionPrompt)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 4) {
                Text("\(threshold)%")
                    .font(.system(size: thresholdNumeralSize12312, weight: .black, design: .rounded).monospacedDigit())
                    .foregroundStyle(content.thresholdColor)
                if let subject = content.questionSubject {
                    Text(subject)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .lineLimit(isAX ? nil : 4)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 16))
    }

    private func guessButtons() -> some View {
        let layout = isAX
            ? AnyLayout(VStackLayout(spacing: 10))
            : AnyLayout(HStackLayout(spacing: 12))
        return layout {
            guessButton(label: "Higher", systemImage: "arrow.up", color: .green) {
                submitGuess("higher")
            }
            guessButton(label: "Lower", systemImage: "arrow.down", color: .red) {
                submitGuess("lower")
            }
        }
        .buttonStyle(.plain)
    }

    private func matchupPanel(event: FeedEventData) -> some View {
        let pairColors = TeamTextContrast.cardColors(
            awayHex: event.awayTeamData?.primaryColor,
            homeHex: event.homeTeamData?.primaryColor,
            awaySecondaryHex: event.awayTeamData?.secondaryColor
        )
        let awayColor = pairColors.away
        let homeColor = pairColors.home
        // #3430 — two chips, one matchup: resolve the labels together.
        let sides = NativeGuessCardContent.pair(event)

        let layout = isAX
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 10))
            : AnyLayout(HStackLayout(spacing: 10))
        return layout {
            // #2977: the same ladder the Sports row climbs — `event.sport` whole,
            // never a truncated key, or the flag rung stops seeing the World Cup.
            teamBadge(
                label: sides.away,
                slot: teamAvatarSlot(avatar: event.avatar(home: false), teamName: event.awayTeam, sportKey: event.sport),
                color: awayColor
            )

            VStack(spacing: 4) {
                Text(event.status == "live" ? (event.espn?.period ?? "LIVE") : (EventState.isFinished(event.status) ? "FINAL" : "VS"))
                    .font(.system(size: labelSize12312, weight: .heavy))
                    .foregroundStyle(event.status == "live" ? .red : .secondary)
                if let a = event.awayScore, let h = event.homeScore,
                   (event.status == "live" || EventState.isFinished(event.status)) {
                    Text("\(a)-\(h)")
                        .font(.caption.weight(.black).monospacedDigit())
                }
            }
            .frame(width: isAX ? nil : 42, alignment: isAX ? .leading : .center)

            teamBadge(
                label: sides.home,
                slot: teamAvatarSlot(avatar: event.avatar(home: true), teamName: event.homeTeam, sportKey: event.sport),
                color: homeColor
            )
        }
    }

    private func teamBadge(label: String, slot: TeamAvatarSlot, color: Color) -> some View {
        Group {
            if isAX {
                HStack(spacing: 10) {
                    teamAvatarView(slot: slot, color: color)
                    Text(label)
                        .font(.caption.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                VStack(spacing: 6) {
                    teamAvatarView(slot: slot, color: color)
                    Text(label)
                        .font(.caption.weight(.semibold))
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity)
            }
        }
    }

    @ViewBuilder
    private func teamAvatarView(slot: TeamAvatarSlot, color: Color) -> some View {
        switch slot {
        case let .image(url, isPhotograph):
            AsyncImage(url: url) { phase in
                if let img = phase.image {
                    // Crest fits; headshot fills and is cropped square — see
                    // `ParticipantAvatar.isPhotograph`.
                    img.resizable()
                        .aspectRatio(contentMode: isPhotograph ? .fill : .fit)
                        .frame(width: 36, height: 36)
                        .clipShape(RoundedRectangle(cornerRadius: isPhotograph ? 9 : 0, style: .continuous))
                } else if phase.error != nil {
                    // `placeholder:` was the failure state too, so a dead url
                    // drew a 36pt hole rather than the team's colour (#2977).
                    RoundedRectangle(cornerRadius: 9).fill(color).frame(width: 36, height: 36)
                } else {
                    Color.clear.frame(width: 36, height: 36)
                }
            }
        case .tile:
            RoundedRectangle(cornerRadius: 9)
                .fill(color)
                .frame(width: 36, height: 36)
        }
    }

    private func guessButton(label: String, systemImage: String, color: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(label, systemImage: systemImage)
                .font(.subheadline.weight(.heavy))
                .frame(maxWidth: .infinity)
                .frame(minHeight: 44)
                .background(color.opacity(0.12), in: RoundedRectangle(cornerRadius: 14))
                .foregroundStyle(color)
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(color.opacity(0.28), lineWidth: 1))
        }
    }

    private func resultPanel() -> some View {
        VStack(spacing: 12) {
            Text(correct ? "Correct" : "Not quite")
                .font(.caption.weight(.heavy))
                .foregroundStyle(correct ? .green : .red)
                .padding(.horizontal, 12)
                .padding(.vertical, 5)
                .background((correct ? Color.green : Color.red).opacity(0.12), in: Capsule())

            resultProbabilityText()

            Text(content.resultSubject)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .lineLimit(2)

            if let streak, streak > 1 {
                Text("\(streak) correct in a row")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(.orange)
            }

            HStack(spacing: 10) {
                NavigationLink(value: content.detailRoute) {
                    Label(content.detailLabel, systemImage: "chart.xyaxis.line")
                        .font(.caption.weight(.bold))
                }
                Button {
                    AnalyticsService.trackShareOpened(
                        contentType: content.contentType,
                        itemId: String(content.id),
                        method: "native",
                        itemName: content.guessCardShareItemName,
                        sourceSection: "discover_guess"
                    )
                    showShare = true
                } label: {
                    Label("Share", systemImage: "square.and.arrow.up")
                        .font(.caption.weight(.bold))
                }
                .buttonStyle(.plain)
                if let onNextQuestion {
                    Button { onNextQuestion() } label: {
                        Label(nextButtonLabel, systemImage: nextButtonLabel == "Finish" ? "checkmark" : "arrow.down")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(.orange)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .frame(maxWidth: .infinity)
        .padding(14)
        .background((correct ? Color.green : Color.red).opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
    }

    @ViewBuilder
    private func resultProbabilityText() -> some View {
        if content.animatesResult {
            Text("\(displayPct)%")
                .font(.system(size: resultNumeralSize12312, weight: .black, design: .rounded).monospacedDigit())
                .foregroundStyle(content.resultColor ?? .primary)
                .motionContentTransition(.numericText(), reduceMotion: accessibilityReduceMotion)
        } else {
            Text("\(actualPct)%")
                .font(.system(size: resultNumeralSize12312, weight: .black, design: .rounded).monospacedDigit())
                .foregroundStyle(content.resultColor ?? .primary)
        }
    }

    private func generateThreshold() {
        guard fixedThresholdForTest == nil else { return }
        let actual = Double(actualPct) / 100.0
        let goHigher = Bool.random()
        let offset = 0.10 + Double.random(in: 0...0.15)
        var t = goHigher ? actual + offset : actual - offset
        t = max(0.05, min(0.95, t))
        if abs(t - actual) < 0.10 {
            t = actual > 0.5 ? actual - offset : actual + offset
            t = max(0.05, min(0.95, t))
        }
        threshold = Int((t * 100).rounded())
    }
}

// MARK: - Swipe to Dismiss

private struct DiscoverGroupedSwipeContainer13668<Content: View>: View {
    let onSwipeLeft: () -> Void
    let onSwipeRight: () -> Void
    let onRequiresSignIn: () -> Void
    @ViewBuilder let content: (DiscoverSwipeTapGuard13668) -> Content
    @State private var tapGuard = DiscoverSwipeTapGuard13668()

    var body: some View {
        SwipeToDismiss(
            onSwipeLeft: onSwipeLeft,
            onSwipeRight: onSwipeRight,
            onRequiresSignIn: onRequiresSignIn,
            tapGuard: tapGuard
        ) {
            content(tapGuard)
        }
    }
}

private struct SwipeToDismiss<Content: View>: View {
    @EnvironmentObject private var authManager: AuthManager
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @Environment(\.discoverFeedScrollTapGuard14193) private var feedScrollTapGuard
    let onSwipeLeft: () -> Void
    let onSwipeRight: () -> Void
    let onRequiresSignIn: () -> Void
    var tapGuard: DiscoverSwipeTapGuard13668? = nil
    @ViewBuilder let content: () -> Content
    // #1773: the whole gesture is a pure, unit-tested state machine
    // (`DiscoverSwipeState`) so the axis latch and the post-commit reset are
    // provable without a device. See that type's doc comment for the two
    // defects this replaced.
    @State private var swipe = DiscoverSwipeState()
    @State private var feedbackStartedWith: DiscoverGuestFeedbackGate.AuthState?
    @State private var ownedTapGuard = DiscoverSwipeTapGuard13668()
    @GestureState private var isDragGestureActive = false

    private var activeTapGuard: DiscoverSwipeTapGuard13668 {
        tapGuard ?? ownedTapGuard
    }

    private var feedbackAuthState: DiscoverGuestFeedbackGate.AuthState {
        DiscoverGuestFeedbackGate.authState(
            userId: authManager.user.map { String($0.id) },
            isLoading: authManager.isLoading
        )
    }

    /// Every dismissible Discover card answers to this, whatever kind it is.
    ///
    /// Before this existed the only card a UI test could find was the EVENT card
    /// (`NativeEventDiscoverCard.tapTargetIdentifier`), and that quietly made
    /// five of the target's journeys — vertical swipe, horizontal dismiss,
    /// pull-to-refresh, card→detail→back, and the walk to the footer refresh —
    /// depend on the night's fixture list. Measured against the live
    /// `GET /api/feed?limit=50` at 10:25Z on 2026-09-17: **2 of 50 items were
    /// `type: "event"`**; the other 48 were futures, bundles and a tournament,
    /// all of them real cards the app drew correctly. The run that morning read
    /// 1 failure + 4 skips, and the failure's text was "Discover mounted but drew
    /// no event card", which is not what happened and reads exactly like an
    /// outage.
    ///
    /// The identifier goes HERE rather than on each of the four card views
    /// because this wrapper is what every one of them is already built from —
    /// all ten call sites in `DiscoverView` — so a new card kind cannot be added
    /// without it. `children: .contain` makes the card an accessibility
    /// CONTAINER: the rig gets a handle, and the buttons inside the card stay
    /// individually reachable for VoiceOver (a `.combine` here would flatten the
    /// card into one label and take the share and context controls away from
    /// readers who use it).
    static var tapTargetIdentifier: String { "discover-card" }

    var body: some View {
        let effectiveStartAuth = feedbackStartedWith ?? feedbackAuthState
        let allowsSwipeFeedback = DiscoverGuestFeedbackGate.allowsSwipeFeedback(
            startedWith: effectiveStartAuth,
            current: feedbackAuthState
        )
        let allowsSessionDismissOnly = !allowsSwipeFeedback && DiscoverGuestFeedbackGate.allowsSessionDismissSwipe(
            startedWith: effectiveStartAuth,
            current: feedbackAuthState
        )
        let showsGuestLeftMove = allowsSessionDismissOnly && (swipe.offset < 0 || swipe.removing)
        let renderedOffset: CGFloat = allowsSwipeFeedback ? swipe.offset : (showsGuestLeftMove ? swipe.offset : 0)
        let renderedOpacity: Double = allowsSwipeFeedback ? swipe.opacity : (showsGuestLeftMove ? swipe.opacity : 1)
        let isDraggingOrExiting = allowsSwipeFeedback
            ? (abs(swipe.offset) > 0.5 || swipe.removing)
            : (allowsSessionDismissOnly && (swipe.offset < -0.5 || swipe.removing))
        ZStack(alignment: swipe.overlayIsLeading ? .leading : .trailing) {
            if allowsSwipeFeedback, swipe.isHorizontal, abs(swipe.offset) > 2 {
                let isRight = swipe.overlayIsLeading
                Rectangle()
                    .fill(isRight ? Color.green.opacity(0.15) : Color.red.opacity(0.15))
                    .overlay(alignment: isRight ? .leading : .trailing) {
                        VStack(spacing: 4) {
                            Image(systemName: isRight ? "hand.thumbsup.fill" : "hand.thumbsdown.fill")
                                .font(.subheadline.weight(.bold))
                            Text(isRight ? "More like this" : "Less like this")
                                .font(.caption2.weight(.bold))
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .foregroundStyle(isRight ? Color.green : Color.red)
                        .padding(.horizontal, 8)
                        .frame(width: min(max(abs(swipe.offset), 0), 124))
                        .opacity(swipe.trayProgress)
                    }
                    .accessibilityHidden(true)
            }

            content()
                .environment(\.discoverSwipeTapGuard13668, activeTapGuard)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier(Self.tapTargetIdentifier)
                .offset(x: renderedOffset)
                .opacity(renderedOpacity)
        }
        .mask {
            if isDraggingOrExiting {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
            } else {
                Rectangle().padding(-24)
            }
        }
        .onAppear {
            activeTapGuard.setParent(feedScrollTapGuard)
        }
        .onDisappear {
            activeTapGuard.cancel()
        }
        .onChange(of: isDragGestureActive) { wasActive, isActive in
            if wasActive && !isActive && swipe.axisLatched {
                if swipe.isHorizontal {
                    activeTapGuard.endHorizontalDrag(committed: false)
                } else {
                    activeTapGuard.endVerticalDrag()
                }
                _ = ReduceMotionSupport.withMotion(.spring(response: 0.3), reduceMotion: accessibilityReduceMotion) {
                    swipe.end(width: 0)
                }
                feedbackStartedWith = nil
            }
        }
        .simultaneousGesture(
            DragGesture(minimumDistance: DiscoverSwipeState.minimumDistance)
                .updating($isDragGestureActive) { _, state, _ in
                    state = true
                }
                .onChanged { v in
                    activeTapGuard.setParent(feedScrollTapGuard)
                    if !swipe.axisLatched { feedbackStartedWith = feedbackAuthState }
                    swipe.change(width: v.translation.width, height: v.translation.height)
                    if swipe.isHorizontal {
                        activeTapGuard.beginHorizontalDrag()
                    } else if swipe.axisLatched {
                        activeTapGuard.beginVerticalDrag()
                    }
                }
                .onEnded { v in
                    let wasHorizontalDrag = swipe.isHorizontal
                    let wasVerticalDrag = swipe.axisLatched && !wasHorizontalDrag
                    let commits = swipe.commits(width: v.translation.width)
                    if wasHorizontalDrag {
                        activeTapGuard.endHorizontalDrag(committed: commits)
                    } else if wasVerticalDrag {
                        activeTapGuard.endVerticalDrag()
                    }
                    let startedWith = feedbackStartedWith ?? .resolving
                    feedbackStartedWith = nil
                    let allowsFullSwipe = DiscoverGuestFeedbackGate.allowsSwipeFeedback(startedWith: startedWith, current: feedbackAuthState)
                    let allowsGuestLeftDismiss = !allowsFullSwipe && DiscoverGuestFeedbackGate.allowsSessionDismissSwipe(
                        startedWith: startedWith,
                        current: feedbackAuthState
                    )
                    if !allowsFullSwipe && (!allowsGuestLeftDismiss || v.translation.width >= 0) {
                        ReduceMotionSupport.withMotion(.spring(response: 0.3), reduceMotion: accessibilityReduceMotion) {
                            swipe.settleAfterCommit()
                        }
                        return
                    }
                    let isRightCommit = commits && v.translation.width > 0
                    // Same predicate `end` uses, so the curve can never drift
                    // from the decision: right swipe springs back (#13769),
                    // left swipe flies out, sub-threshold springs back.
                    let curve: Animation = commits
                        ? (isRightCommit ? .spring(response: 0.32, dampingFraction: 0.82) : .easeOut(duration: 0.2))
                        : .spring(response: 0.3)
                    let outcome = ReduceMotionSupport.withMotion(curve, reduceMotion: accessibilityReduceMotion) {
                        swipe.end(width: v.translation.width)
                    }
                    guard outcome != .none else { return }
                    if outcome == .right {
                        if DiscoverGuestFeedbackGate.allowsSwipeFeedback(startedWith: startedWith, current: feedbackAuthState) {
                            onSwipeRight()
                        }
                        swipe.settleAfterCommit()
                    } else {
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                            if DiscoverGuestFeedbackGate.allowsSessionDismissSwipe(startedWith: startedWith, current: feedbackAuthState) {
                                onSwipeLeft()
                            }
                            // Unconditional. If the row really left the feed this
                            // is a no-op on a dead view; if it came back via the
                            // feed-floor backfill or pull-to-refresh, this is the
                            // only thing that restores it from an invisible,
                            // un-swipeable slot.
                            swipe.settleAfterCommit()
                        }
                    }
                }
        )
    }
}

// MARK: - Movement Badge

func isTrending(_ data: FeedFuturesData) -> Bool {
    guard let m = data.topOutcomes?.first?.movement else { return false }
    return abs(m) >= 0.05
}

// MARK: - Share Sheet

#if os(iOS)
private struct ShareSheet: UIViewControllerRepresentable {
    let text: String
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [text], applicationActivities: nil)
    }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}
#else
private struct ShareSheet: View {
    let text: String
    var body: some View {
        VStack(spacing: 12) {
            Text("Share your prediction")
                .font(.headline)
            Text(text)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .textSelection(.enabled)
            Button("Copy") {
                copyToClipboard(text)
            }
        }
        .padding()
        .frame(minWidth: 300)
    }
}
#endif

// MARK: - Plain Row Percent Pill (#13551 Pile 1)

struct DiscoverPlainRowPercentPill13551: View {
    let label: String
    @Environment(\.colorScheme) private var colorScheme

    private var isDark: Bool {
        colorScheme == .dark
    }

    var body: some View {
        Text(label)
            .font(Font.callout.weight(.bold).monospacedDigit())
            .foregroundStyle(isDark ? Color.primary : DS.textPrimary)
            .lineLimit(1)
            .fixedSize(horizontal: true, vertical: false)
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(
                Capsule().fill(isDark ? Color.white.opacity(0.08) : DS.surface)
            )
            .overlay(
                Capsule().stroke(isDark ? Color.white.opacity(0.18) : DS.border, lineWidth: 1)
            )
    }
}

// MARK: - Movement Badge

struct MovementBadge: View {
    let movement: Double?
    @ScaledMetric(relativeTo: .caption2) private var arrowSize: CGFloat = 7.5
    @ScaledMetric(relativeTo: .caption2) private var textSize: CGFloat = 10
    @ScaledMetric(relativeTo: .caption2) private var hPad: CGFloat = 5
    @ScaledMetric(relativeTo: .caption2) private var vPad: CGFloat = 2

    var body: some View {
        if let m = movement, abs(m) >= 0.01 {
            let up = m > 0
            HStack(spacing: 2) {
                Image(systemName: up ? "arrow.up" : "arrow.down")
                    .font(.system(size: min(arrowSize, 14), weight: .black))
                Text("\(abs(Int((m * 100).rounded())))%")
                    .font(.system(size: min(textSize, 18), weight: .bold).monospacedDigit())
            }
            .foregroundStyle(up ? .green : .red)
            .padding(.horizontal, min(hPad, 9))
            .padding(.vertical, min(vPad, 4))
            .background((up ? Color.green : Color.red).opacity(0.15))
            .clipShape(Capsule())
            .fixedSize()
        }
    }
}

private struct ConditionalScrollAnchorModifier: ViewModifier {
    let anchorId: String?

    @ViewBuilder
    func body(content: Content) -> some View {
        if let anchorId {
            content.id(anchorId)
        } else {
            content
        }
    }
}

private struct DiscoverFeedScrollPhaseGuardModifier14193: ViewModifier {
    let tapGuard: DiscoverSwipeTapGuard13668

    @ViewBuilder
    func body(content: Content) -> some View {
        if #available(iOS 18.0, macOS 15.0, *) {
            content
                .onScrollPhaseChange { oldPhase, newPhase in
                    if newPhase == .interacting {
                        tapGuard.beginVerticalDrag()
                    } else if oldPhase == .interacting {
                        tapGuard.endVerticalDrag()
                    }
                }
                .onDisappear {
                    tapGuard.cancel()
                }
        } else {
            content
                .onDisappear {
                    tapGuard.cancel()
                }
        }
    }
}
