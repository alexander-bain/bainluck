import SwiftUI

/// A hub entry among ordinary Discover cards, using the same supplied name,
/// counts and canonical route as Browse. The feed owns relevance and placement.
struct DiscoverCollectionCard: View {
    let entry: ContainerDiscoveryEntry
    @Binding var navigationPath: NavigationPath
    var onOpen: (() -> Void)? = nil

    @Environment(\.discoverCardLikeAction420D) private var likeAction
    @Environment(\.discoverSwipeTapGuard13668) private var tapGuard

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("COLLECTION")
                        .font(.caption2.weight(.bold))
                        .tracking(0.8)
                        .foregroundStyle(DS.textSecondary)
                    Text(entry.collection.name)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textMuted)
                    .accessibilityHidden(true)
            }
            if let edition = DiscoverCollectionFeed.editionLabel(for: entry) {
                Text(edition)
                    .font(.caption)
                    .foregroundStyle(DS.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(entry.subtitle)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if let likeAction {
                DiscoverCardActionBar420D(actions: likeAction, topDivider: true, horizontalPadding: 0, verticalPadding: 4)
                    .padding(.top, 4)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(DS.border, lineWidth: 0.5))
        .contentShape(Rectangle())
        // As with group rows, a tap gesture lets a swipe finish as feedback
        // rather than navigating on touch-up through a NavigationLink.
        .onTapGesture {
            guard tapGuard?.allowsTap() != false else { return }
            onOpen?()
            navigationPath.append(entry.route)
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityIdentifier("discover-collection-\(entry.id)")
    }
}
