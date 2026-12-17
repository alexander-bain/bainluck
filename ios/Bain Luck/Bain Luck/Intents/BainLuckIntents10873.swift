import AppIntents
import Foundation

// #10873 — the three actions of the first release: Open My Stuff, Open a game or
// market, Get probability. Native owns delivery; these are the source.
//
// The two OPEN actions bring the app forward and hand `IntentRouteHandoff10873`
// the same canonical link a widget or shared URL would carry, so they land
// exactly where that link lands and go through the app's one router. GET
// PROBABILITY answers without opening the app and reads only public data, so
// it works signed out. No action reads saved pins: private state stays on the
// My Stuff screen, which shows the signed-in reader's own content or asks them
// to sign in.

struct OpenMyStuffIntent10873: AppIntent {
    static let title: LocalizedStringResource = "Open My Stuff"
    static let description = IntentDescription(
        "Opens My Stuff in Bain Luck. If you're signed out, My Stuff asks you to sign in.")
    static let openAppWhenRun: Bool = true

    @available(iOS 26.0, macOS 26.0, visionOS 26.0, *)
    static var supportedModes: IntentModes { .foreground }

    @MainActor
    func perform() async throws -> some IntentResult {
        IntentRouteHandoff10873.shared.post(IntentLinks10873.myStuff)
        return .result()
    }
}

struct OpenGameOrMarketIntent10873: AppIntent {
    static let title: LocalizedStringResource = "Open Game or Market"
    static let description = IntentDescription(
        "Opens a game or market in Bain Luck. If more than one matches, you choose which.")
    static let openAppWhenRun: Bool = true

    @available(iOS 26.0, macOS 26.0, visionOS 26.0, *)
    static var supportedModes: IntentModes { .foreground }

    @Parameter(title: "Game or Market", requestValueDialog: "Which game or market?")
    var subject: GameOrMarketEntity10873

    static var parameterSummary: some ParameterSummary {
        Summary("Open \(\.$subject)")
    }

    @MainActor
    func perform() async throws -> some IntentResult {
        // `perform` runs only once `subject` has resolved, so a reader who backs
        // out of "Which one?" never reaches this line and nothing is opened.
        guard let link = subject.link, IntentRouteHandoff10873.shared.post(link) else {
            throw IntentFailure10873.cannotOpen
        }
        return .result()
    }
}

struct GetProbabilityIntent10873: AppIntent {
    static let title: LocalizedStringResource = "Get Probability"
    static let description = IntentDescription(
        "Says the chances Bain Luck shows for a game's two teams, or for one outcome of a market, and when they were recorded. A settled game or market answers with its result.")

    @Parameter(title: "Game or Market", requestValueDialog: "Which game or market?")
    var subject: GameOrMarketEntity10873

    /// Optional. A game answers for both teams at once unless a team is
    /// supplied (a saved shortcut can name one); a one-outcome market answers
    /// for that outcome. Only a market with more than one outcome asks, and
    /// nothing is picked for the reader.
    @Parameter(title: "Outcome")
    var outcome: OutcomeEntity10873?

    static var parameterSummary: some ParameterSummary {
        Summary("Get the chance for \(\.$outcome) in \(\.$subject)")
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        SiriProbabilityTipRule12315.markUsed() // #12315: the reader knows this one now
        let answer = try await answer(now: Date())
        return .result(value: answer.text, dialog: IntentDialog("\(answer.text)"))
    }

    @MainActor
    private func answer(now: Date) async throws -> ProbabilityAnswer10873 {
        let outcomeParameter = $outcome
        return try await Self.answer(subject: subject, outcome: outcome, now: now) { options, dialog in
            try await outcomeParameter.requestDisambiguation(among: options, dialog: dialog)
        }
    }

    /// One read of the detail feeds both the outcome list and the answer, so the
    /// reader chooses among exactly the outcomes the answer is computed from.
    /// #12417: shared with "Ask Bain Luck", which reaches the same subject
    /// through the reader's own words; `askOutcome` puts the question to the
    /// reader through the calling intent's own outcome parameter.
    @MainActor
    static func answer(
        subject: GameOrMarketEntity10873,
        outcome: OutcomeEntity10873?,
        now: Date,
        askOutcome: @MainActor ([OutcomeEntity10873], IntentDialog) async throws -> OutcomeEntity10873?
    ) async throws -> ProbabilityAnswer10873 {
        switch subject.kind {
        case .game:
            let event: EventDetail
            let id = subject.recordID
            do {
                event = try await IntentReadDeadline10873.run { try await APIClient.shared.fetchEvent(id: id) }
            } catch {
                return ProbabilityAnswer10873.failure(error, subject: subject.title)
            }
            // A supplied team answers for that team. Otherwise both teams answer
            // at once and Siri asks nothing more: on Alex's phone (Nov 9) it
            // stopped on "Running your shortcut" where this used to ask
            // "Which team?" (`ProbabilityAnswer10873.gameBothSides`).
            if let outcome,
               let match = OutcomeChoice10873.supplied(outcome.id, among: OutcomeEntity10873.options(for: event)),
               let side = GameSide10873(rawValue: match.key) {
                return ProbabilityAnswer10873.game(event, side: side, now: now)
            }
            return ProbabilityAnswer10873.gameBothSides(event, now: now)
        case .market:
            let market: FuturesMarketDetail
            let id = subject.recordID
            do {
                market = try await IntentReadDeadline10873.run {
                    try await APIClient.shared.fetchFuturesDetail(id: id, representation: .verifiedTitle)
                }
            } catch {
                return ProbabilityAnswer10873.failure(error, subject: subject.title)
            }
            // #12417: the server's answer named the outcome: answer for it,
            // no "Which outcome?". Only an outcome this market lists counts.
            if let named = subject.outcomeID, market.outcomes.contains(where: { $0.id == named }) {
                return ProbabilityAnswer10873.market(market, outcomeID: named, now: now)
            }
            let chosen = try await chooseOutcome(
                from: OutcomeEntity10873.options(for: market), supplied: outcome,
                dialog: "Which outcome?", ask: askOutcome)
            guard let chosen, let outcomeID = Int(chosen.key) else {
                return ProbabilityAnswer10873(
                    kind: .unavailable,
                    text: "\(market.name) has no outcomes listed right now.",
                    figure: nil)
            }
            return ProbabilityAnswer10873.market(market, outcomeID: outcomeID, now: now)
        }
    }

    /// The outcome to answer for. A supplied outcome counts only if it belongs to
    /// THIS subject (its identifier carries the subject's); otherwise, and when
    /// none was supplied, the reader picks. Only a lone outcome is taken unasked.
    @MainActor
    private func choose(from options: [OutcomeEntity10873], dialog: IntentDialog) async throws -> OutcomeEntity10873? {
        let outcomeParameter = $outcome
        return try await Self.chooseOutcome(from: options, supplied: outcome, dialog: dialog) { opts, dlg in
            try await outcomeParameter.requestDisambiguation(among: opts, dialog: dlg)
        }
    }

    @MainActor
    private static func chooseOutcome(
        from options: [OutcomeEntity10873],
        supplied outcome: OutcomeEntity10873?,
        dialog: IntentDialog,
        ask: @MainActor ([OutcomeEntity10873], IntentDialog) async throws -> OutcomeEntity10873?
    ) async throws -> OutcomeEntity10873? {
        if let outcome, let match = OutcomeChoice10873.supplied(outcome.id, among: options) {
            return match
        }
        switch OutcomeChoice10873.decide(optionCount: options.count) {
        case .none: return nil
        case .only: return options[0]
        case .ask: return try await ask(options, dialog)
        }
    }
}

/// #10873 — the read an answer waits for, at most `seconds`. Siri on Alex's
/// phone sat on "Running your shortcut" (Nov 9); past the deadline the action
/// says it couldn't load the game or market instead of leaving Siri waiting.
/// The read itself is cancelled with the group.
nonisolated enum IntentReadDeadline10873 {
    static let seconds: TimeInterval = 10

    struct TimedOut: Error, Equatable {}

    static func run<T: Sendable>(
        within limit: TimeInterval = seconds,
        _ read: @escaping @Sendable () async throws -> T
    ) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await read() }
            group.addTask {
                try await Task.sleep(nanoseconds: UInt64(limit * 1_000_000_000))
                throw TimedOut()
            }
            defer { group.cancelAll() }
            guard let first = try await group.next() else { throw TimedOut() }
            return first
        }
    }
}

/// The outcome rule as plain values, so it is testable without a Siri session.
nonisolated enum OutcomeChoice10873: Equatable, Sendable {
    case none
    case only
    case ask

    static func decide(optionCount: Int) -> Self {
        switch optionCount {
        case 0: return .none
        case 1: return .only
        default: return .ask
        }
    }

    /// The supplied outcome, if it is one of these options; nil otherwise.
    static func supplied(_ identifier: String, among options: [OutcomeEntity10873]) -> OutcomeEntity10873? {
        options.first { $0.id == identifier }
    }
}

nonisolated enum IntentFailure10873: Error, CustomLocalizedStringResourceConvertible {
    case cannotOpen

    var localizedStringResource: LocalizedStringResource {
        switch self {
        case .cannotOpen: return "Bain Luck couldn't open that."
        }
    }
}

nonisolated enum NumberSearchKind15578: String, AppEnum, Sendable {
    case closeRaces = "close races"
    case bigLeads = "big leads"
    case longShots = "long shots"

    static let typeDisplayRepresentation = TypeDisplayRepresentation(name: "Chance Search")
    static let caseDisplayRepresentations: [Self: DisplayRepresentation] = [
        .closeRaces: DisplayRepresentation(title: "Close races"),
        .bigLeads: DisplayRepresentation(title: "Big leads"),
        .longShots: DisplayRepresentation(title: "Long shots"),
    ]
}

nonisolated enum NumberSearchSiriRunner15578 {
    typealias Fetcher = @Sendable (String) async throws -> SearchResponse

    @MainActor
    static func execute(
        query: String,
        fetch: @escaping Fetcher = { q in
            try await APIClient.shared.fetchSearch(query: q, requiresNetwork: true)
        }
    ) async -> String {
        let normalized = NumberSearchShortcuts15578.normalizedQuery(for: query) ?? query
        var response: SearchResponse?
        var failed = false
        do {
            response = try await IntentReadDeadline10873.run {
                try await fetch(normalized)
            }
        } catch {
            failed = true
        }
        if let url = IntentLinks10873.search(query: normalized) {
            _ = IntentRouteHandoff10873.shared.post(url)
        }
        return NumberSearchShortcuts15578.spokenSummary(query: normalized, response: response, failed: failed)
    }
}

struct ShowNumberSearchIntent15578: AppIntent {
    static let title: LocalizedStringResource = "Search by Chance"
    static let description = IntentDescription(
        "Finds close races, big leads, or long shots in Bain Luck and opens Search.")
    static let openAppWhenRun: Bool = true

    @Parameter(title: "Search Type")
    var kind: NumberSearchKind15578

    @Parameter(title: "Category")
    var category: String?

    static var parameterSummary: some ParameterSummary {
        Summary("Show \(\.$kind) in \(\.$category)")
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        let trimmedCategory = category?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let query = trimmedCategory.isEmpty ? kind.rawValue : "\(kind.rawValue) in \(trimmedCategory)"
        let spoken = await NumberSearchSiriRunner15578.execute(query: query)
        return .result(value: spoken, dialog: IntentDialog("\(spoken)"))
    }
}

struct SearchAroundChanceIntent15578: AppIntent {
    static let title: LocalizedStringResource = "Search Around a Chance"
    static let description = IntentDescription(
        "Finds open markets near a percentage chance and opens Search in Bain Luck.")
    static let openAppWhenRun: Bool = true

    @Parameter(
        title: "Chance Percent",
        description: "Percentage between 1 and 99.",
        inclusiveRange: (lowerBound: 1, upperBound: 99),
        requestValueDialog: "What percentage chance would you like to search around?"
    )
    var targetPercent: Int

    @Parameter(title: "Category")
    var category: String?

    static var parameterSummary: some ParameterSummary {
        Summary("Search around \(\.$targetPercent)% in \(\.$category)")
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        let clamped = min(99, max(1, targetPercent))
        let trimmedCategory = category?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let rawQuery = trimmedCategory.isEmpty ? "around \(clamped)%" : "around \(clamped)% in \(trimmedCategory)"
        let spoken = await NumberSearchSiriRunner15578.execute(query: rawQuery)
        return .result(value: spoken, dialog: IntentDialog("\(spoken)"))
    }
}

/// The phrases Siri listens for. Every phrase names the app, as Apple requires.
/// Registering them promises these phrases and these Shortcuts actions — not
/// free-form questions.
nonisolated struct BainLuckShortcuts10873: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        // Ruling 208-A, second pass — the team inside the phrase, the way a
        // person asks. Alex, on the first set: "no human being would ever say
        // them." The team names come from `TeamQuery208B.suggestedEntities`,
        // refreshed at launch (`updateAppShortcutParameters`).
        AppShortcut(
            intent: TeamChanceIntent208B(),
            phrases: [
                "Ask \(.applicationName) about the \(\.$team)",
                "Ask \(.applicationName) about the \(\.$team) game",
                "Ask \(.applicationName) how the \(\.$team) are doing",
                "Ask \(.applicationName) if the \(\.$team) will win",
            ],
            shortTitle: "Ask About a Team",
            systemImageName: "sportscourt"
        )
        AppShortcut(
            intent: TeamWeekendChanceIntent11664(),
            phrases: [
                "Ask \(.applicationName) about the \(\.$team) this weekend",
                "Ask \(.applicationName) if the \(\.$team) win this weekend",
            ],
            shortTitle: "Weekend Team Chance",
            systemImageName: "calendar"
        )
        AppShortcut(
            intent: ShowNumberSearchIntent15578(),
            phrases: [
                "Show \(\.$kind) in \(.applicationName)",
                "\(.applicationName) \(\.$kind)",
            ],
            shortTitle: "Chance Searches",
            systemImageName: "scope"
        )
        AppShortcut(
            intent: GetProbabilityIntent10873(),
            phrases: [
                // "Bain Luck chance" reached the app with no Wallet question on
                // Alex's phone (Nov 16); kept. "Get a probability from Bain
                // Luck" was heard as Wallet twice of three; removed.
                "Ask \(.applicationName) about a game",
                "Ask \(.applicationName) who's going to win",
                "\(.applicationName) chance",
            ],
            shortTitle: "Get Probability",
            systemImageName: "percent"
        )
        // #12417: the reader's own words: Siri asks "What do you want to know?"
        // and the answer goes through the app's search, as the Search tab's would.
        AppShortcut(
            intent: AskBainLuckIntent12417(),
            phrases: [
                "Ask \(.applicationName)",
                "Ask \(.applicationName) something",
                "What does \(.applicationName) say",
                "Search \(.applicationName)",
            ],
            shortTitle: "Ask Bain Luck",
            systemImageName: "text.bubble"
        )
        AppShortcut(
            intent: OpenGameOrMarketIntent10873(),
            phrases: [
                "Open a game in \(.applicationName)",
                "Open a market in \(.applicationName)",
                "Find a game in \(.applicationName)",
                "\(.applicationName) game",
            ],
            shortTitle: "Open Game or Market",
            systemImageName: "magnifyingglass"
        )
        AppShortcut(
            intent: OpenMyStuffIntent10873(),
            phrases: [
                "Open My Stuff in \(.applicationName)",
                "Show My Stuff in \(.applicationName)",
                "Show my pinned markets in \(.applicationName)",
                "Go to My Stuff in \(.applicationName)",
                "\(.applicationName) My Stuff",
            ],
            shortTitle: "My Stuff",
            systemImageName: "person.fill"
        )
    }
}

/// Ruling 208-A — tells Siri the team names its phrases may carry. Called at
/// launch; here so the app file needs no AppIntents import.
enum SiriPhrases208B {
    static func refreshTeamNames() {
        BainLuckShortcuts10873.updateAppShortcutParameters()
    }
}
