import SwiftUI

struct CloverCompanionView: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let clover: TasteArenaCloverState
    let wallet: TasteArenaWalletState?
    let xpPulse: Int?
    let walletPulseCents: Int?
    let stageUp: Bool

    private var stageColor: Color {
        switch clover.stage {
        case 5: return DS.amber
        case 4: return DS.purple
        case 3: return DS.emerald
        default: return DS.kalshiGreen
        }
    }

    private var moodBadgeText: String {
        switch clover.mood {
        case "delighted": return "SPOT ON"
        case "roasted": return "PLOT TWIST"
        case "streak": return "ON A ROLL"
        default: return "WATCHING"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                cloverMark
                    .frame(width: 56, height: 56)
                    .overlay(alignment: .topTrailing) {
                        if stageUp {
                            Text("LV UP")
                                .font(.system(size: 8, weight: .bold))
                                .padding(.horizontal, 5)
                                .padding(.vertical, 2)
                                .background(DS.amber, in: Capsule())
                                .foregroundStyle(DS.textPrimary)
                        }
                    }

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text(clover.stageName)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.textPrimary)
                        Text("STAGE \(clover.stage)/5")
                            .font(.system(size: 10, weight: .semibold, design: .monospaced))
                            .monospacedDigit()
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 5))
                            .foregroundStyle(DS.textSecondaryReadable)
                        Text(moodBadgeText)
                            .font(.system(size: 9, weight: .semibold))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(stageColor.opacity(0.14), in: Capsule())
                            .foregroundStyle(stageColor)
                    }

                    HStack(spacing: 8) {
                        if clover.streak > 0 {
                            Text("\(clover.streak) streak")
                                .font(.caption2.weight(.semibold))
                                .monospacedDigit()
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(DS.emerald.opacity(0.14), in: Capsule())
                                .foregroundStyle(DS.emeraldDark)
                        }
                        if let xpPulse {
                            Text("+\(xpPulse) XP")
                                .font(.caption2.weight(.bold))
                                .monospacedDigit()
                                .foregroundStyle(DS.kalshiGreen)
                        }
                        if let wallet, wallet.rateCents > 0 || wallet.unpaidBalanceCents > 0 {
                            Spacer(minLength: 0)
                            HStack(spacing: 4) {
                                Text(TasteArenaFormatting.usd(wallet.unpaidBalanceCents))
                                    .font(.caption.weight(.bold))
                                    .monospacedDigit()
                                    .foregroundStyle(DS.textPrimary)
                                if let pulse = walletPulseCents, pulse > 0 {
                                    Text("+\(TasteArenaFormatting.usd(pulse))")
                                        .font(.caption2.weight(.bold))
                                        .monospacedDigit()
                                        .foregroundStyle(DS.kalshiGreen)
                                }
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(DS.trackBg, in: Capsule())
                        }
                    }

                    if !clover.lastQuip.isEmpty {
                        Text(clover.lastQuip)
                            .font(.caption)
                            .foregroundStyle(DS.textPrimary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 8))
                    }

                    HStack(spacing: 8) {
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                Capsule().fill(DS.trackBg)
                                Capsule()
                                    .fill(DS.emerald)
                                    .frame(width: geo.size.width * clover.progressFraction)
                                    .motionAnimation(.easeOut(duration: 0.3), value: clover.progressFraction, reduceMotion: reduceMotion)
                            }
                        }
                        .frame(height: 6)

                        Text(
                            clover.nextStageXp.map { "\(clover.xp)/\($0) XP" }
                                ?? "\(clover.xp) XP"
                        )
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                        .monospacedDigit()
                        .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }
        }
        .padding(14)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
    }

    private var cloverMark: some View {
        ZStack {
            if clover.stage >= 2 {
                Circle()
                    .fill(stageColor.opacity(0.14))
                    .frame(width: 54, height: 54)
            }
            if clover.stage >= 4 {
                Circle()
                    .strokeBorder(style: StrokeStyle(lineWidth: 1.5, dash: [4, 4]))
                    .foregroundStyle(stageColor)
                    .frame(width: 56, height: 56)
            }
            if clover.stage == 5 {
                Image(systemName: "crown.fill")
                    .font(.system(size: 11))
                    .foregroundStyle(DS.amber)
                    .offset(y: -22)
            }

            // Stem
            Capsule()
                .fill(DS.emerald)
                .frame(width: 3, height: 14)
                .offset(y: 16)

            // Leaves grow with stage (2 -> 3 -> 4)
            Circle().fill(stageColor).frame(width: 18, height: 18).offset(x: -9, y: -2)
            Circle().fill(stageColor).frame(width: 18, height: 18).offset(x: 9, y: -2)
            if clover.stage >= 2 {
                Circle().fill(stageColor).frame(width: 18, height: 18).offset(x: 0, y: -11)
            }
            if clover.stage >= 3 {
                Circle().fill(stageColor).frame(width: 16, height: 16).offset(x: 0, y: 8)
            }

            // Center face plate
            Circle()
                .fill(DS.cardBg)
                .frame(width: 19, height: 19)
                .offset(y: -1)

            // Eyes
            HStack(spacing: 4) {
                Circle().fill(DS.textPrimary).frame(width: 2.8, height: 2.8)
                Circle().fill(DS.textPrimary).frame(width: 2.8, height: 2.8)
            }
            .offset(y: -2)
        }
        .accessibilityLabel("Clover stage \(clover.stage)")
    }
}
