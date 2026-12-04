import Foundation

/// Kind of day pill on the Sports tab (#14515, Rulings 584: B & 593).
nonisolated enum SportsDayKind14515: String, Equatable, Sendable {
    case past
    case today
    case future
}

/// One day pill in the Sports tab's top row of days (#14515).
nonisolated struct SportsDayPill14515: Identifiable, Equatable, Sendable {
    let id: String
    let dayISO: String
    let shortLabel: String
    let accessibilityLabel: String
    let closingDayName: String
    let kind: SportsDayKind14515

    var isToday: Bool { kind == .today }
}

/// Pure helpers for building the Sports tab's row of days, closing line,
/// and per-day game list (`#14515`, Rulings 584: B & 593).
nonisolated enum SportsDayRow14515 {
    static let searchRowTitle = "Search any team or game"

    private static let posixLocale = Locale(identifier: "en_US_POSIX")

    static func dayISO(for date: Date, calendar: Calendar = .current) -> String {
        let components = calendar.dateComponents([.year, .month, .day], from: date)
        let year = components.year ?? 1970
        let month = components.month ?? 1
        let day = components.day ?? 1
        return String(format: "%04d-%02d-%02d", year, month, day)
    }

    static func todayID(now: Date = Date(), calendar: Calendar = .current) -> String {
        dayISO(for: calendar.startOfDay(for: now), calendar: calendar)
    }

    /// Builds Yesterday, Today, Tomorrow, and the coming days through Sunday
    /// (up to 7 days ahead so Sunday builds through next Sunday within the
    /// server's `[today - 2d, today + 8d]` window).
    static func pills(now: Date = Date(), calendar: Calendar = .current) -> [SportsDayPill14515] {
        var resolvedCalendar = calendar
        resolvedCalendar.locale = posixLocale
        let startOfToday = resolvedCalendar.startOfDay(for: now)

        let shortFormatter = DateFormatter()
        shortFormatter.calendar = resolvedCalendar
        shortFormatter.timeZone = resolvedCalendar.timeZone
        shortFormatter.locale = posixLocale
        shortFormatter.dateFormat = "EEE"

        let fullWeekdayFormatter = DateFormatter()
        fullWeekdayFormatter.calendar = resolvedCalendar
        fullWeekdayFormatter.timeZone = resolvedCalendar.timeZone
        fullWeekdayFormatter.locale = posixLocale
        fullWeekdayFormatter.dateFormat = "EEEE"

        let a11yDateFormatter = DateFormatter()
        a11yDateFormatter.calendar = resolvedCalendar
        a11yDateFormatter.timeZone = resolvedCalendar.timeZone
        a11yDateFormatter.locale = posixLocale
        a11yDateFormatter.dateFormat = "EEEE, MMM d"

        var result: [SportsDayPill14515] = []
        for offset in -1...7 {
            guard let date = resolvedCalendar.date(byAdding: .day, value: offset, to: startOfToday) else {
                continue
            }
            let iso = dayISO(for: date, calendar: resolvedCalendar)
            let weekday = resolvedCalendar.component(.weekday, from: date)
            let isSunday = (weekday == 1)

            let kind: SportsDayKind14515
            let shortLabel: String
            let closingDayName: String
            let a11yLabel: String

            switch offset {
            case -1:
                kind = .past
                shortLabel = "Yesterday"
                closingDayName = "Yesterday"
                a11yLabel = "Yesterday, \(a11yDateFormatter.string(from: date))"
            case 0:
                kind = .today
                shortLabel = "Today"
                closingDayName = "Today"
                a11yLabel = "Today, \(a11yDateFormatter.string(from: date))"
            case 1:
                kind = .future
                shortLabel = "Tomorrow"
                closingDayName = "Tomorrow"
                a11yLabel = "Tomorrow, \(a11yDateFormatter.string(from: date))"
            default:
                kind = .future
                shortLabel = shortFormatter.string(from: date)
                closingDayName = fullWeekdayFormatter.string(from: date)
                a11yLabel = a11yDateFormatter.string(from: date)
            }

            result.append(
                SportsDayPill14515(
                    id: iso,
                    dayISO: iso,
                    shortLabel: shortLabel,
                    accessibilityLabel: a11yLabel,
                    closingDayName: closingDayName,
                    kind: kind
                )
            )

            if offset >= 1 && isSunday {
                break
            }
        }
        return result
    }

    /// Exact closing line ruled in 593:
    /// `"That's all for Yesterday · 18 finals"` / `"That's all for Sunday · 24 games"`.
    /// Never printed when the server marks the day `truncated` (#14554 / Fable review).
    static func closingLine(for pill: SportsDayPill14515, count: Int, truncated: Bool = false) -> String? {
        guard !truncated else { return nil }
        let noun: String
        if pill.kind == .past {
            noun = count == 1 ? "final" : "finals"
        } else {
            noun = count == 1 ? "game" : "games"
        }
        return "That's all for \(pill.closingDayName) · \(count) \(noun)"
    }

    /// Deduplicates by `item.id` without dropping any unique server event and
    /// applies the selected category chip filter when not `"all"`.
    static func filteredDayItems(_ items: [FeedItem], categoryID: String) -> [FeedItem] {
        var seen = Set<String>()
        var unique: [FeedItem] = []
        unique.reserveCapacity(items.count)
        for item in items {
            if seen.insert(item.id).inserted {
                unique.append(item)
            }
        }
        guard categoryID != "all",
              let category = sportCategories.first(where: { $0.id == categoryID }) else {
            return unique
        }
        return unique.filter { category.matches($0) }
    }

    /// Groups a non-Today day's events by league under `401: B` / `544` / `#14514`,
    /// preserving biggest-first (`481: A`) order inside each league.
    static func leagueGroups(items: [FeedItem]) -> [SportsLeagueGroup401B] {
        SportsLeagueBands401B.grouped(items, band: .dayBiggestFirst)
    }
}
