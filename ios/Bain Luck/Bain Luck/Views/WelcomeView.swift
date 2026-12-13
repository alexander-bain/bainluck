import SwiftUI

struct WelcomeView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var accessibilityReduceMotion
    @State private var currentPage = 0

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { proxy in
                TabView(selection: $currentPage) {
                    onboardingScrollPage(minHeight: proxy.size.height) {
                        welcomePage
                    }
                    .tag(0)

                    onboardingScrollPage(minHeight: proxy.size.height) {
                        accuracyPage
                    }
                    .tag(1)

                    onboardingScrollPage(minHeight: proxy.size.height) {
                        discoverPage
                    }
                    .tag(2)

                    onboardingScrollPage(minHeight: proxy.size.height) {
                        signInPage
                    }
                    .tag(3)
                }
                #if os(iOS)
                .tabViewStyle(.page(indexDisplayMode: .never))
                #endif
            }

            pageIndicator
                .padding(.vertical, 12)

            Button {
                if currentPage < 3 {
                    ReduceMotionSupport.withMotion(reduceMotion: accessibilityReduceMotion) { currentPage += 1 }
                } else {
                    dismiss()
                }
            } label: {
                Text(currentPage < 3 ? "Continue" : "Start Exploring")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .background(Color.orange)
                    .foregroundStyle(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 14))
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 24)
            .padding(.bottom, 24)

            if currentPage < 3 {
                Button("Skip") { dismiss() }
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .padding(.bottom, 16)
            }
        }
        .background(.background)
        .onAppear {
            AnalyticsService.trackScreen(name: "welcome", type: "onboarding")
        }
    }

    private var pageIndicator: some View {
        let labels = ["Page one of four", "Page two of four", "Page three of four", "Page four of four"]
        let spoken = (0..<labels.count).contains(currentPage) ? labels[currentPage] : "Onboarding page"
        return HStack(spacing: 8) {
            ForEach(0..<4, id: \.self) { index in
                Circle()
                    .fill(index == currentPage ? Color.primary : Color.secondary.opacity(0.35))
                    .frame(width: 8, height: 8)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(Color.secondary.opacity(0.12), in: Capsule())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spoken)
        .accessibilityIdentifier("welcome-page-indicator")
    }

    private func onboardingScrollPage<Content: View>(
        minHeight: CGFloat,
        @ViewBuilder content: () -> Content
    ) -> some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(spacing: 24) {
                Spacer(minLength: 16)
                content()
                Spacer(minLength: 16)
            }
            .padding(.horizontal)
            .frame(maxWidth: .infinity, minHeight: max(0, minHeight))
        }
    }

    private var welcomePage: some View {
        VStack(spacing: 24) {
            BainLuckMarkView(size: 64)

            Text("What the world\nthinks will happen")
                .font(.largeTitle.weight(.black))
                .multilineTextAlignment(.center)

            Text("See what the world thinks will happen — powered by prediction market data, across sports, politics, economics, and more.")
                .font(.body)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)

            HStack(spacing: 32) {
                VStack(spacing: 4) {
                    Text("60%")
                        .font(.system(size: 36, weight: .black).monospacedDigit())
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                    Text("Celtics")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Text("vs")
                    .font(.subheadline)
                    .foregroundStyle(.tertiary)
                VStack(spacing: 4) {
                    Text("40%")
                        .font(.system(size: 36, weight: .black).monospacedDigit())
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                    Text("76ers")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(20)
            .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))

            Text("Not \"-150 / +130\" — just probabilities.")
                .font(.caption)
                .foregroundStyle(.tertiary)
        }
    }

    private var accuracyPage: some View {
        VStack(spacing: 24) {
            Image(systemName: "target")
                .font(.system(size: 48))
                .foregroundStyle(.orange)

            Text("Surprisingly\naccurate")
                .font(.largeTitle.weight(.black))
                .multilineTextAlignment(.center)

            Text("Prediction markets are among the most accurate forecasting tools ever measured.")
                .font(.body)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)

            VStack(spacing: 12) {
                statRow(predicted: "80%", actual: "~80%", label: "events happen")
                statRow(predicted: "20%", actual: "~20%", label: "events happen")
                statRow(predicted: "50%", actual: "~50%", label: "events happen")
            }
            .padding(20)
            .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
        }
    }

    private var discoverPage: some View {
        VStack(spacing: 24) {
            Image(systemName: "hand.draw.fill")
                .font(.system(size: 48))
                .foregroundStyle(.orange)

            Text("Swipe through\nDiscover")
                .font(.largeTitle.weight(.black))
                .multilineTextAlignment(.center)

            Text("Each card is a live prediction. Swipe to tune your feed, tap to explore the full market.")
                .font(.body)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)

            VStack(spacing: 16) {
                HStack(spacing: 12) {
                    Image(systemName: "arrow.left")
                        .font(.title3.weight(.bold))
                        .foregroundStyle(.red)
                        .frame(width: 40)
                    Text("Swipe left for less like this")
                        .font(.subheadline)
                    Spacer()
                }

                HStack(spacing: 12) {
                    Image(systemName: "arrow.right")
                        .font(.title3.weight(.bold))
                        .foregroundStyle(.green)
                        .frame(width: 40)
                    Text("Swipe right for more like this")
                        .font(.subheadline)
                    Spacer()
                }

                HStack(spacing: 12) {
                    Image(systemName: "hand.tap.fill")
                        .font(.title3.weight(.bold))
                        .foregroundStyle(.blue)
                        .frame(width: 40)
                    Text("Tap to see the full detail page")
                        .font(.subheadline)
                    Spacer()
                }

                HStack(spacing: 12) {
                    Image(systemName: "arrow.up.arrow.down")
                        .font(.title3.weight(.bold))
                        .foregroundStyle(.orange)
                        .frame(width: 40)
                    Text("Play Higher/Lower to test your instincts")
                        .font(.subheadline)
                    Spacer()
                }
            }
            .padding(20)
            .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
        }
    }

    private var signInPage: some View {
        VStack(spacing: 24) {
            Image(systemName: "person.crop.circle.badge.checkmark")
                .font(.system(size: 48))
                .foregroundStyle(.orange)

            Text("Sign in to\nsave your streak")
                .font(.largeTitle.weight(.black))
                .multilineTextAlignment(.center)

            Text("Your predictions and streaks sync across devices when you sign in. Totally optional — browse freely without an account.")
                .font(.body)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)

            VStack(spacing: 12) {
                HStack(spacing: 12) {
                    Image(systemName: "flame.fill")
                        .foregroundStyle(.orange)
                        .frame(width: 24)
                    Text("Track your prediction streak")
                        .font(.subheadline)
                    Spacer()
                }
                HStack(spacing: 12) {
                    Image(systemName: "bookmark.fill")
                        .foregroundStyle(.orange)
                        .frame(width: 24)
                    Text("Follow teams and topics")
                        .font(.subheadline)
                    Spacer()
                }
                HStack(spacing: 12) {
                    Image(systemName: "tv.fill")
                        .foregroundStyle(.orange)
                        .frame(width: 24)
                    Text("Use event pages as a second screen during games")
                        .font(.subheadline)
                    Spacer()
                }
            }
            .padding(20)
            .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
        }
    }

    private func statRow(predicted: String, actual: String, label: String) -> some View {
        HStack(spacing: 8) {
            Text("Predicted")
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(width: 60, alignment: .trailing)
            Text(predicted)
                .font(.headline.weight(.black).monospacedDigit())
                .lineLimit(1)
                .minimumScaleFactor(0.75)
                .frame(width: 54, alignment: .trailing)
            Image(systemName: "arrow.right")
                .font(.caption)
                .foregroundStyle(.tertiary)
            Text(actual)
                .font(.headline.weight(.black).monospacedDigit())
                .foregroundStyle(.orange)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
                .frame(width: 62, alignment: .leading)
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
            Spacer()
        }
    }
}
