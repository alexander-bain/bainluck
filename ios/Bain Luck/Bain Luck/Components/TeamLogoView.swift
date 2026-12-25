import SwiftUI

/// Async team logo image with cached loading, ESPN fallback, flag fallback, and colored-initial fallback.
struct TeamLogoView: View {
    let url: String?
    let teamName: String
    /// **This is drawn as TEXT, not only as a tint — #7036, fourth arm.**
    ///
    /// Whenever no cached crest or photograph is ready yet (`initialsFallback`),
    /// including while an async fetch is still in flight, when a URL is absent,
    /// or when the fetch + ESPN fallback fail, this view paints the badge's
    /// letters with `Text(...).foregroundStyle(color)` over a 20%-opacity disc
    /// — never an empty blank circle (#13823).
    ///
    /// **Which of those is reachable, measured 2026-09-20 rather than read off
    /// the `if`:** not the first. `teams` holds **0** rows carrying a stored
    /// `primary_color` and no logo url — every club with a colour has a crest.
    /// So the letters appear when a fetch FAILS: offline, dead CDN, a load that
    /// loses its race. That is a smaller claim than "a crest-less club draws
    /// blank letters", and it is the true one.
    ///
    /// So a caller may not hand this a raw `teams.primary_color`. 146 of 1,464
    /// stored colours are under WCAG 3:1 against the white card (26 of them are
    /// exactly `#ffffff`), and in that failure state each one renders this
    /// circle as a blank space where the club's initials belong — present in the
    /// hierarchy, correct to VoiceOver, invisible to a reader. Resolve through
    /// `TeamTextContrast.textHexOnCard(_:fallback:)` first; the call sites that
    /// do are asserted in `BadgeLettersResolveTeamColourThroughTheFloor7036Tests`.
    ///
    /// The contract is stated here rather than enforced by taking a hex because
    /// several callers legitimately pass a colour that never came from a team
    /// row at all (`OnboardingView` passes `.blue`), and narrowing the parameter
    /// would force those to invent a hex for a colour they already have.
    let color: Color
    var size: CGFloat = 28
    /// Optional sport key for ESPN logo fallback (e.g., "basketball_nba")
    var sportKey: String? = nil
    /// Whether `url` is a PHOTOGRAPH OF A PERSON rather than a crest or a flag
    /// (#2919 native half). A crest is transparent art that must be shown whole,
    /// so it fits; a portrait head-and-shoulders shot fitted into a square slot
    /// becomes a letterboxed sliver, so it fills and is cropped square. Defaults
    /// to false, which is every existing call site unchanged.
    var isPhotograph: Bool = false
    /// The OTHER competitor of this matchup, where the caller draws both circles
    /// at once (#4720). Supplying it is what lets the badge grow off a word the
    /// two sides share — see `badge(teamName:opponentName:)`. Defaults to nil,
    /// which is every one-circle surface unchanged.
    var opponentName: String? = nil
    /// Ruling 194-A — provider-served team abbreviation (e.g. `DUKE`, `ALA`)
    /// shown on the fallback badge when a logo is missing or fails to load.
    var abbreviation: String? = nil
    var opponentAbbreviation: String? = nil

    @Environment(\.colorScheme) private var colorScheme
    @State private var image: PlatformImage?
    @State private var loadedURL: String?
    @State private var needsDarkBacking = false
    @State private var loadFailed = false
    @State private var triedEspnFallback = false

    /// #13213 — returns true when a transparent crest's opaque pixels are dark overall
    /// (for example Utah Jazz's dark-navy note logo), so Dark Mode places it on a soft light disc.
    static func needsDarkSurfaceBacking(_ image: PlatformImage) -> Bool {
        let cgImage: CGImage?
        #if canImport(UIKit)
        cgImage = image.cgImage
        #elseif canImport(AppKit)
        cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil)
        #endif
        guard let cg = cgImage else { return false }

        let sampleSize = 16
        var pixels = [UInt8](repeating: 0, count: sampleSize * sampleSize * 4)
        guard let ctx = CGContext(
            data: &pixels,
            width: sampleSize,
            height: sampleSize,
            bitsPerComponent: 8,
            bytesPerRow: sampleSize * 4,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        ) else {
            return false
        }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: sampleSize, height: sampleSize))

        var luminances: [Double] = []
        luminances.reserveCapacity(sampleSize * sampleSize)
        for idx in stride(from: 0, to: pixels.count, by: 4) {
            let alpha = Double(pixels[idx + 3])
            guard alpha >= 32 else { continue }
            let r = min(255.0, Double(pixels[idx]) * 255.0 / alpha) / 255.0
            let g = min(255.0, Double(pixels[idx + 1]) * 255.0 / alpha) / 255.0
            let b = min(255.0, Double(pixels[idx + 2]) * 255.0 / alpha) / 255.0
            luminances.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
        }
        guard !luminances.isEmpty else { return false }
        luminances.sort()
        let avg = luminances.reduce(0, +) / Double(luminances.count)
        let p90 = luminances[min(luminances.count - 1, Int(Double(luminances.count) * 0.9))]
        return avg < 0.27 && p90 < 0.38
    }

    /// Resolve URL: primary url → flag (international) → ESPN fallback → nil.
    ///
    /// #2977: these rungs moved to `TeamAvatarLadder` unchanged, so the Discover
    /// hero and the guess card climb the same ones instead of each stopping at the
    /// first. This view is where the ladder came from; its behaviour is identical.
    private var resolvedURL: String? {
        teamAvatarURL(servedURL: url, teamName: teamName, sportKey: sportKey)
    }

    /// Guards `@State image` reuse when SwiftUI updates `resolvedURL` on a recycled cell (#14350).
    static func shouldDisplayLoadedImage(loadedURL: String?, currentURL: String?) -> Bool {
        guard let loadedURL, let currentURL else { return false }
        return loadedURL == currentURL
    }

    private var displayedImage: PlatformImage? {
        if let image, Self.shouldDisplayLoadedImage(loadedURL: loadedURL, currentURL: resolvedURL) {
            return image
        }
        if let primary = resolvedURL.flatMap(URL.init(string:)),
           let cached = ImageCache.shared.cachedImage(for: primary) {
            return cached
        }
        if url != nil,
           let espn = espnTeamLogoURL(for: teamName),
           let espnURL = URL(string: espn),
           let cachedFallback = ImageCache.shared.cachedImage(for: espnURL) {
            return cachedFallback
        }
        return nil
    }

    var body: some View {
        let activeImage = displayedImage
        let activeDarkBacking: Bool = {
            if image != nil { return needsDarkBacking }
            guard colorScheme == .dark, !isPhotograph, let activeImage else { return false }
            return Self.needsDarkSurfaceBacking(activeImage)
        }()
        Group {
            if let activeImage {
                if isPhotograph {
                    Image(platformImage: activeImage)
                        .resizable()
                        .aspectRatio(contentMode: .fill)
                        .frame(width: size, height: size)
                        .clipShape(RoundedRectangle(cornerRadius: size * 0.22, style: .continuous))
                } else if colorScheme == .dark && activeDarkBacking {
                    ZStack {
                        Circle()
                            .fill(Color.white.opacity(0.92))
                        Image(platformImage: activeImage)
                            .resizable()
                            .aspectRatio(contentMode: .fit)
                            .padding(size * 0.12)
                    }
                    .frame(width: size, height: size)
                } else {
                    Image(platformImage: activeImage)
                        .resizable()
                        .aspectRatio(contentMode: .fit)
                        .frame(width: size, height: size)
                }
            } else {
                initialsFallback
            }
        }
        .task(id: resolvedURL) {
            let currentURL = resolvedURL
            if loadedURL != currentURL {
                image = nil
                loadedURL = nil
                needsDarkBacking = false
                loadFailed = false
                triedEspnFallback = false
            }
            guard let urlStr = currentURL, let imageURL = URL(string: urlStr) else {
                loadFailed = true
                triedEspnFallback = true
                return
            }
            let loaded = await ImageCache.shared.image(for: imageURL)
            guard !Task.isCancelled else { return }
            if let loaded {
                needsDarkBacking = !isPhotograph && Self.needsDarkSurfaceBacking(loaded)
                loadedURL = urlStr
                image = loaded
            } else {
                // If primary URL failed, try ESPN fallback
                if !triedEspnFallback, url != nil, let espnURL = espnTeamLogoURL(for: teamName),
                   let espnImageURL = URL(string: espnURL),
                   let fallbackLoaded = await ImageCache.shared.image(for: espnImageURL) {
                    guard !Task.isCancelled else { return }
                    triedEspnFallback = true
                    needsDarkBacking = !isPhotograph && Self.needsDarkSurfaceBacking(fallbackLoaded)
                    loadedURL = urlStr
                    image = fallbackLoaded
                } else {
                    loadFailed = true
                    triedEspnFallback = true
                }
            }
        }
        // #13729: every caller prints the team's name beside this circle, so the crest and
        // its stand-in letters are decoration. Spoken, "PHI" was one more stop before the name.
        .accessibilityHidden(true)
    }

    /// The letters this circle falls back to when no logo, flag or portrait
    /// exists.
    ///
    /// #4720. This view drew `String(teamName.prefix(1))` — ONE character of the
    /// RAW name, never routed through `TeamShortName`. It was a fourth hand-rolled
    /// spelling of the shorten-a-name rule on this target, the class #3374 removed
    /// and `teamShortNameSingleSource.test.ts` exists to discover; it was not
    /// discovered because that guard looked for re-implementations of the LAST-WORD
    /// rule and this one is a first-character rule. The guard now looks for both.
    ///
    /// Measured over the COMPLETE population of distinct (away, home) name pairs on
    /// events in the last 45 days — 24,066 pairs, 14,025 distinct names, pulled in
    /// hash chunks past the 1,000-row cap and reconciled against its own `COUNT(*)`
    /// (2026-09-10) — one character is not a name:
    ///
    ///     both circles draw the SAME glyph   2,238 pairs (9.3%)  ->  67 (0.3%)
    ///     first glyph is not even a LETTER      42 names         ->  28
    ///     name opens with a club designator    716 names, 657 of which move off it
    ///
    /// "1. FC Heidenheim 1846" drew **`1`**, "FC Schalke 04" drew **`F`**, and the
    /// doubles pair "Behar / Romboli" drew **`B`** on the event hero — a page whose
    /// job is to tell two competitors apart (#3430's complaint, one component over).
    /// They now draw `HEI`, `SCH` and `BEH`.
    ///
    /// WHY THE OPPONENT IS AN ARGUMENT. `abbreviation` alone judges one name in
    /// isolation, and #3430's whole finding is that the failure is collision INSIDE
    /// one matchup: on the same population the solo rule leaves 120 colliding pairs
    /// and, worse, BREAKS 75 that discriminate today — "Clemson Tigers v LSU Tigers"
    /// draws `C`/`L` now and would draw `TIG`/`TIG`. Handing in the other side routes
    /// through `abbreviationPair`, whose growth repairs exactly that: 120 -> 67
    /// collisions and 75 -> 31 broken. The 31 that remain are esports sides whose
    /// distinctive token is the word "Esports" ("DMG Esports" v "Volda E-Sport" ->
    /// `ESP`/`ESP`); that is a pre-existing weakness of `abbreviationPair` which the
    /// Discover card already draws today, so this view adopting the same rule makes
    /// the app agree with itself rather than introducing it. Filed as #4756.
    ///
    /// Static, and not a `private var` on the view, so the suite can run the
    /// PRODUCTION path rather than a paraphrase of it — `@testable import` does not
    /// reach `private`, and a rule restated in a test is the second copy this file
    /// was just cured of.
    /// #4624 — `sportKey` is the view's own property, passed on rather than
    /// added: it has been here since the ESPN logo fallback, and the badge is
    /// the one thing on this circle that needed to know whether the competitor
    /// is a person. A caller that does not supply it draws exactly the badge it
    /// draws today.
    ///
    /// #10714 — this circle is a reader-facing tile, so a badge that spells a
    /// result word ("Chak Lam Coleman Wong" `WON`, beside the real WON chip on the
    /// finished hero) is re-lettered (`CW`). `abbreviation` itself is untouched.
    static func badge(
        teamName: String,
        opponentName: String?,
        sportKey: String? = nil,
        servedAbbreviation: String? = nil,
        opponentAbbreviation: String? = nil
    ) -> String {
        let badge: String
        if let opponentName, !opponentName.isEmpty, opponentName != teamName {
            badge = TeamShortName.abbreviationPair(
                away: teamName,
                home: opponentName,
                awayServed: servedAbbreviation,
                homeServed: opponentAbbreviation,
                sportKey: sportKey
            ).away
        } else if let served = servedAbbreviation?.trimmingCharacters(in: .whitespacesAndNewlines), !served.isEmpty {
            badge = served
        } else {
            badge = TeamShortName.abbreviation(teamName, sportKey: sportKey)
        }
        return TeamShortName.refusingResultWord(badge, name: teamName, sportKey: sportKey)
    }

    /// Resolves a crisp high-contrast circular backdrop (`#FFFFFF` vs `#000000`)
    /// so `color` initials letters always achieve >= 4.5:1 WCAG contrast in Light and Dark.
    static func initialsBackdropFill(for color: Color, isDarkAppearance: Bool) -> Color {
        var r: CGFloat = 0.5
        var g: CGFloat = 0.5
        var b: CGFloat = 0.5
        var a: CGFloat = 1.0
        #if os(watchOS)
        UIColor(color).getRed(&r, green: &g, blue: &b, alpha: &a)
        #elseif canImport(UIKit)
        let traits = UITraitCollection(userInterfaceStyle: isDarkAppearance ? .dark : .light)
        UIColor(color).resolvedColor(with: traits).getRed(&r, green: &g, blue: &b, alpha: &a)
        #elseif canImport(AppKit)
        let appearance = NSAppearance(named: isDarkAppearance ? .darkAqua : .aqua)
        var resolved: NSColor?
        if let appearance {
            appearance.performAsCurrentDrawingAppearance {
                resolved = NSColor(color).usingColorSpace(.sRGB)
            }
        }
        let srgb = resolved ?? NSColor(color).usingColorSpace(.sRGB)
        srgb?.getRed(&r, green: &g, blue: &b, alpha: &a)
        #endif
        func linear(_ c: CGFloat) -> Double {
            let v = max(0, min(1, Double(c)))
            return v <= 0.03928 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4)
        }
        let lum = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
        let lightContrast = 1.05 / (lum + 0.05)
        let darkContrast = (lum + 0.05) / 0.05
        return lightContrast >= darkContrast
            ? Color(red: 1.0, green: 1.0, blue: 1.0)
            : Color(red: 0.0, green: 0.0, blue: 0.0)
    }

    private var initialsFallback: some View {
        ZStack {
            Circle()
                .fill(Self.initialsBackdropFill(for: color, isDarkAppearance: colorScheme == .dark))
            Circle()
                .strokeBorder(color.opacity(0.28), lineWidth: 1)
            // Three glyphs where one used to sit, at every size this view is drawn
            // (18 on a leaderboard row, 80 on the iPad hero), plus four-letter
            // served college codes (`DUKE`, `GONZ`, `MISS`) under Ruling 194-A.
            Text(Self.badge(
                teamName: teamName,
                opponentName: opponentName,
                sportKey: sportKey,
                servedAbbreviation: abbreviation,
                opponentAbbreviation: opponentAbbreviation
            ))
                .font(.system(size: size * 0.38, weight: .bold))
                .lineLimit(1)
                .minimumScaleFactor(0.40)
                .frame(width: size * 0.84)
                .foregroundStyle(color)
        }
        .frame(width: size, height: size)
    }
}

// MARK: - ESPN Team Logo Lookup

/// Known ESPN team IDs for major North American teams (#4911 / #12730).
/// Every value must be ESPN's own team ID for that sport (never an NHL-API or MLB-API ID).
let espnTeamIDs: [String: (id: String, sport: String)] = [
    // NBA
    "atlanta hawks": ("1", "nba"),
    "boston celtics": ("2", "nba"),
    "brooklyn nets": ("17", "nba"),
    "charlotte hornets": ("30", "nba"),
    "chicago bulls": ("4", "nba"),
    "cleveland cavaliers": ("5", "nba"),
    "dallas mavericks": ("6", "nba"),
    "denver nuggets": ("7", "nba"),
    "detroit pistons": ("8", "nba"),
    "golden state warriors": ("9", "nba"),
    "houston rockets": ("10", "nba"),
    "indiana pacers": ("11", "nba"),
    "la clippers": ("12", "nba"),
    "los angeles clippers": ("12", "nba"),
    "los angeles lakers": ("13", "nba"),
    "memphis grizzlies": ("29", "nba"),
    "miami heat": ("14", "nba"),
    "milwaukee bucks": ("15", "nba"),
    "minnesota timberwolves": ("16", "nba"),
    "new orleans pelicans": ("3", "nba"),
    "new york knicks": ("18", "nba"),
    "oklahoma city thunder": ("25", "nba"),
    "orlando magic": ("19", "nba"),
    "philadelphia 76ers": ("20", "nba"),
    "phoenix suns": ("21", "nba"),
    "portland trail blazers": ("22", "nba"),
    "sacramento kings": ("23", "nba"),
    "san antonio spurs": ("24", "nba"),
    "toronto raptors": ("28", "nba"),
    "utah jazz": ("26", "nba"),
    "washington wizards": ("27", "nba"),
    // NFL
    "arizona cardinals": ("22", "nfl"),
    "atlanta falcons": ("1", "nfl"),
    "baltimore ravens": ("33", "nfl"),
    "buffalo bills": ("2", "nfl"),
    "carolina panthers": ("29", "nfl"),
    "chicago bears": ("3", "nfl"),
    "cincinnati bengals": ("4", "nfl"),
    "cleveland browns": ("5", "nfl"),
    "dallas cowboys": ("6", "nfl"),
    "denver broncos": ("7", "nfl"),
    "detroit lions": ("8", "nfl"),
    "green bay packers": ("9", "nfl"),
    "houston texans": ("34", "nfl"),
    "indianapolis colts": ("11", "nfl"),
    "jacksonville jaguars": ("30", "nfl"),
    "kansas city chiefs": ("12", "nfl"),
    "las vegas raiders": ("13", "nfl"),
    "los angeles chargers": ("24", "nfl"),
    "los angeles rams": ("14", "nfl"),
    "miami dolphins": ("15", "nfl"),
    "minnesota vikings": ("16", "nfl"),
    "new england patriots": ("17", "nfl"),
    "new orleans saints": ("18", "nfl"),
    "new york giants": ("19", "nfl"),
    "new york jets": ("20", "nfl"),
    "philadelphia eagles": ("21", "nfl"),
    "pittsburgh steelers": ("23", "nfl"),
    "san francisco 49ers": ("25", "nfl"),
    "seattle seahawks": ("26", "nfl"),
    "tampa bay buccaneers": ("27", "nfl"),
    "tennessee titans": ("10", "nfl"),
    "washington commanders": ("28", "nfl"),
    // MLB
    "arizona diamondbacks": ("29", "mlb"),
    "atlanta braves": ("15", "mlb"),
    // The A's dropped the city. `teams.name` now serves "Athletics", which matched
    // nothing, so both the Sports row and the Discover hero drew a letter "A" for
    // a club ESPN still publishes at the same id. Both keys are kept for rows that
    // still carry the relocation-era spelling.
    "athletics": ("11", "mlb"),
    "baltimore orioles": ("1", "mlb"),
    "boston red sox": ("2", "mlb"),
    "chicago cubs": ("16", "mlb"),
    "chicago white sox": ("4", "mlb"),
    "cincinnati reds": ("17", "mlb"),
    "cleveland guardians": ("5", "mlb"),
    "colorado rockies": ("27", "mlb"),
    "detroit tigers": ("6", "mlb"),
    "houston astros": ("18", "mlb"),
    "kansas city royals": ("7", "mlb"),
    "los angeles angels": ("3", "mlb"),
    "los angeles dodgers": ("19", "mlb"),
    "miami marlins": ("28", "mlb"),
    "milwaukee brewers": ("8", "mlb"),
    "minnesota twins": ("9", "mlb"),
    "new york mets": ("21", "mlb"),
    "new york yankees": ("10", "mlb"),
    "oakland athletics": ("11", "mlb"),
    "philadelphia phillies": ("22", "mlb"),
    "pittsburgh pirates": ("23", "mlb"),
    "san diego padres": ("25", "mlb"),
    "san francisco giants": ("26", "mlb"),
    "seattle mariners": ("12", "mlb"),
    "st. louis cardinals": ("24", "mlb"),
    "tampa bay rays": ("30", "mlb"),
    "texas rangers": ("13", "mlb"),
    "toronto blue jays": ("14", "mlb"),
    "washington nationals": ("20", "mlb"),
    // NHL (#12730 — authoritative ESPN NHL IDs, replacing NHL-API IDs that collided or drew wrong clubs)
    "anaheim ducks": ("25", "nhl"),
    "boston bruins": ("1", "nhl"),
    "buffalo sabres": ("2", "nhl"),
    "calgary flames": ("3", "nhl"),
    "carolina hurricanes": ("7", "nhl"),
    "chicago blackhawks": ("4", "nhl"),
    "colorado avalanche": ("17", "nhl"),
    "columbus blue jackets": ("29", "nhl"),
    "dallas stars": ("9", "nhl"),
    "detroit red wings": ("5", "nhl"),
    "edmonton oilers": ("6", "nhl"),
    "florida panthers": ("26", "nhl"),
    "los angeles kings": ("8", "nhl"),
    "minnesota wild": ("30", "nhl"),
    "montreal canadiens": ("10", "nhl"),
    "nashville predators": ("27", "nhl"),
    "new jersey devils": ("11", "nhl"),
    "new york islanders": ("12", "nhl"),
    "new york rangers": ("13", "nhl"),
    "ottawa senators": ("14", "nhl"),
    "philadelphia flyers": ("15", "nhl"),
    "pittsburgh penguins": ("16", "nhl"),
    "san jose sharks": ("18", "nhl"),
    // ESPN CDN hosts expansion Kraken and Utah crests under abbreviation slugs (`sea.png`, `utah.png`),
    // while numeric `124292.png` / `129764.png` return 404.
    "seattle kraken": ("sea", "nhl"),
    "st. louis blues": ("19", "nhl"),
    "tampa bay lightning": ("20", "nhl"),
    "toronto maple leafs": ("21", "nhl"),
    "utah hockey club": ("utah", "nhl"),
    "utah mammoth": ("utah", "nhl"),
    "vancouver canucks": ("22", "nhl"),
    "vegas golden knights": ("37", "nhl"),
    "washington capitals": ("23", "nhl"),
    "winnipeg jets": ("28", "nhl"),
]

func normalizeEspnTeamLookupKey(_ teamName: String) -> String {
    teamName
        .folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "en_US_POSIX"))
        .lowercased()
        .trimmingCharacters(in: .whitespacesAndNewlines)
}

/// Returns ESPN team logo URL for a given team name, or nil if not found.
func espnTeamLogoURL(for teamName: String) -> String? {
    let key = normalizeEspnTeamLookupKey(teamName)
    guard let entry = espnTeamIDs[key] else { return nil }
    return "https://a.espncdn.com/combiner/i?img=/i/teamlogos/\(entry.sport)/500/\(entry.id).png&w=120&h=120&transparent=true"
}
