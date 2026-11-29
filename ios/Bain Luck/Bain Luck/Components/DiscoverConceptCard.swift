import SwiftUI

/// Native Discover card for an event-concept marquee hub — Tour de France, FIFA
/// World Cup, a UFC fight card, an awards ceremony.
///
/// #1882: this card is NO LONGER probability-free. Its header used to say
/// "concept cards are hubs, not single markets, so this card is probability-free"
/// — a true statement about the payload that read as a statement about the
/// product, and the two are different claims. The hub really does have no single
/// market; it does have a FAVOURITE, and the feed simply never asked the envelope
/// for one. The card now leads with the marquee name plus either the graded
/// champion (post-settlement) or the favourite's probability — the same
/// treatment the tournament card gives `golfers[0]`.
///
/// L2-179: before this card existed, the native decode path silently discarded
/// every `concept`-type feed item, which is why the marquee never appeared on
/// device. See FeedModels.swift `FeedItem.init(from:)`.
struct NativeConceptDiscoverCard: View {
    let data: FeedConceptData
    let headline: String?
    let feedContext: String?
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.discoverCardLikeAction420D) private var likeAction

    init(
        data: FeedConceptData,
        headline: String?,
        feedContext: String?,
        navigationPath: Binding<NavigationPath>,
        onOpen: (() -> Void)? = nil
    ) {
        self.data = data
        self.headline = headline
        self.feedContext = feedContext
        self._navigationPath = navigationPath
        self.onOpen = onOpen
    }

    private var isAX: Bool { dynamicTypeSize.isAccessibilitySize }

    private var gradient: (Color, Color) {
        sportCategoryGradients[data.domain?.lowercased() ?? ""] ?? sportDefaultGradient
    }

    /// True only in the post-settlement WHAT-HIT window — the result is the story
    /// (settled-means-settled grammar). Wins over any live framing.
    private var whatHit: Bool { data.marqueeWhathit == true }
    private var isLive: Bool { !whatHit && data.status == "live" }
    private var winner: String? {
        guard let w = data.winner?.trimmingCharacters(in: .whitespacesAndNewlines), !w.isEmpty else { return nil }
        return w
    }
    private var resultSummary: String? {
        guard let s = data.resultSummary?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty else { return nil }
        return s
    }
    private var isMarquee: Bool { data.isMajor == true || data.isMarquee == true }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ZStack(alignment: .topLeading) {
                LinearGradient(
                    colors: [gradient.0, gradient.1],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )

                VStack(alignment: .leading, spacing: 8) {
                    // Badge row: FINAL / LIVE / Marquee + domain label.
                    if isAX {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(data.sportChip)
                                .font(.caption2.bold())
                                .foregroundStyle(.white.opacity(0.7))
                                .fixedSize(horizontal: false, vertical: true)

                            if whatHit {
                                badge("🏁 FINAL", background: .white.opacity(0.2))
                            } else if isLive {
                                HStack(spacing: 4) {
                                    Circle()
                                        .fill(Color.red)
                                        .frame(width: 6, height: 6)
                                    Text("LIVE")
                                        .font(.caption2.bold())
                                }
                                .foregroundStyle(.white)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(.white.opacity(0.18))
                                .clipShape(RoundedRectangle(cornerRadius: 4))
                            }

                            if isMarquee {
                                badge("MARQUEE", background: .white.opacity(0.15))
                            }

                            if let shown = conceptCountdownHeadline(headline, startDate: data.startDate, now: Date()),
                               !shown.isEmpty, !isLive, !whatHit {
                                badge(shown, background: .white.opacity(0.15))
                            }
                        }
                    } else {
                        HStack(spacing: 6) {
                            if whatHit {
                                badge("🏁 FINAL", background: .white.opacity(0.2))
                            } else if isLive {
                                HStack(spacing: 4) {
                                    Circle()
                                        .fill(Color.red)
                                        .frame(width: 6, height: 6)
                                    Text("LIVE")
                                        .font(.caption2.bold())
                                }
                                .foregroundStyle(.white)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(.white.opacity(0.18))
                                .clipShape(RoundedRectangle(cornerRadius: 4))
                            }

                            if isMarquee {
                                badge("MARQUEE", background: .white.opacity(0.15))
                            }

                            // The countdown/live headline is suppressed once settled —
                            // the result carries the card instead.
                            // #10161: the day word is re-counted on the reader's
                            // calendar — see `conceptCountdownHeadline`.
                            if let shown = conceptCountdownHeadline(headline, startDate: data.startDate, now: Date()),
                               !shown.isEmpty, !isLive, !whatHit {
                                badge(shown, background: .white.opacity(0.15))
                            }

                            Spacer(minLength: 0)

                            // #5603: the SPORT, not the adapter key. `data.domain` is
                            // "ufc" on every card this adapter emits — a slap-fighting
                            // card wore a UFC chip. The rule (and its fallback for
                            // payloads served before the server half) is
                            // `FeedConceptData.sportChip`.
                            Text(data.sportChip)
                                .font(.caption2.bold())
                                .foregroundStyle(.white.opacity(0.7))
                                .lineLimit(1)
                        }
                    }

                    Text(properTitleCase(data.name))
                        .font(.headline.bold())
                        .foregroundStyle(.white)
                        .lineLimit(isAX ? nil : 2)
                        .fixedSize(horizontal: false, vertical: true)

                    if whatHit {
                        // Result-first: champion + "WON" chip where present, else an
                        // honest settled line. Never fabricated.
                        if let winner {
                            if isAX {
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(winner)
                                        .font(.subheadline.bold())
                                        .foregroundStyle(.white)
                                        .fixedSize(horizontal: false, vertical: true)
                                    Text("WON")
                                        .font(.caption2.bold())
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(.white.opacity(0.22))
                                        .clipShape(RoundedRectangle(cornerRadius: 4))
                                    if let resultSummary {
                                        Text(resultSummary)
                                            .font(.caption)
                                            .foregroundStyle(.white.opacity(0.75))
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                            } else {
                                HStack(spacing: 6) {
                                    Text(winner)
                                        .font(.subheadline.bold())
                                        .foregroundStyle(.white)
                                        .lineLimit(1)
                                    Text("WON")
                                        .font(.caption2.bold())
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(.white.opacity(0.22))
                                        .clipShape(RoundedRectangle(cornerRadius: 4))
                                    if let resultSummary {
                                        Text(resultSummary)
                                            .font(.caption)
                                            .foregroundStyle(.white.opacity(0.75))
                                            .lineLimit(1)
                                    }
                                }
                            }
                        } else {
                            Text(resultSummary ?? "Final result — see the recap")
                                .font(.caption)
                                .foregroundStyle(.white.opacity(0.8))
                                .lineLimit(isAX ? nil : 2)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    } else if let leader = data.leader {
                        // #1882: the favourite. Rendered ONLY when not settled —
                        // `whatHit` takes the branch above, so a result can never
                        // be displaced by a stale probability even if a future
                        // payload carried both.
                        if isAX {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(leader.name)
                                    .font(.subheadline.bold())
                                    .foregroundStyle(.white)
                                    .fixedSize(horizontal: false, vertical: true)
                                HStack(spacing: 8) {
                                    Text(probabilityLabel(leader.probability))
                                        .font(.caption.bold())
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(.white.opacity(0.22))
                                        .clipShape(RoundedRectangle(cornerRadius: 4))
                                        .fixedSize()
                                    if let movement = movementLabel(leader.movement24h) {
                                        Text(movement)
                                            .font(.caption2.bold())
                                            .foregroundStyle(.white.opacity(0.85))
                                            .fixedSize()
                                    }
                                }
                                if let qualifier = Self.fieldSizeLabel(leader.fieldSize) {
                                    Text(qualifier)
                                        .font(.caption2)
                                        .foregroundStyle(.white.opacity(0.7))
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        } else {
                            HStack(spacing: 6) {
                                Text(leader.name)
                                    .font(.subheadline.bold())
                                    .foregroundStyle(.white)
                                    .lineLimit(1)
                                Text(probabilityLabel(leader.probability))
                                    .font(.caption.bold())
                                    .foregroundStyle(.white)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(.white.opacity(0.22))
                                    .clipShape(RoundedRectangle(cornerRadius: 4))
                                if let movement = movementLabel(leader.movement24h) {
                                    Text(movement)
                                        .font(.caption2.bold())
                                        .foregroundStyle(.white.opacity(0.85))
                                        .lineLimit(1)
                                }
                                Spacer(minLength: 0)
                                if let qualifier = Self.fieldSizeLabel(leader.fieldSize) {
                                    Text(qualifier)
                                        .font(.caption2)
                                        .foregroundStyle(.white.opacity(0.7))
                                }
                            }
                        }
                    }
                }
                .padding(14)
            }

            if let context = feedContext, !context.isEmpty, !whatHit {
                Text(context)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .lineLimit(isAX ? nil : 2)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.systemBackground)
            }

            if let likeAction {
                DiscoverCardActionBar420D(actions: likeAction, surfaceColor: Color.systemBackground)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .shadow(color: .black.opacity(0.08), radius: 8, y: 4)
        .contentShape(Rectangle())
        .onTapGesture { navigate() }
    }

    /// Whole-percent, matching the product's probability-first voice ("60% vs
    /// 40%", never a price). Clamped because an independent-binary field can sum
    /// past 100% (gotcha #23) and a card must not print 104%.
    private func probabilityLabel(_ probability: Double) -> String {
        FeedProbabilityScale.percentLabel(fromFraction: probability)
    }

    /// The favourite's field-size qualifier, or `nil` when there is no field
    /// worth naming.
    ///
    /// A 52% favourite in a two-way fight and a 52% favourite in a 20-car field
    /// are different facts, which is why the qualifier exists at all. It used to
    /// render as a bare `of 30` sitting immediately after the probability chip,
    /// so the card read aloud as "Tadej Pogacar seventy-five percent OF THIRTY"
    /// — arithmetic performed on the percentage, not the size of the field
    /// (#4031). Web named the noun in #3989; this is the native half.
    ///
    /// `static`, not `private`, and deliberately so: the two helpers below are
    /// `private func`s on a `View`, which `@testable import` cannot reach, so
    /// every test written against them has had to paraphrase the rule instead of
    /// executing it. This one is callable, so `ConceptFieldQualifierTests`
    /// exercises the real string and the real `> 2` boundary.
    ///
    /// The `> 2` floor is the point: a two-sided fight (every UFC bout the feed
    /// serves carries `field_size: 2`) has no field to name, and "field of 2"
    /// would be noise on a card that already prints both names.
    static func fieldSizeLabel(_ fieldSize: Int?) -> String? {
        guard let fieldSize, fieldSize > 2 else { return nil }
        return "field of \(fieldSize)"
    }

    /// 24h movement in percentage POINTS, shown only when it is worth a glance.
    /// Sub-point noise is suppressed rather than rounded to "+0", which reads as
    /// a measured non-move rather than as an absence.
    private func movementLabel(_ movement: Double?) -> String? {
        guard let points = FeedProbabilityScale.movementPoints(fromFraction: movement) else { return nil }
        let rounded = Int(points.rounded())
        return rounded > 0 ? "▲\(rounded)" : "▼\(abs(rounded))"
    }

    @ViewBuilder
    private func badge(_ text: String, background: Color) -> some View {
        Text(text)
            .font(.caption2.bold())
            .foregroundStyle(.white)
            .fixedSize(horizontal: false, vertical: isAX)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(background)
            .clipShape(RoundedRectangle(cornerRadius: 4))
    }

    private func navigate() {
        onOpen?()
        // #6667: a fight card opens THAT card (`/api/event/{key}`, the web
        // page's own endpoint). Every other concept domain still lands on the
        // closest existing surface — the sport category — exactly as before.
        // The rule lives in `ConceptCardRouting` so a test can execute it.
        guard let route = ConceptCardRouting.destination(
            key: data.key, name: data.name, domain: data.domain
        ) else { return }
        navigationPath.append(route)
    }
}

/// The concept card's countdown pill, counted on the READER's calendar (#10161).
///
/// The server words `headline` ("Today" / "Tomorrow" / "This week") from UTC
/// dates, so from 5 PM Pacific a fight card said "Today" for a bout that is
/// tomorrow for the reader — Fahmi–El Sisy, `start_date` 2026-10-02T15:00Z,
/// read "Today" at 04:05Z while its own game card said "Tomorrow 8:00 AM".
///
/// Only those three words are re-counted, from `start_date` (the same instant
/// the server counted from) with the server's thresholds: ≤0 days Today, 1
/// Tomorrow, ≤7 This week, else no pill. Anything else — "Live", nil, a start
/// that is missing or does not parse — is shown exactly as served. Mirrors
/// web's `conceptCountdownHeadline` (`frontend/lib/eventConceptDisplay.ts`).
///
/// `now` and `calendar` are parameters so a test pins the reader's day and
/// zone instead of reading the clock (gotcha #44).
nonisolated func conceptCountdownHeadline(
    _ served: String?,
    startDate: String?,
    now: Date,
    calendar: Calendar = .current
) -> String? {
    guard let served, ["Today", "Tomorrow", "This week"].contains(served),
          let start = parseFlexibleDate(startDate)
    else { return served }
    let days = calendar.dateComponents(
        [.day],
        from: calendar.startOfDay(for: now),
        to: calendar.startOfDay(for: start)
    ).day ?? 0
    if days <= 0 { return "Today" }
    if days == 1 { return "Tomorrow" }
    if days <= 7 { return "This week" }
    return nil
}
