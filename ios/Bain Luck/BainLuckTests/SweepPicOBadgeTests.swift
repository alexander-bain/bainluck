import CoreGraphics
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: what the text reader makes of a badge as drawn, with light and dark
/// swapped, and as black letters on white, for twelve badges in the app's four colours.
@MainActor
final class SweepPicOBadgeTests: XCTestCase {
    private func words(_ picture: CGImage?) -> String {
        guard let picture else { return "-" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        req.automaticallyDetectsLanguage = false
        req.recognitionLanguages = ["en-US"]
        try? VNImageRequestHandler(cgImage: picture, options: [:]).perform([req])
        let raw = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined().uppercased()
        return raw.isEmpty ? "nothing" : raw
    }

    private func canvas(_ badge: CGImage) -> CGContext? {
        let pad = 20, up = 4
        let w = badge.width * up + pad * 2, h = badge.height * up + pad * 2
        guard let ctx = CGContext(
            data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue)
        else { return nil }
        ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        ctx.interpolationQuality = .high
        ctx.draw(badge, in: CGRect(x: pad, y: pad, width: badge.width * up, height: badge.height * up))
        return ctx
    }

    private func change(_ ctx: CGContext, _ rule: (_ disc: Int, _ channel: Int) -> Int) -> CGImage? {
        guard let data = ctx.data else { return nil }
        let size = ctx.bytesPerRow * ctx.height
        let bytes = data.bindMemory(to: UInt8.self, capacity: size)
        func colour(_ i: Int) -> Int {
            let r = Int(bytes[i]), g = Int(bytes[i + 1]), b = Int(bytes[i + 2])
            return max(r, max(g, b)) - min(r, min(g, b))
        }
        var strongest = 1
        for i in stride(from: 0, to: size, by: 4) { strongest = max(strongest, colour(i)) }
        for i in stride(from: 0, to: size, by: 4) {
            let disc = colour(i) * 255 / strongest
            for c in i..<(i + 3) { bytes[c] = UInt8(max(0, min(255, rule(disc, Int(bytes[c]))))) }
        }
        return ctx.makeImage()
    }

    func testWhatTheReaderMakesOfEachBadge() throws {
        let rows = [["CAR", "COL", "VGK", "FLA"], ["LAD", "MIL", "SD", "NYY"], ["SA", "OKC", "PHI", "BOS"]]
        var lines: [String] = []
        for scheme in [ColorScheme.light, ColorScheme.dark] {
            for row in rows {
                let page = VStack(alignment: .leading, spacing: 16) {
                    ForEach(Array(row.enumerated()), id: \.offset) { index, letters in
                        let disc = Color(hex: EvolutionOutcomeColour.markHex(nil, index: index, colorScheme: scheme))
                        let ink = scheme == .dark
                            ? TeamLogoView.initialsBackdropFill(for: disc, isDarkAppearance: true) : Color.white
                        Text(letters)
                            .font(.system(size: 8.5, weight: .bold))
                            .foregroundStyle(ink)
                            .frame(width: 22, height: 22)
                            .background(Circle().fill(disc))
                    }
                }
                .padding(16)
                .background(scheme == .dark ? Color.black : Color.white)
                let renderer = ImageRenderer(content: page.environment(\.colorScheme, scheme))
                renderer.scale = 2
                let picture = try XCTUnwrap(renderer.cgImage)
                for (index, letters) in row.enumerated() {
                    let box = CGRect(x: 32, y: 32 + index * 76, width: 44, height: 44)
                    let badge = try XCTUnwrap(picture.cropping(to: box))
                    let drawn = words(canvas(badge)?.makeImage())
                    let swapped = canvas(badge).flatMap { change($0) { disc, v in (255 * (255 - disc) + v / 2 * disc) / 255 } }
                    let flat = canvas(badge).flatMap { change($0) { disc, _ in disc } }
                    lines.append("\(scheme) \(letters): drawn \(drawn) | swapped \(words(swapped)) | black on white \(words(flat))")
                }
            }
        }
        try SweepShot1223.saveText(lines, "badge-readings")
        XCTAssertEqual(lines.count, 24)
    }
}
