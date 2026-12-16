import XCTest
@testable import Bain_Luck

/// #12417: "Ask Bain Luck", then the reader's own words, answered through the
/// app's search.
final class AskBainLuck12417Tests: XCTestCase {

    // MARK: - The spoken framing, dropped before search

    func testTheFramingAroundANameIsDropped() {
        XCTAssertEqual(SpokenRequest12417.queries(from: "What does Bain Luck say about the Celtics tonight?"),
                       ["celtics tonight", "celtics"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "Will the Patriots win this weekend"),
                       ["patriots win this weekend", "patriots"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "chances the Lakers win"), ["lakers win", "lakers"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "Who\u{2019}s favored in the Kentucky governor race?"),
                       ["kentucky governor race", "kentucky governor"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "celtics game"), ["celtics game", "celtics"])
    }

    func testANameAloneIsSearchedAsSpokenOnce() {
        XCTAssertEqual(SpokenRequest12417.queries(from: "  Patriots  "), ["patriots"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "super bowl"), ["super bowl"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "games tonight"), ["games tonight", "games"])
    }

    func testFramingIsOnlyEverAWholeWord() {
        XCTAssertEqual(SpokenRequest12417.queries(from: "Dodgers"), ["dodgers"], "\"do\" is not the start of Dodgers")
        XCTAssertEqual(SpokenRequest12417.queries(from: "Islanders"), ["islanders"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "Theo Von"), ["theo von"])
        XCTAssertEqual(SpokenRequest12417.queries(from: "Winnipeg"), ["winnipeg"], "a trailing \"win\" is a whole word")
    }

    func testNothingButFramingSearchesNothing() {
        XCTAssertEqual(SpokenRequest12417.queries(from: "what are the chances?"), [])
        XCTAssertEqual(SpokenRequest12417.queries(from: "   "), [])
        XCTAssertEqual(SpokenRequest12417.emptyReply, "Say a team, a game or a market, and Bain Luck will look it up.")
        XCTAssertEqual(SpokenRequest12417.notFoundReply("kentucky governor race"),
                       "Bain Luck didn't find a game or market for \u{201C}kentucky governor race\u{201D}.")
    }

    // MARK: - What one search answer does

    private func game(_ id: Int) -> GameOrMarketEntity10873 {
        GameOrMarketEntity10873(kind: .game, recordID: id, title: "Game \(id)", detail: nil)
    }

    func testAnExactAnswerIsAnsweredAtOnce() {
        guard case .answer(let entity) = AskChoice12417.decide(.game(game(1))) else { return XCTFail("game") }
        XCTAssertEqual(entity.recordID, 1)
        let market = GameOrMarketEntity10873(kind: .market, recordID: 9, title: "M", detail: nil)
        guard case .answer = AskChoice12417.decide(.market(market)) else { return XCTFail("market") }
    }

    func testAListOffersAHandfulAndNeverSpeaksTheFirstAsTheAnswer() {
        guard case .ask(let options) = AskChoice12417.decide(.list((1...20).map(game))) else { return XCTFail("list") }
        XCTAssertEqual(options.map(\.recordID), [1, 2, 3])
        guard case .ask = AskChoice12417.decide(.set([game(1), game(2)])) else { return XCTFail("set") }
    }

    func testALoneRowAsksConfirmationNamingTheMatchAndNoRowIsNotFound() {
        guard case .confirm(let only) = AskChoice12417.decide(.list([game(7)])) else { return XCTFail("confirm one") }
        XCTAssertEqual(only.recordID, 7)
        XCTAssertEqual(AskChoice12417.confirmPrompt(for: only), "Did you mean Game 7?")
        guard case .none = AskChoice12417.decide(.list([])) else { return XCTFail("none") }
    }

    func testABestGuessWithEmptyOrGuessOnlyListStillAsksWhichOne() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let emptyListJSON = #"{"query":"patroits","results":[],"futures":[],"answer":{"kind":"game","exact":false,"game":{"id":7,"home_team":"H","away_team":"A"}}}"#
        let emptyResponse = try decoder.decode(SearchResponse.self, from: Data(emptyListJSON.utf8))
        let emptyPlan = SearchAnswerPlan12417.plan(for: emptyResponse)
        guard case .list(let emptyEntities) = emptyPlan else { return XCTFail("expected list") }
        XCTAssertEqual(emptyEntities.map(\.id), ["game-7"])
        guard case .confirm(let emptyConfirmed) = AskChoice12417.decide(emptyPlan) else { return XCTFail("must confirm, never speak guess") }
        XCTAssertEqual(emptyConfirmed.id, "game-7")
        XCTAssertEqual(AskChoice12417.confirmPrompt(for: emptyConfirmed), "Did you mean A vs H?")

        let guessOnlyJSON = #"{"query":"patroits","results":[{"id":7,"home_team":"H","away_team":"A"}],"futures":[],"answer":{"kind":"game","exact":false,"game":{"id":7,"home_team":"H","away_team":"A"}}}"#
        let guessOnlyResponse = try decoder.decode(SearchResponse.self, from: Data(guessOnlyJSON.utf8))
        let guessOnlyPlan = SearchAnswerPlan12417.plan(for: guessOnlyResponse)
        guard case .list(let guessOnlyEntities) = guessOnlyPlan else { return XCTFail("expected list") }
        XCTAssertEqual(guessOnlyEntities.map(\.id), ["game-7"])
        guard case .confirm(let guessOnlyConfirmed) = AskChoice12417.decide(guessOnlyPlan) else { return XCTFail("must confirm, never speak guess") }
        XCTAssertEqual(guessOnlyConfirmed.id, "game-7")

        let marketGuessJSON = #"{"query":"patroits","results":[],"futures":[{"id":501,"name":"NFL Super Bowl Winner"}],"answer":{"kind":"market","exact":false,"market":{"id":501,"name":"NFL Super Bowl Winner"}}}"#
        let marketGuessResponse = try decoder.decode(SearchResponse.self, from: Data(marketGuessJSON.utf8))
        let marketGuessPlan = SearchAnswerPlan12417.plan(for: marketGuessResponse)
        guard case .confirm(let marketGuessConfirmed) = AskChoice12417.decide(marketGuessPlan) else { return XCTFail("must confirm, never speak market guess") }
        XCTAssertEqual(marketGuessConfirmed.id, "market-501")
    }

    func testAnOutcomeGuessDoesNotListItsMarketTwice() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let json = #"{"query":"pats super bowl","results":[],"futures":[{"id":501,"name":"NFL Super Bowl Winner"},{"id":502,"name":"AFC Winner"}],"answer":{"kind":"outcome","exact":false,"market":{"id":501,"name":"NFL Super Bowl Winner"},"outcome":{"id":7001,"name":"New England Patriots"}}}"#
        let response = try decoder.decode(SearchResponse.self, from: Data(json.utf8))
        let plan = SearchAnswerPlan12417.plan(for: response)
        XCTAssertEqual(plan.entities.map(\.id), ["outcome-501-7001", "market-502"])
        guard case .ask(let asked) = AskChoice12417.decide(plan) else { return XCTFail("expected ask") }
        XCTAssertEqual(asked.map(\.id), ["outcome-501-7001", "market-502"])
    }

    // MARK: - One search, one answer, no second resolver

    func testTheIntentReadsTheSearchAnswerAndTheSameProbabilityAnswer() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Intents/AskBainLuck12417.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        XCTAssertTrue(source.contains("APIClient.shared.fetchSearch(query: query)"), "the Search tab's request")
        XCTAssertTrue(source.contains("SearchAnswerPlan12417.plan(for: response"), "read as Get Probability reads it")
        XCTAssertTrue(source.contains("GetProbabilityIntent10873.answer(subject: subject"), "the same spoken answer")
        XCTAssertTrue(source.contains("SiriProbabilityTipRule12315.markUsed()"), "marks probability tip used")
        for other in ["response.teams", "response.collections", "fetchEvents(", "fetchFutures("] {
            XCTAssertFalse(source.contains(other), "no resolver of its own: \(other)")
        }
    }

    func testSiriListensForAskBainLuck() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Intents/BainLuckIntents10873.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        let shortcut = try XCTUnwrap(source.range(of: "intent: AskBainLuckIntent12417()"))
        let phrases = String(source[shortcut.upperBound...].prefix(400))
        for phrase in ["\"Ask \\(.applicationName)\"", "\"What does \\(.applicationName) say\""] {
            XCTAssertTrue(phrases.contains(phrase), phrase)
        }
        XCTAssertFalse(phrases.lowercased().contains("question"), "a market is not a \"question\" (#11547)")
    }
}
