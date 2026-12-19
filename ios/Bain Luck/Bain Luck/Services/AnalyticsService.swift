import FirebaseAnalytics
import FirebaseCrashlytics
import Foundation

/// Thin wrapper around Firebase Analytics matching the web GA4 taxonomy.
enum AnalyticsService {
    /// Test-only hook invoked strictly AFTER both `TelemetryConsent` and
    /// `AnalyticsPrivacy.sanitize` succeed.
    nonisolated(unsafe) static var eventEmitterForTests: ((String, [String: Any]?) -> Void)?

    // MARK: - Emission Boundary

    /// The ONE place this app hands an EVENT to Firebase (L2-219 Item 2 /
    /// #1453). Every `track*` helper routes through here, so the privacy
    /// allowlist in `AnalyticsPrivacy` cannot be bypassed by a new call site —
    /// including one that forgets the boundary exists. An unregistered event is
    /// dropped rather than emitted unfiltered.
    ///
    /// It is NOT the only door to Firebase, and the older comment claiming so
    /// was wrong in a way that mattered: `setUserId` / `setUserProperty` called
    /// `Analytics` directly, so a gate here alone still shipped a user
    /// identifier before any consent choice (Queue 311 A3 / #1632). Those two
    /// now go through `identify` below. The honest statement is: this is the
    /// one place an EVENT is emitted, `identify` is the one place an IDENTITY
    /// is set, and both consult `TelemetryConsent` first.
    nonisolated static func log(_ name: String, _ parameters: [String: Any]? = nil,
                                authorizationEpoch: UUID? = nil) {
        #if DEBUG
        // Explicit DEBUG-only local timing capture for the agent-owned Sports
        // acceptance run. Its separate typed allowlist cannot emit user data;
        // analytics transmission still requires the unchanged consent boundary.
        SportsLoadLocalTrace.capture(name, parameters)
        #endif
        guard TelemetryConsent.shared.isGranted else {
            // Ruling 417: C — hold unanswered first-session events locally (zero
            // network traffic, scrubbed by AnalyticsPrivacy before hitting disk)
            // until Allow or No thanks / 30-day expiry. Watch companion events carry
            // an authorizationEpoch and stay excluded here.
            if authorizationEpoch == nil, TelemetryConsent.shared.needsChoice {
                HeldAnalyticsQueue417C.shared.enqueue(event: name, parameters: parameters)
            }
            return
        }
        guard let sanitized = AnalyticsPrivacy.sanitize(event: name, parameters: parameters) else {
            return
        }
        emitSanitized(name: name, sanitized: sanitized, authorizationEpoch: authorizationEpoch)
    }

    private nonisolated static func emitSanitized(
        name: String,
        sanitized: [String: Any],
        authorizationEpoch: UUID? = nil
    ) {
        if let authorizationEpoch {
            TelemetryConsent.shared.withAnalyticsAuthorization(epoch: authorizationEpoch) {
                if let emitter = eventEmitterForTests {
                    emitter(name, sanitized)
                } else {
                    Analytics.logEvent(name, parameters: sanitized.isEmpty ? nil : sanitized)
                }
            }
        } else {
            if let emitter = eventEmitterForTests {
                emitter(name, sanitized)
            } else {
                Analytics.logEvent(name, parameters: sanitized.isEmpty ? nil : sanitized)
            }
        }
    }

    /// Ruling 417: C — flush held pre-consent events once in chronological order
    /// with their original `occurred_at_epoch` immediately after Allow is granted.
    nonisolated static func flushHeldEventsIfConsented(
        queue: HeldAnalyticsQueue417C = .shared
    ) {
        guard TelemetryConsent.shared.isGranted else { return }
        let heldEvents = queue.drainForFlush()
        for held in heldEvents {
            guard let sanitized = AnalyticsPrivacy.sanitize(
                event: held.name,
                parameters: held.foundationParametersWithOccurredAt()
            ) else {
                continue
            }
            emitSanitized(name: held.name, sanitized: sanitized)
        }
    }

    /// Flushes coarse `#15351` Messages Showdown events buffered in the shared App Group,
    /// strictly enforcing `TelemetryConsent` + `AnalyticsPrivacy.sanitize`.
    nonisolated static func flushMessagesShowdownEventsIfConsented(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        if case .some(.none) = TelemetryConsent.shared.level {
            MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw(
                ConsentLevel.none.rawValue,
                defaults: defaults
            )
            return
        }
        guard TelemetryConsent.shared.isGranted else { return }
        MessagesShowdownTelemetryBridge15351.syncConsentLevelRaw(
            ConsentLevel.analytics.rawValue,
            defaults: defaults
        )
        for item in MessagesShowdownTelemetryBridge15351.drain(from: defaults) {
            log(item.name, item.parameters)
        }
    }

    /// The ONE place this app hands an IDENTITY to Firebase — the second door
    /// that the "one boundary" comment used to miss.
    ///
    /// Consent is checked here rather than at each call site because the call
    /// sites are exactly the code that forgot last time: three
    /// `setUserProperty` calls run from `Bain_LuckApp.init()`, before a user
    /// has seen anything at all, let alone answered a question.
    private nonisolated static func identify(_ body: () -> Void) {
        guard TelemetryConsent.shared.isGranted else { return }
        body()
    }

    // MARK: - Screen Tracking

    nonisolated static func trackScreen(name: String, type: String) {
        log(AnalyticsEventScreenView, [
            AnalyticsParameterScreenName: name,
            "page_type": type,
        ])
    }

    // MARK: - Event Card

    nonisolated static func trackEventCardClick(eventId: Int, sport: String?, status: String?) {
        log("event_card_click", [
            "event_id": eventId,
            "sport": sport ?? "unknown",
            "status": status ?? "unknown",
        ])
    }

    // MARK: - Event Detail

    nonisolated static func trackEventDetailView(eventId: Int, sport: String?, entryMethod: String = "tap") {
        log("event_detail_view", [
            "event_id": eventId,
            "sport": sport ?? "unknown",
            "entry_method": entryMethod,
        ])
    }

    // MARK: - Search

    /// The raw `query` is NEVER transmitted: `AnalyticsPrivacy` replaces it with
    /// `query_hash` / `query_length` / `query_word_count` at the boundary. The
    /// hash matches the web rail's, so the same search is joinable across
    /// surfaces (search → result click) without the text ever leaving the device.
    nonisolated static func trackSearch(query: String, resultsCount: Int) {
        log(AnalyticsEventSearch, [
            AnalyticsParameterSearchTerm: query,
            "results_count": resultsCount,
        ])
    }

    // MARK: - Auth

    nonisolated static func trackLogin(method: String) {
        log(AnalyticsEventLogin, [
            AnalyticsParameterMethod: method,
        ])
    }

    nonisolated static func trackSignUp(method: String) {
        log(AnalyticsEventSignUp, [
            AnalyticsParameterMethod: method,
        ])
    }

    nonisolated static func trackLogout() {
        log("logout")
    }

    /// Field sign-in failure measurement (#13516) — emits strictly behind consent,
    /// carrying only bounded non-PII method/stage/domain/code fields (never descriptions
    /// or cancellations).
    nonisolated static func trackAuthSignInFailed(
        method: String,
        stage: String,
        errorDomain: String,
        errorCode: Int,
        underlyingDomain: String? = nil,
        underlyingCode: Int? = nil
    ) {
        let safeMethod = (method == "apple" || method == "google") ? method : "other"
        var params: [String: Any] = [
            "method": safeMethod,
            "stage": stage,
            "error_domain": AnalyticsPrivacy.sanitizeErrorDomain(errorDomain),
            "error_code": errorCode,
        ]
        if let underlyingDomain, let underlyingCode {
            params["underlying_domain"] = AnalyticsPrivacy.sanitizeErrorDomain(underlyingDomain)
            params["underlying_code"] = underlyingCode
        }
        log("auth_sign_in_failed", params)
    }

    // MARK: - Onboarding

    nonisolated static func trackOnboardingStep(step: Int, stepName: String) {
        log("onboarding_step", [
            "step": step,
            "step_name": stepName,
        ])
    }

    nonisolated static func trackOnboardingComplete(teamsCount: Int) {
        log("onboarding_complete", [
            "teams_count": teamsCount,
        ])
    }

    // MARK: - Chart

    nonisolated static func trackChartTimeRange(eventId: Int, range: String) {
        log("chart_time_range", [
            "event_id": eventId,
            "range": range,
        ])
    }

    // MARK: - Futures

    nonisolated static func trackFuturesDetailView(marketId: Int, category: String?) {
        log("futures_detail_view", [
            "market_id": marketId,
            "category": category ?? "unknown",
        ])
    }

    // MARK: - Discover (event names match web GA4 taxonomy)

    nonisolated static func trackDiscoverCardImpression(
        itemId: String,
        itemType: String,
        category: String,
        rank: Int,
        score: Int?
    ) {
        log("feed_card_impression", [
            "item_id": itemId,
            "item_type": itemType,
            "category": category,
            "position": rank,
            "score": score ?? 0,
            "surface": "discover",
        ])
    }

    /// `surface` defaults to Discover because that is where every caller but one
    /// lives. It is an argument rather than a literal since #5525 put a share
    /// button on the event and futures pages through this same event: those taps
    /// are not Discover card actions, and reporting them as such would have made
    /// the one number this event exists to carry — which surface a reader acted
    /// on — unreadable in exactly the case it was added for.
    nonisolated static func trackDiscoverCardAction(
        action: String,
        itemId: String,
        itemType: String,
        category: String,
        source: String,
        surface: String = "discover"
    ) {
        log("feed_card_action", [
            "action": action,
            "item_id": itemId,
            "item_type": itemType,
            "category": category,
            "source": source,
            "surface": surface,
        ])
    }

    /// Website-matching `"share"` event when a native share sheet opens or Copy Link runs (#14758).
    /// Mirrors `ShareParams` in `frontend/lib/analytics/types.ts` (`content_type`, `item_id`,
    /// `method`, `item_name?`, `source_section?`; raw `url` is dropped at the privacy boundary).
    nonisolated static func trackShareOpened(
        contentType: String,
        itemId: String,
        method: String = "native",
        itemName: String? = nil,
        sourceSection: String
    ) {
        var params: [String: Any] = [
            "content_type": contentType,
            "item_id": itemId,
            "method": method,
            "source_section": sourceSection,
        ]
        if let itemName {
            let trimmed = itemName.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                params["item_name"] = trimmed
            }
        }
        log("share", params)
    }

    /// Mirrors `trackGuessResultsTap` / `GuessResultsTapParams` in `frontend/lib/analytics/types.ts`.
    nonisolated static func trackGuessResultsTap(
        guessDay: String,
        tapTarget: String,
        cardIndex: Int? = nil,
        marketId: Int? = nil,
        hasGroup: Bool,
        isLegacyPack: Bool = false
    ) {
        var params: [String: Any] = [
            "guess_day": guessDay,
            "tap_target": tapTarget,
            "has_group": hasGroup,
            "is_legacy_pack": isLegacyPack,
        ]
        if let cardIndex {
            params["card_index"] = cardIndex
        }
        if let marketId {
            params["market_id"] = marketId
        }
        log("guess_results_tap", params)
    }

    nonisolated static func trackDiscoverCategoryFilter(category: String) {
        log("filter_category", [
            "action": "select",
            "category": category,
            "surface": "discover",
        ])
    }

    nonisolated static func trackDiscoverTuningReset(affinityCount: Int) {
        log("discover_tuning_reset", [
            "affinity_count": affinityCount,
            "surface": "discover",
        ])
    }

    /// L2-215 Item 1 (#1486): an empty predictive envelope (concept/bundle/tournament/
    /// futures with neither a renderable probability nor an authoritative result) was
    /// failed closed at the client eligibility boundary. Carries ONLY the card type,
    /// the machine reason, a count, and the surface — no ids, names, sessions, or
    /// market text.
    nonisolated static func trackFeedEnvelopeSuppressed(type: String, reason: String, count: Int, surface: String) {
        log("feed_card_suppressed", [
            "card_type": type,
            "suppression_reason": reason,
            "count": count,
            "surface": surface,
        ])
    }

    // MARK: - Discover Feed Latency (#1465 — stale-while-revalidate last-good cache)

    /// A stale-while-revalidate cache observation from `DiscoverViewModel`.
    /// Isolates perceived time-to-first-card (cache decode/render) from the server
    /// round-trip so the client win is measurable without implying the backend
    /// cold miss (#1459) is fixed. Carries no PII and no card content.
    nonisolated static func trackDiscoverFeedCache(_ telemetry: DiscoverFeedTelemetry) {
        log("discover_feed_cache", [
            "outcome": telemetry.outcome.rawValue,
            "cache_decode_ms": telemetry.cacheDecodeMs ?? -1,
            "network_ms": telemetry.networkMs ?? -1,
            "item_count": telemetry.itemCount,
            "cache_age_seconds": telemetry.cacheAgeSeconds ?? -1,
            // Latency-attribution milestones (L2-201 / L2-206 · #1472). -1 marks a
            // stage that did not run for this observation. `data_ready_ms` is the
            // model-assignment milestone (NOT the on-screen first render — that is
            // the separate `discover_feed_first_render` event). Opaque status only.
            "auth_ready_ms": telemetry.authReadyMs ?? -1,
            "backend_elapsed_ms": telemetry.backendElapsedMs ?? -1,
            "merge_ms": telemetry.mergeMs ?? -1,
            "data_ready_ms": telemetry.dataReadyMs ?? -1,
            "cache_store_ms": telemetry.cacheStoreMs ?? -1,
            "cache_status": telemetry.cacheStatus ?? "unknown",
            "app_build": appBuild(),
            "surface": "discover",
        ])
    }

    /// The on-screen first-render milestone (L2-206 / #1472, Item 3): the elapsed
    /// time from Discover load start to the FIRST eligible card's `onAppear`. This
    /// is deliberately distinct from `data_ready_ms` (model assignment) so a fast
    /// data-ready can never be mistaken for a fast first paint. Emitted once per
    /// load by the view. Carries no PII, token, or market content.
    nonisolated static func trackDiscoverFirstRender(
        firstRenderMs: Double,
        fromCache: Bool,
        itemCount: Int
    ) {
        log("discover_feed_first_render", [
            "first_render_ms": firstRenderMs,
            "from_cache": fromCache,
            "item_count": itemCount,
            "app_build": appBuild(),
            "surface": "discover",
        ])
        trackScreenTiming(
            surface: ScreenTimingSurface.discover,
            firstRenderMs: firstRenderMs,
            itemCount: itemCount
        )
    }

    // MARK: - Screen timing (latency/121)

    /// The felt number, in the SAME packet the web emits, so one table covers
    /// both. Emitted ALONGSIDE the three bespoke rails above rather than instead
    /// of them: those carry surface-specific attribution (`from_cache`, the stage
    /// breakdown) that this packet deliberately does not, and deleting them to
    /// avoid a duplicate would trade a comparable table for a lost diagnosis.
    ///
    /// This is the bridge, not the whole rail. It gives Discover, Sports and My
    /// Stuff a row on day one without touching a single view. Every other screen
    /// gets one by attaching `.screenTiming(_:)` and `.firstRealCard()`, which
    /// also fills in the `fold_ms` / `interactive_ms` columns this bridge cannot
    /// know.
    ///
    /// 🔴 IT DOES NOT LOG DIRECTLY, and that is the CERT-782 repair. Emission is
    /// owned by `ScreenTimingSession`, because the row this call produces is not
    /// the only row the screen entry can produce: the SAME entry also emits when
    /// the deadline expires with nothing on screen, and exactly one of the two
    /// may win. A screen that renders nothing renders FAST, so the losing case is
    /// the one worth reporting and it has no first render to hang a call on.
    nonisolated static func trackScreenTiming(
        surface: String,
        firstRenderMs: Double,
        itemCount: Int
    ) {
        ScreenTimingSession.reportBridged(
            surface: surface,
            firstCardMs: Int(firstRenderMs.rounded()),
            cardCount: itemCount
        )
    }

    /// Non-PII build reachability tag for latency traces (L2-206 Item 3): the
    /// short version + build number (e.g. `1.4.2 (231)`), so a trace can be mapped
    /// to the exact archive/TestFlight build it came from. No user data.
    nonisolated static func appBuild() -> String {
        let info = Bundle.main.infoDictionary
        let short = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "\(short) (\(build))"
    }

    /// The server-side split of an offset-0 feed fetch, milestone-attributed
    /// (L2-201 / #1472): local auth-token resolution, network round-trip (TTFB +
    /// download), client payload decode, the backend's own build time
    /// (`X-Feed-Elapsed-Ms`), the cache status header (`X-Feed-Cache`), and the
    /// response byte size. Emitted from `APIClient` (#1465). Carries no PII,
    /// token, payload, or market question. Any missing value is reported as -1.
    nonisolated static func trackDiscoverFeedNetwork(
        networkMs: Double,
        decodeMs: Double,
        itemCount: Int,
        authReadyMs: Double? = nil,
        backendElapsedMs: Double? = nil,
        responseBytes: Int? = nil,
        cacheStatus: String? = nil,
        cacheStoreMs: Double? = nil
    ) {
        log("discover_feed_network", [
            "network_ms": networkMs,
            "decode_ms": decodeMs,
            "item_count": itemCount,
            "auth_ready_ms": authReadyMs ?? -1,
            "backend_elapsed_ms": backendElapsedMs ?? -1,
            "response_bytes": responseBytes ?? -1,
            // Cache-store time is measured off the first-card path and reported for
            // observability only (L2-206 Item 2/3); -1 when not yet measured.
            "cache_store_ms": cacheStoreMs ?? -1,
            "cache_status": cacheStatus ?? "unknown",
            "app_build": appBuild(),
            "surface": "discover",
        ])
    }

    // MARK: - Sports Feed Latency (L2-207 / #1480 — progressive first-card)

    /// One progressive-load milestone for the native Sports tab. The Sports tab
    /// issues three independent requests (main fast `mode=sports` feed, events
    /// backfill, grouped futures); each reports its data-ready under a stable
    /// `stage` label (`sports_main` / `sports_events_backfill` / `sports_grouped`)
    /// so first paint (the main stage) can be told apart from the siblings that
    /// merge in afterward. `first_real_card_ms` is only set on the main stage — the
    /// moment the skeleton is removed. Carries no PII, token, session, market text,
    /// or raw query — only opaque timings, a stage label, and a count.
    nonisolated static func trackSportsFeedStage(_ stage: SportsFeedStage) {
        log("sports_feed_stage", [
            "stage": stage.kind.rawValue,
            "data_ready_ms": stage.dataReadyMs,
            "item_count": stage.itemCount,
            "success": stage.success,
            "app_build": appBuild(),
            "surface": "sports",
        ])
    }

    /// The Sports main request's NETWORK trace — the sibling of
    /// `discover_feed_network`, and the one thing the Sports rails were missing
    /// (native/006). `cache_status` is the server's `X-Feed-Cache` arm, or
    /// `client_ttl` when the call never left the device; a first-card time read
    /// without it can be off by 4x purely on which arm the launch landed on.
    ///
    /// No `item_count` here on purpose: `sports_feed_stage` reports the count for
    /// the same request milliseconds later, and one honest source beats two that
    /// can disagree. Carries no PII, token, session, market text, or raw query.
    nonisolated static func trackSportsFeedNetwork(_ trace: APIClient.RequestTrace) {
        log("sports_feed_network", [
            "cache_status": trace.cacheStatus,
            "backend_elapsed_ms": trace.backendElapsedMs ?? -1,
            "auth_ready_ms": trace.authReadyMs,
            "network_ms": trace.networkMs,
            "decode_ms": trace.decodeMs,
            "response_bytes": trace.responseBytes,
            "app_build": appBuild(),
            "surface": "sports",
        ])
    }

    /// The on-screen first-render milestone for the native Sports tab (L2-209 Item 2
    /// / C68). Deliberately distinct from `sports_feed_stage`'s `data_ready_ms`
    /// (model assignment): this fires from the FIRST renderable Sports card's SwiftUI
    /// appearance, once per load, and NEVER for an empty successful main — so it
    /// reflects real first paint rather than a fast model assignment. No PII.
    nonisolated static func trackSportsFirstRender(
        firstRenderMs: Double,
        itemCount: Int
    ) {
        log("sports_feed_first_render", [
            "first_render_ms": firstRenderMs,
            "item_count": itemCount,
            "app_build": appBuild(),
            "surface": "sports",
        ])
        trackScreenTiming(
            surface: ScreenTimingSurface.sports,
            firstRenderMs: firstRenderMs,
            itemCount: itemCount
        )
    }

    // MARK: - My Stuff Latency (L2-217 / C88 — identity boundary + first team card)

    /// One My Stuff load milestone. `required_data_ready` is the REQUIRED team
    /// feed's model assignment; `optional_merge` is the supplemental team-futures
    /// section landing afterward. Neither is a first render — that is the separate,
    /// view-driven `my_stuff_first_render` event — so a fast model assignment can
    /// never be read as a fast first paint. `-1` marks a stage that did not run or
    /// is not separately measurable. Carries no uid, email, token, session id,
    /// item id, or market text; the outcome class comes from a closed enum.
    nonisolated static func trackMyStuffStage(_ stage: MyStuffLoadStage) {
        log("my_stuff_load", [
            "stage": stage.kind.rawValue,
            "auth_ready_ms": stage.authReadyMs,
            "network_ms": stage.networkMs,
            // Not separately measurable from the view model — reported as -1 rather
            // than guessed, matching the Discover/Sports rails' convention.
            "backend_elapsed_ms": -1,
            "decode_ms": -1,
            "required_data_ready_ms": stage.requiredDataReadyMs,
            "first_render_ms": -1,
            "cache_outcome": stage.cacheOutcome,
            "cache_age_seconds": stage.cacheAgeSeconds,
            "item_count": stage.itemCount,
            "app_build": appBuild(),
            "surface": "my_stuff",
            "outcome_class": stage.outcomeClass.rawValue,
            "has_pins": stage.hasPins,
            "state": stage.state,
        ])
    }

    /// The on-screen first-render milestone for My Stuff (L2-217 Item 3 / C88):
    /// the FIRST real team card's SwiftUI appearance, once per render generation.
    /// It NEVER fires for a model assignment, an empty success, a cancellation, or
    /// a superseded identity — the view model stamps no render token in those
    /// cases, so there is nothing to emit. No PII.
    nonisolated static func trackMyStuffFirstRender(
        firstRenderMs: Double,
        itemCount: Int,
        fromCache: Bool
    ) {
        log("my_stuff_first_render", [
            "first_render_ms": firstRenderMs,
            "item_count": itemCount,
            "from_cache": fromCache,
            "app_build": appBuild(),
            "surface": "my_stuff",
        ])
        trackScreenTiming(
            surface: ScreenTimingSurface.myStuff,
            firstRenderMs: firstRenderMs,
            itemCount: itemCount
        )
    }

    // MARK: - Push

    /// A notification tap (Queue 311 A4 / #1159). `payloadId` is the campaign id
    /// the server stamped on the send (`digest-YYYYMMDD`), and is what joins
    /// this open to the server-side `push_sent` — without it the funnel has two
    /// unrelated counts instead of a rate. Carries no user, device, or market
    /// content.
    nonisolated static func trackPushOpened(
        payloadId: String? = nil,
        surface: String = "digest",
        destinationType: String = "other"
    ) {
        var params: [String: Any] = [
            "surface": surface,
            "destination_type": destinationType,
        ]
        if let payloadId {
            params["payload_id"] = payloadId
        }
        log("push_opened", params)
    }

    // MARK: - Notifications, Live Activities & Widgets (#13261 Rows 11–13)

    nonisolated static func trackPushPermissionResult(
        granted: Bool,
        surface: String = "system_prompt"
    ) {
        log("push_permission_result", [
            "outcome": granted ? "granted" : "denied",
            "surface": surface,
        ])
    }

    nonisolated static func trackLiveActivityAction(
        action: String,
        eventId: Int,
        outcome: String,
        surface: String = "event_detail"
    ) {
        log("live_activity_action", [
            "action": action,
            "event_id": eventId,
            "outcome": outcome,
            "surface": surface,
        ])
    }

    nonisolated static func trackWidgetOpen(
        widgetKind: String,
        destinationType: String
    ) {
        log("widget_open", [
            "widget_kind": WidgetAndAlertTelemetry13261.normalizedWidgetKind(widgetKind),
            "destination_type": destinationType,
            "surface": "widget",
        ])
    }

    // MARK: - Predictions

    nonisolated static func trackPredictionSubmit(
        marketId: Int,
        guess: String,
        threshold: Int,
        actualProbability: Double,
        correct: Bool,
        contentType: String,
        category: String?
    ) {
        log("prediction_submit", [
            "market_id": marketId,
            "guess": guess,
            "threshold": threshold,
            "actual_probability": actualProbability,
            "correct": correct,
            "content_type": contentType,
            "category": category ?? "unknown",
            "surface": "discover",
        ])
    }

    // MARK: - Onboarding Lifecycle

    nonisolated static func trackOnboardingStart(entryPoint: String) {
        log("onboarding_start", [
            "entry_point": entryPoint,
        ])
    }

    nonisolated static func trackOnboardingSkip(lastStep: Int, lastStepName: String) {
        log("onboarding_skip", [
            "last_step_completed": lastStep,
            "last_step_name": lastStepName,
        ])
    }

    // MARK: - Search

    /// As with `trackSearch`, the raw `query` is reduced to bounded metadata at
    /// the boundary — the shared `query_hash` is what joins this click back to
    /// the search that produced it without revealing which result was tapped.
    nonisolated static func trackSearchResultClick(query: String, resultType: String, position: Int) {
        log("search_result_click", [
            "query": query,
            "result_type": resultType,
            "position": position,
        ])
    }

    // MARK: - Navigation

    nonisolated static func trackNavigation(fromPage: String, toPage: String) {
        log("navigation_click", [
            "click_type": "nav_tab",
            "from_page": fromPage,
            "to_page": toPage,
        ])
    }

    // MARK: - Return Visit

    nonisolated static func trackReturnVisit(daysSinceLast: Int, sessionNumber: Int) {
        log("return_visit", [
            "days_since_last": daysSinceLast,
            "session_number": sessionNumber,
        ])
    }

    // MARK: - First-Week Measurement (#13261 Rows 6 & 7)

    nonisolated static func trackPinItem(
        action: String,
        itemType: String,
        itemId: Int,
        surface: String = "iphone"
    ) {
        log("pin_item", [
            "action": action,
            "item_type": itemType,
            "item_id": String(itemId),
            "surface": surface,
        ])
    }

    nonisolated static func trackFollowTeam(
        action: String,
        sport: String?,
        relationType: String,
        surface: String
    ) {
        log("follow_team", [
            "action": action,
            "sport": (sport?.isEmpty == false) ? sport! : "unknown",
            "relation_type": FirstWeekTelemetry13261.normalizedRelationType(relationType),
            "surface": surface,
        ])
    }

    nonisolated static func trackSessionOpen(
        isFirstSession: Bool,
        sessionNumber: Int,
        entryType: String,
        firstScreen: String
    ) {
        log("session_open", [
            "is_first_session": isFirstSession,
            "session_number": sessionNumber,
            "entry_type": entryType,
            "first_screen": firstScreen,
        ])
    }

    nonisolated static func trackSharedLinkOpen(
        entryType: String,
        destinationType: String,
        source: String,
        medium: String
    ) {
        log("shared_link_open", [
            "entry_type": entryType,
            "destination_type": destinationType,
            "source": source,
            "medium": medium,
        ])
    }

    // MARK: - Set Hubs & Game Page Interactions (#13261 rows 9 & 10)

    private nonisolated static let allowedCollectionActions: Set<String> = [
        "open_event", "open_market", "open_more_on_game", "open_child_collection", "refresh",
    ]
    private nonisolated static let allowedGamePageActions: Set<String> = [
        "expand", "collapse", "filter", "open", "tap",
    ]
    private nonisolated static let allowedGamePageSections: Set<String> = [
        "sources", "models", "props", "story", "chart",
    ]

    nonisolated static func sanitizeSlugToken(_ raw: String) -> String {
        let base = raw.split(whereSeparator: { $0 == "?" || $0 == "#" || $0 == "/" }).first.map(String.init) ?? ""
        let lower = base.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let filtered = String(lower.unicodeScalars.filter {
            ("a"..."z").contains($0) || ("0"..."9").contains($0) || $0 == "-" || $0 == "_"
        }.prefix(64))
        return filtered.isEmpty ? "unknown" : filtered
    }

    nonisolated static func trackCollectionHubAction(slug: String, actionKind: String, itemType: String? = nil) {
        let safeAction = allowedCollectionActions.contains(actionKind) ? actionKind : "other"
        var params: [String: Any] = [
            "slug": sanitizeSlugToken(slug),
            "action_kind": safeAction,
            "surface": "collection_hub",
        ]
        if let itemType, ["event", "market", "collection"].contains(itemType) {
            params["item_type"] = itemType
        }
        log("collection_hub_action", params)
    }

    nonisolated static func trackGamePageAction(actionKind: String, section: String, sport: String? = nil) {
        let safeAction = allowedGamePageActions.contains(actionKind) ? actionKind : "tap"
        let safeSection = allowedGamePageSections.contains(section) ? section : "other"
        log("game_page_action", [
            "action_kind": safeAction,
            "section": safeSection,
            "sport": sport ?? "unknown",
            "surface": "event_detail",
        ])
    }

    // MARK: - User Identity

    nonisolated static func setUserId(_ userId: String?) {
        identify { Analytics.setUserID(userId) }
    }

    nonisolated static func setUserProperty(_ value: String?, forName name: String) {
        identify { Analytics.setUserProperty(value, forName: name) }
    }

    /// The Crashlytics user id, gated on the same grant.
    ///
    /// A THIRD direct-to-Firebase identity call, beyond the two P5 named: the
    /// app entry point called `Crashlytics.crashlytics().setUserID(...)` on
    /// every auth change. Crashlytics collection is now off by default, so this
    /// was the smallest of the three leaks — but "the SDK is probably disabled"
    /// is not a consent gate, and leaving one identity call ungated is how the
    /// "one boundary" comment became untrue the first time.
    nonisolated static func setCrashReportingUserId(_ userId: String) {
        identify { Crashlytics.crashlytics().setUserID(userId) }
    }
}
