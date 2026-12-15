import Foundation

/// A server receipt, never a client calculation. Today's answers can still change.
nonisolated struct LabelEarningDetail: Codable, Equatable, Sendable {
    typealias Amount = LabelReviewProgress.Amount
    let sincePayment: Amount
    let ready: Amount
    let counted: Int
    let checksCorrect: Int
    let checksTotal: Int
    let accuracyApplies: Bool
    let pendingCatches: Int
    let limitReached: Bool
    let provisional: Bool
    let unpaidAnswers: Int
    var missingRate: Bool? = nil

    var valid: Bool {
        sincePayment.isValid && ready.isValid && ready.cents <= sincePayment.cents &&
        counted >= 0 && checksCorrect >= 0 && checksTotal >= checksCorrect &&
        pendingCatches >= 0 && unpaidAnswers >= 0
    }

    var checkLine: String {
        guard checksTotal > 0 else { return "No checks yet" }
        return "\(checksCorrect) of \(checksTotal) checks right"
    }

    var catchLine: String {
        switch pendingCatches {
        case 0: "No notes waiting for review"
        case 1: "One note waiting for review"
        default: "\(pendingCatches) notes waiting for review"
        }
    }

    var limitNotice: String? {
        if missingRate == true {
            return limitReached
                ? "Saved without pay. No rate for this card. Daily limit reached."
                : "Saved without pay. No rate for this kind of card."
        }
        guard limitReached else { return nil }
        return "Daily limit reached. More answers today are saved without pay."
    }
}

nonisolated struct LabelHourly: Decodable, Equatable, Sendable {
    let kind: String
    let perHour: LabelReviewProgress.Amount?
}

nonisolated struct LabelCatch: Decodable, Equatable, Sendable, Identifiable {
    let receipt: String
    let kind: String
    let day: String
    let note: String
    let answer: String

    var id: String { receipt }
    var reviewHeading: String? {
        guard valid, let date = LabelDisplay.calendarDay(day) else { return nil }
        return [kind, answer == "fix" ? "Fix" : "Drop", date].joined(separator: " · ")
    }
    var valid: Bool {
        LabelPlanOffer.validToken(receipt) && ["fix", "drop"].contains(answer) &&
            LabelDisplay.hasText(kind) && LabelDisplay.hasText(note) && LabelPlan.validDay(day)
    }
}

nonisolated struct LabelCatchRequest: Encodable, Sendable {
    let receipt: String
}

nonisolated struct LabelPlanOffer: Decodable, Sendable, Equatable {
    nonisolated struct Kind: Decodable, Sendable, Equatable, Identifiable {
        let key: String
        let label: String
        var id: String { key }
    }

    let revision: String
    let kinds: [Kind]
    let values: LabelPlan?

    static func validToken(_ key: String) -> Bool {
        key.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
    }

    private enum CodingKeys: CodingKey { case revision, kinds, values }

    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: CodingKeys.self)
        revision = try data.decode(String.self, forKey: .revision)
        kinds = try data.decode([Kind].self, forKey: .kinds)
        values = try data.decode(LabelPlan?.self, forKey: .values)
        guard Self.validToken(revision), !kinds.isEmpty, Set(kinds.map(\.key)).count == kinds.count,
              kinds.allSatisfy({ LabelDisplay.hasText($0.label) &&
                  $0.key.range(of: #"\A[a-z]+\z"#, options: .regularExpression) != nil }),
              values?.validationMessage(for: kinds) == nil else {
            throw DecodingError.dataCorruptedError(forKey: .values, in: data, debugDescription: "Invalid settings")
        }
    }
}

/// Preserve typed digits exactly. Currency and percent strings are never rounded here.
nonisolated struct LabelPlan: Codable, Sendable, Equatable {
    var rates: [String: String] = [:]
    var dailyCap: String?
    var catchBonus = ""
    var minimumChecks = ""
    var recentChecks = ""
    var zeroPercent = ""
    var fullPercent = ""
    var startDay = ""

    private enum CodingKeys: CodingKey {
        case rates, dailyCap, catchBonus, minimumChecks, recentChecks, zeroPercent, fullPercent, startDay
    }

    func encode(to encoder: Encoder) throws {
        var fields = encoder.container(keyedBy: CodingKeys.self)
        try fields.encode(rates, forKey: .rates)
        try fields.encode(dailyCap, forKey: .dailyCap)
        try fields.encode(catchBonus, forKey: .catchBonus)
        try fields.encode(minimumChecks, forKey: .minimumChecks)
        try fields.encode(recentChecks, forKey: .recentChecks)
        try fields.encode(zeroPercent, forKey: .zeroPercent)
        try fields.encode(fullPercent, forKey: .fullPercent)
        try fields.encode(startDay, forKey: .startDay)
    }

    static func validDay(_ day: String) -> Bool {
        guard day.range(of: #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\z"#, options: .regularExpression) != nil else { return false }
        let parts = day.split(separator: "-").compactMap { Int($0) }
        return parts.count == 3 && parts[0] > 0 &&
            DateComponents(year: parts[0], month: parts[1], day: parts[2]).isValidDate(in: Calendar(identifier: .gregorian))
    }

    func validationMessage(for kinds: [LabelPlanOffer.Kind]) -> String? {
        func decimal(_ text: String) -> Bool {
            text.utf8.count <= 32 &&
                text.range(of: #"\A(?:0|[1-9][0-9]{0,8})(?:\.[0-9]+)?\z"#, options: .regularExpression) != nil
        }
        guard !kinds.isEmpty, Set(rates.keys) == Set(kinds.map(\.key)), rates.values.allSatisfy(decimal) else {
            return "Enter a rate for every kind of card."
        }
        guard decimal(catchBonus) else { return "Enter the bonus for a good catch." }
        guard dailyCap.map(decimal) != false else { return "Enter a daily limit or leave it blank." }
        guard [minimumChecks, recentChecks].allSatisfy({
            $0.range(of: #"\A[1-9][0-9]{0,8}\z"#, options: .regularExpression) != nil
        }) else { return "Use positive whole numbers for the check counts." }
        func parts(_ text: String) -> (Int, String)? {
            guard decimal(text) else { return nil }
            let split = text.split(separator: ".")
            guard let whole = Int(split[0]), whole <= 100 else { return nil }
            let fraction = split.count > 1 ? String(split[1]) : ""
            guard whole < 100 || fraction.allSatisfy({ $0 == "0" }) else { return nil }
            return (whole, fraction)
        }
        guard let low = parts(zeroPercent), let high = parts(fullPercent) else {
            return "Enter valid percentages without a percent sign."
        }
        let width = max(low.1.count, high.1.count)
        func padded(_ digits: String) -> String {
            digits.padding(toLength: width, withPad: "0", startingAt: 0)
        }
        guard (low.0, padded(low.1)) < (high.0, padded(high.1)) else {
            return "The full rate needs a higher score than the unpaid score."
        }
        return Self.validDay(startDay) ? nil : "Enter a calendar date as YYYY-MM-DD."
    }
}

nonisolated struct LabelPlanRequest: Encodable, Sendable {
    let revision: String
    let values: LabelPlan
}
