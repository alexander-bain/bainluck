import Charts
import SwiftUI

/// #12317 — Differentiate Without Color cues across charts and probability bars.
///
/// When `@Environment(\.accessibilityDifferentiateWithoutColor)` is `false` (and no DEBUG test override
/// is set), every helper here resolves to a no-op so default visuals stay pixel-identical to `master`.
/// When enabled, teams, outcomes, and multi-contender series gain redundant non-color cues (marker shapes,
/// stroke dash patterns, diagonal hatch / dot segment overlays, and team labels).
enum DifferentiateWithoutColorSupport {
#if DEBUG
    /// Test-only override so XCTest simulator captures can compare OFF vs ON deterministically.
    static var testingOverride: Bool?
#endif

    static func isEnabled(_ systemValue: Bool) -> Bool {
#if DEBUG
        testingOverride ?? systemValue
#else
        systemValue
#endif
    }

    nonisolated enum TeamRole: String, Equatable, Sendable {
        case home
        case away
        case draw
    }

    // MARK: - Team Shapes & Strokes

    nonisolated static func symbol(for role: TeamRole) -> BasicChartSymbolShape {
        switch role {
        case .home: return .circle
        case .away: return .diamond
        case .draw: return .triangle
        }
    }

    nonisolated static func symbolName(for role: TeamRole) -> String {
        switch role {
        case .home: return "circle.fill"
        case .away: return "diamond.fill"
        case .draw: return "triangle.fill"
        }
    }

    nonisolated static func dashPattern(for role: TeamRole, enabled: Bool) -> [CGFloat] {
        guard enabled else { return [] }
        switch role {
        case .home: return []
        case .away: return [6, 3]
        case .draw: return [2, 3]
        }
    }

    nonisolated static func sourceIndex(for source: String) -> Int {
        switch source.lowercased() {
        case "aggregate": return 0
        case "consensus": return 1
        case "kalshi": return 2
        case "polymarket": return 3
        case "espn": return 4
        case "mlb": return 5
        default: return abs(source.unicodeScalars.reduce(0) { $0 &+ Int($1.value) }) % 6
        }
    }

    nonisolated static func strokeStyle(
        for role: TeamRole,
        lineWidth: CGFloat,
        enabled: Bool,
        lineCap: CGLineCap = .round,
        lineJoin: CGLineJoin = .round
    ) -> StrokeStyle {
        StrokeStyle(
            lineWidth: lineWidth,
            lineCap: lineCap,
            lineJoin: lineJoin,
            dash: dashPattern(for: role, enabled: enabled)
        )
    }

    // MARK: - Multi-Series Cues (`RaceChartView`, `EvolutionChartView`, `OddsChartView` sources)

    nonisolated static func seriesSymbol(index: Int) -> BasicChartSymbolShape {
        switch abs(index) % 6 {
        case 0: return .circle
        case 1: return .diamond
        case 2: return .square
        case 3: return .triangle
        case 4: return .pentagon
        default: return .cross
        }
    }

    nonisolated static func seriesSymbolName(index: Int) -> String {
        switch abs(index) % 6 {
        case 0: return "circle.fill"
        case 1: return "diamond.fill"
        case 2: return "square.fill"
        case 3: return "triangle.fill"
        case 4: return "pentagon.fill"
        default: return "xmark"
        }
    }

    nonisolated static func seriesDash(index: Int, enabled: Bool) -> [CGFloat] {
        guard enabled else { return [] }
        switch abs(index) % 6 {
        case 0: return []
        case 1: return [6, 3]
        case 2: return [2, 3]
        case 3: return [8, 3, 2, 3]
        case 4: return [4, 2]
        default: return [10, 3, 4, 3]
        }
    }

    // MARK: - Reusable SwiftUI Cue Views

    /// Inline shape marker placed next to team names in legends, chart gutters, and readouts when
    /// Differentiate Without Color is ON.
    struct RoleShapeMark: View {
        let role: TeamRole
        let color: Color
        var size: CGFloat = 8

        var body: some View {
            Image(systemName: DifferentiateWithoutColorSupport.symbolName(for: role))
                .font(.system(size: size, weight: .bold))
                .foregroundStyle(color)
                .accessibilityHidden(true)
        }
    }

    struct SeriesShapeMark: View {
        let index: Int
        let color: Color
        var size: CGFloat = 8

        var body: some View {
            Image(systemName: DifferentiateWithoutColorSupport.seriesSymbolName(index: index))
                .font(.system(size: size, weight: .bold))
                .foregroundStyle(color)
                .accessibilityHidden(true)
        }
    }

    /// Subtle high-contrast pattern overlay for segmented probability bars (`ProbabilityBar`,
    /// `DiscoverEventCard`, `GroupingMachineryViews12288`) when Differentiate Without Color is ON:
    /// away segments get 45-degree diagonal stripes; draw segments get fine dots; home stays solid.
    struct SegmentPatternOverlay: View {
        let role: TeamRole

        var body: some View {
            switch role {
            case .home:
                Color.clear
            case .away:
                Canvas { context, size in
                    var path = Path()
                    var shadowPath = Path()
                    let step: CGFloat = 5
                    var x = -size.height
                    while x < size.width + size.height {
                        path.move(to: CGPoint(x: x, y: size.height))
                        path.addLine(to: CGPoint(x: x + size.height, y: 0))
                        shadowPath.move(to: CGPoint(x: x + 1.5, y: size.height))
                        shadowPath.addLine(to: CGPoint(x: x + size.height + 1.5, y: 0))
                        x += step
                    }
                    context.stroke(shadowPath, with: .color(.black.opacity(0.28)), lineWidth: 1.0)
                    context.stroke(path, with: .color(.white.opacity(0.55)), lineWidth: 1.5)
                }
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            case .draw:
                Canvas { context, size in
                    let stepX: CGFloat = 5
                    var x: CGFloat = 2
                    let midY = size.height / 2
                    while x < size.width {
                        let rect = CGRect(x: x - 1, y: midY - 1, width: 2, height: 2)
                        context.fill(Path(ellipseIn: rect), with: .color(.primary.opacity(0.45)))
                        x += stepX
                    }
                }
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            }
        }
    }
}
