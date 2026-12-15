import Foundation

/// Values are computed by the server. An unavailable earning record stays absent.
nonisolated struct LabelReviewProgress: Decodable, Sendable, Equatable {
    let personal: Summary
    let helpers: [Summary]
    var planEditor: LabelPlanOffer? = nil

    /// Local progress never grants access to another account or payment controls.
    var personalOnly: Self {
        let s = personal
        return .init(personal: .init(
            label: s.label, facts: s.facts, consistency: s.consistency,
            pending: s.pending, held: s.held, effects: s.effects,
            earnings: s.earnings, settlementId: nil, factWindows: s.factWindows,
            trialCounts: s.trialCounts, earningDetail: s.earningDetail
        ), helpers: [])
    }

    nonisolated struct Summary: Decodable, Sendable, Equatable {
        let label: String
        let facts: Count
        let consistency: Count
        let pending: Int
        let held: Int
        let effects: [Effect]
        let earnings: Earnings?
        let settlementId: String?
        let factWindows: FactWindows?
        let trialCounts: TrialCounts?
        var termsEditor: LabelTermsOffer? = nil
        var earningDetail: LabelEarningDetail? = nil
        var hourly: [LabelHourly]? = nil
        var catches: [LabelCatch]? = nil

        var payable: Amount? {
            if let earningDetail { return earningDetail.valid ? earningDetail.ready : nil }
            return earnings?.unpaid
        }

        var factComparison: String? {
            guard facts.isValid, facts.total >= 20,
                  let recent = factWindows?.recent, let previous = factWindows?.previous,
                  (0...10).contains(recent), (0...10).contains(previous) else { return nil }
            let correct = recent + previous
            // Both the right answers and the misses must fit the lifetime totals.
            guard correct <= facts.correct, 20 - correct <= facts.total - facts.correct else { return nil }
            return "Most recent \(recent) of 10 · Previous \(previous) of 10"
        }

        var verified: [Effect] { effects.filter { $0.stage == "verified" } }
        var proposed: [Effect] { effects.filter { $0.stage == "proposed" } }
        var reviewLine: String? {
            guard !proposed.isEmpty else { return nil }
            return "\(verified.count) verified · \(proposed.count) awaiting verification"
        }

        var isValid: Bool {
            !label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                facts.isValid && consistency.isValid && pending >= 0 && held >= 0 &&
                effects.allSatisfy { $0.stage == "verified" || $0.stage == "proposed" } &&
                earningDetail?.valid != false &&
                earnings?.valid(for: earningDetail) != false
        }
    }

    /// Treat the four offline counts as one optional report. Never invent missing zeros.
    nonisolated struct TrialCounts: Decodable, Sendable, Equatable {
        nonisolated struct Values: Decodable, Sendable, Equatable {
            let kept: Int
            let discarded: Int
            let waiting: Int
            let excluded: Int
        }

        let values: Values?

        init(from decoder: Decoder) {
            guard let report = try? Values(from: decoder) else {
                values = nil
                return
            }
            let counts = [report.kept, report.discarded, report.waiting, report.excluded]
            values = counts.allSatisfy { $0 >= 0 } && counts.contains { $0 > 0 } ? report : nil
        }
    }

    /// A bad optional comparison must never hide the main progress report.
    nonisolated struct FactWindows: Decodable, Sendable, Equatable {
        let recent: Int?
        let previous: Int?

        private enum CodingKeys: String, CodingKey { case recent, previous }

        init(from decoder: Decoder) {
            let values = try? decoder.container(keyedBy: CodingKeys.self)
            recent = try? values?.decode(Int.self, forKey: .recent)
            previous = try? values?.decode(Int.self, forKey: .previous)
        }
    }

    nonisolated struct Count: Decodable, Sendable, Equatable {
        let correct: Int
        let total: Int

        var isValid: Bool { correct >= 0 && total >= correct }

        var misses: String? {
            guard isValid, correct < total else { return nil }
            let n = total - correct
            return "\(n) \(n == 1 ? "miss" : "misses") on checked facts."
        }

        var ratio: String? {
            guard total > 0, isValid else { return nil }
            return "\(correct) of \(total)"
        }

        var score: String? {
            guard let ratio else { return nil }
            return "\(ratio) · \(Int((100 * Double(correct) / Double(total)).rounded()))%"
        }
    }

    nonisolated struct Effect: Decodable, Sendable, Equatable {
        let text: String
        let stage: String
    }

    nonisolated struct Earnings: Decodable, Sendable, Equatable {
        let today: Amount
        let week: Amount
        let allTime: Amount
        let sincePayment: Amount
        let unpaid: Amount
        let lastPaidAt: String?
        let byKind: [Kind]

        private var paidTime: Date? {
            // ISO8601DateFormatter normalizes some impossible dates. A balance
            // must never be confirmed against a rolled-over payment day.
            guard let lastPaidAt,
                  lastPaidAt.range(
                    of: #"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"#,
                    options: .regularExpression
                  ) != nil else { return nil }
            let fields = lastPaidAt.prefix(10).split(separator: "-").compactMap { Int($0) }
            guard fields.count == 3,
                  DateComponents(year: fields[0], month: fields[1], day: fields[2])
                    .isValidDate(in: Calendar(identifier: .gregorian)) else { return nil }
            let iso = ISO8601DateFormatter()
            iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            return iso.date(from: lastPaidAt) ?? ISO8601DateFormatter().date(from: lastPaidAt)
        }

        var isValid: Bool { valid(for: nil) }

        func valid(for detail: LabelEarningDetail?) -> Bool {
            let matches = unpaid == sincePayment && (detail == nil || sincePayment == detail?.sincePayment)
            return (lastPaidAt == nil || paidTime != nil) &&
                [today, week, allTime, sincePayment, unpaid].allSatisfy(\.isValid) &&
                matches && sincePayment.cents <= allTime.cents &&
                byKind.allSatisfy { $0.useful >= 0 && $0.count >= $0.useful && $0.amount.isValid }
        }

        var hasRecordedPayment: Bool { paidTime != nil }

        var paidDate: String {
            guard let date = paidTime else { return "None recorded" }
            let format = DateFormatter()
            format.timeZone = TimeZone(identifier: "America/Los_Angeles")
            format.setLocalizedDateFormatFromTemplate("yMMMd")
            return format.string(from: date)
        }
    }

    nonisolated struct Kind: Decodable, Sendable, Equatable {
        let kind: String
        let count: Int
        let useful: Int
        let amount: Amount
    }

    nonisolated struct Amount: Codable, Sendable, Equatable {
        let cents: Int

        var isValid: Bool { cents >= 0 }

        var amountText: String {
            (Decimal(cents) / 100).formatted(.currency(code: "USD"))
        }
    }
}

nonisolated struct LabelSettlementRequest: Encodable, Sendable {
    let settlementId: String
}

nonisolated struct LabelSettlementResponse: Decodable, Sendable {
    let status: String
}

/// A monotonic clock for one visible prompt. Excludes time in another app.
nonisolated struct LabelAnswerClock {
    private var activeSince: TimeInterval?
    private var accumulated: TimeInterval = 0

    mutating func setActive(_ active: Bool, at time: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        if let start = activeSince, !active {
            accumulated += max(0, time - start)
            activeSince = nil
        } else if activeSince == nil, active {
            activeSince = time
        }
    }

    func milliseconds(at time: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Int {
        let duration = accumulated + (activeSince.map { max(0, time - $0) } ?? 0)
        return max(1, Int(min(60, duration) * 1_000))
    }
}

/// Exact text only. The app never computes earnings from a draft.
nonisolated struct LabelTermsValues: Codable, Sendable, Equatable {
    var rate = ""
    var dailyCap = ""
    var minimumMultiplier = ""
    var maximumMultiplier = ""
    var catchBonus = ""

    var complete: Bool {
        [rate, dailyCap, minimumMultiplier, maximumMultiplier, catchBonus].allSatisfy { !$0.isEmpty }
    }

    var validationMessage: String? {
        guard [rate, dailyCap, minimumMultiplier, maximumMultiplier, catchBonus].allSatisfy({
            $0.range(of: #"\A(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\z"#, options: .regularExpression) != nil
        }) else { return "Use nonnegative numbers with a decimal point if needed." }
        // Compare exact digits instead of silently rounding long multipliers.
        func parts(_ text: String) -> (Substring, Substring) {
            let split = text.split(separator: ".", maxSplits: 1)
            let fraction = split.count > 1 ? split[1] : Substring()
            return (split[0], fraction)
        }
        let (low, lowFraction) = parts(minimumMultiplier)
        let (high, highFraction) = parts(maximumMultiplier)
        let width = max(lowFraction.count, highFraction.count)
        func padded(_ fraction: Substring) -> String {
            String(fraction).padding(toLength: width, withPad: "0", startingAt: 0)
        }
        let reversed = (low.count, low, padded(lowFraction)) > (high.count, high, padded(highFraction))
        return reversed ? "Minimum multiplier can’t exceed maximum multiplier." : nil
    }
}

/// Ignore malformed or incomplete offers without suppressing the reviewer’s progress.
nonisolated struct LabelTermsOffer: Decodable, Sendable, Equatable {
    let revision: String?
    let values: LabelTermsValues?

    private enum CodingKeys: String, CodingKey { case revision, values }

    init(from decoder: Decoder) {
        if let data = try? decoder.container(keyedBy: CodingKeys.self),
           let token = try? data.decode(String.self, forKey: .revision),
           token.utf8.count == 64, token.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
           data.contains(.values) {
            if (try? data.decodeNil(forKey: .values)) == true {
                revision = token
                values = nil
                return
            }
            if let settings = try? data.decode(LabelTermsValues.self, forKey: .values), settings.validationMessage == nil {
                revision = token
                values = settings
                return
            }
        }
        revision = nil
        values = nil
    }
}

nonisolated struct LabelTermsRequest: Encodable, Sendable {
    let revision: String
    let values: LabelTermsValues
}

nonisolated struct LabelTermsResponse: Decodable, Sendable {
    let status: String
}
