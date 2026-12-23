import Foundation

/// Deterministic PRNG shared between Daily Win Chance and Showdown rules (`#14919`, `Call 284`),
/// matching `seeded` in `frontend/lib/guess/engine.ts` using 32-bit wrapping arithmetic.
nonisolated enum SeededRandom14919 {
    static func seeded(_ seed: String) -> () -> Double {
        let utf16 = Array(seed.utf16)
        var h = UInt32(1779033703) ^ UInt32(truncatingIfNeeded: utf16.count)
        for code in utf16 {
            h = (h ^ UInt32(code)) &* UInt32(3432918353)
            h = (h << 13) | (h >> 19)
        }
        var a = h
        return {
            a = a &+ UInt32(0x6d2b79f5)
            var t = a
            t = (t ^ (t >> 15)) &* (t | 1)
            t ^= t &+ ((t ^ (t >> 7)) &* (t | 61))
            let out = t ^ (t >> 14)
            return Double(out) / 4294967296.0
        }
    }
}
